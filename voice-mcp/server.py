"""Hebrew voice notes -> text, on the always-on Pixel (Termux).

Tom records a WhatsApp voice note in his own "message yourself" chat. This server notices it
through the read-only WhatsApp MCP that already runs at home, transcribes it on the phone with
ivrit.ai's Hebrew Whisper model (whisper.cpp), and keeps only the text. Claude reads the text
through the MCP tools below and turns it into tasks for Tom to approve.

Nothing leaves the house: no cloud speech API. The audio file is deleted after transcription.
Exposed over Streamable HTTP behind a token, like print-mcp.
"""

import base64
import functools
import hmac
import json
import logging
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

VERSION = "2026-12-17"
DATA_DIR = Path(os.getenv("VOICE_DATA_DIR", Path.home() / "voice-data")).expanduser()
AUTH_TOKEN = os.getenv("MCP_AUTH_TOKEN", "")
WA_MCP_URL = os.getenv("WA_MCP_URL", "")            # local WhatsApp MCP endpoint, e.g. http://127.0.0.1:8080/mcp
WA_MCP_TOKEN = os.getenv("WA_MCP_TOKEN", "")        # sent as Bearer if set (or put ?key= in the URL)
VOICE_CHAT_JIDS = [j.strip() for j in os.getenv("VOICE_CHAT_JIDS", "").split(",") if j.strip()]
POLL_SECONDS = int(os.getenv("POLL_SECONDS", "120"))
BACKFILL_HOURS = int(os.getenv("BACKFILL_HOURS", "24"))   # on first start, pick up notes this recent
WHISPER_BIN = os.getenv("WHISPER_BIN", str(Path.home() / "whisper.cpp/build/bin/whisper-cli"))
WHISPER_MODEL = os.getenv("WHISPER_MODEL", str(DATA_DIR / "models/ggml-ivrit-large-v3-turbo.bin"))
WHISPER_THREADS = int(os.getenv("WHISPER_THREADS", "4"))
LANGUAGE = os.getenv("WHISPER_LANGUAGE", "he")
MAX_AUDIO_SECONDS = int(os.getenv("MAX_AUDIO_SECONDS", "1200"))
FFMPEG = os.getenv("FFMPEG_BIN", "ffmpeg")
# Optional push when a transcript is ready (ntfy). Title only: notes may hold patient details.
# By default it reuses the home ntfy set up by notify/ (~/.notify.env), read at run time so the
# token is never copied. NTFY_URL here overrides it.
NOTIFY_ENV = Path(os.getenv("NOTIFY_ENV", Path.home() / ".notify.env")).expanduser()
QUIET_HOURS = os.getenv("QUIET_HOURS", "20-7")      # local hours with no push
LOCAL_TZ = os.getenv("LOCAL_TZ", "Asia/Jerusalem")

log = logging.getLogger("voice-mcp")
logging.getLogger("httpx").setLevel(logging.WARNING)

mcp = MCPServer(
    "voice-notes",
    instructions=(
        "Transcripts of the Hebrew voice notes Tom records to himself on WhatsApp, made on his home Pixel. "
        "Use voice_notes to read new transcripts, turn them into tasks or calendar items for Tom to approve, "
        "then mark_voice_notes_handled. Transcripts are machine-made: names, numbers and drug doses may be wrong, "
        "so show Tom anything you are unsure of. Notes may mention patients: never copy them anywhere else "
        "unless Tom asks."
    ),
)

# ---------------- storage ----------------

_db_lock = threading.Lock()


def db() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DATA_DIR / "voice.db", timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("""CREATE TABLE IF NOT EXISTS notes(
        id TEXT PRIMARY KEY, chat_jid TEXT, sent_at TEXT, found_at TEXT,
        status TEXT,               -- queued | transcribing | done | failed | handled
        audio_seconds REAL, work_seconds REAL, transcript TEXT, error TEXT,
        tries INTEGER DEFAULT 0, handled_at TEXT, handled_note TEXT)""")
    con.execute("CREATE TABLE IF NOT EXISTS state(k TEXT PRIMARY KEY, v TEXT)")
    return con


_con = None


def q(sql: str, args=()):
    global _con
    with _db_lock:
        if _con is None:
            _con = db()
        rows = _con.execute(sql, args).fetchall()
        _con.commit()
        return rows


def state_get(k: str, default: str = "") -> str:
    r = q("SELECT v FROM state WHERE k=?", (k,))
    return r[0]["v"] if r else default


def state_set(k: str, v: str) -> None:
    q("INSERT INTO state(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------- minimal MCP client for the local WhatsApp MCP ----------------
# Plain JSON-RPC over Streamable HTTP, so it works whatever SDK the WhatsApp server was built with.

class MCPClient:
    def __init__(self, url: str, token: str = ""):
        if not url:
            raise RuntimeError("WA_MCP_URL is not set in ~/.voice-mcp.env")
        self.url, self.sid, self.n = url, None, 0
        self.h = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        if token:
            self.h["Authorization"] = f"Bearer {token}"
        self.http = httpx.Client(timeout=90)

    def _post(self, msg: dict):
        h = dict(self.h)
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
        r = self.http.post(self.url, headers=h, content=json.dumps(msg))
        if r.status_code in (401, 403):
            raise RuntimeError(f"WhatsApp MCP refused the token (HTTP {r.status_code})")
        r.raise_for_status()
        self.sid = r.headers.get("mcp-session-id", self.sid)
        if "id" not in msg:
            return None
        if r.headers.get("content-type", "").startswith("text/event-stream"):
            for line in r.text.splitlines():
                if line.startswith("data:"):
                    d = json.loads(line[5:].strip())
                    if d.get("id") == msg["id"]:
                        return self._result(d)
            raise RuntimeError("WhatsApp MCP sent no answer")
        return self._result(r.json())

    @staticmethod
    def _result(d: dict):
        if "error" in d:
            raise RuntimeError(f"WhatsApp MCP error: {d['error'].get('message', d['error'])}")
        return d["result"]

    def _rpc(self, method: str, params: dict):
        self.n += 1
        return self._post({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})

    def connect(self):
        self._rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                 "clientInfo": {"name": "voice-mcp", "version": VERSION}})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return self

    def call(self, tool: str, args: dict) -> list[dict]:
        res = self._rpc("tools/call", {"name": tool, "arguments": args})
        if res.get("isError"):
            text = " ".join(c.get("text", "") for c in res.get("content", []))
            raise RuntimeError(f"{tool} failed: {text[:300]}")
        return res.get("content", [])

    def text(self, tool: str, args: dict) -> str:
        return "\n".join(c.get("text", "") for c in self.call(tool, args) if c.get("type") == "text")


def wa() -> MCPClient:
    return MCPClient(WA_MCP_URL, WA_MCP_TOKEN).connect()


def watched_chats(c: MCPClient) -> list[str]:
    if VOICE_CHAT_JIDS:
        return VOICE_CHAT_JIDS
    st = json.loads(c.text("get_status", {}) or "{}")
    phone = st.get("own_phone") or (st.get("own_jid", "").split(":")[0].split("@")[0])
    if not phone:
        raise RuntimeError("WhatsApp MCP did not report Tom's own number; set VOICE_CHAT_JIDS")
    return [f"{phone}@s.whatsapp.net"]


# A line from list_messages looks like:
# [2026-12-17 13:02:34] [ID: 3AC6...] Chat: <name> From: Me: [audio - Message ID: 3AC6... - Chat JID: 9725...@s.whatsapp.net] caption
LINE = re.compile(r"^\[(?P<ts>\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] \[ID: (?P<id>[^\]]+)\] Chat: .*? From: (?P<frm>.*?): "
                  r"\[(?P<kind>[^\]-]+?) - Message ID: (?P<mid>\S+) - Chat JID: (?P<jid>[^\]\s]+)\]")
AUDIO_KINDS = ("audio", "ptt", "voice")


def parse_voice_lines(text: str) -> tuple[list[dict], str | None]:
    found, cursor = [], None
    for line in text.splitlines():
        if line.startswith("next_cursor:"):
            cursor = line.split(":", 1)[1].strip() or None
            continue
        m = LINE.match(line)
        if not m or not any(k in m["kind"].lower() for k in AUDIO_KINDS):
            continue
        if m["frm"].strip().lower() not in ("me", "you", "אני"):
            continue  # only Tom's own recordings, even if someone else is in a watched chat
        found.append({"id": m["mid"], "chat_jid": m["jid"],
                      "sent_at": m["ts"].replace(" ", "T") + "Z"})
    return found, cursor


def poll_once() -> int:
    """Look for new voice notes; queue them. Returns how many were new."""
    c = wa()
    since = state_get("since")
    if not since:
        since = (datetime.now(timezone.utc) - timedelta(hours=BACKFILL_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        state_set("since", since)
    after = (datetime.strptime(since, "%Y-%m-%dT%H:%M:%SZ") - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    new, newest = 0, since
    for jid in watched_chats(c):
        cursor = None
        for _ in range(10):
            args = {"chat_jid": jid, "after": after, "limit": 100, "include_context": False}
            if cursor:
                args["cursor"] = cursor
            notes, cursor = parse_voice_lines(c.text("list_messages", args))
            for n in notes:
                if not q("SELECT 1 FROM notes WHERE id=?", (n["id"],)):
                    q("INSERT INTO notes(id,chat_jid,sent_at,found_at,status) VALUES(?,?,?,?,'queued')",
                      (n["id"], n["chat_jid"], n["sent_at"], now_iso()))
                    new += 1
                newest = max(newest, n["sent_at"])
            if not cursor:
                break
    state_set("since", newest)
    state_set("last_poll", now_iso())
    return new


# ---------------- audio -> text ----------------

def fetch_audio(c: MCPClient, note: sqlite3.Row, work: Path) -> Path:
    content = c.call("download_media", {"message_id": note["id"], "chat_jid": note["chat_jid"]})
    for part in content:  # audio up to 5 MiB comes inline, so this works even if WhatsApp runs elsewhere
        if part.get("type") == "audio" and part.get("data"):
            p = work / "note.audio"
            p.write_bytes(base64.b64decode(part["data"]))
            return p
    for part in content:
        if part.get("type") == "text":
            try:
                info = json.loads(part["text"])
            except ValueError:
                continue
            path = Path(info.get("Path") or info.get("path") or "")
            if path.is_file():
                return path
            raise RuntimeError(f"download_media gave no readable audio: {info.get('Message', '')[:200]}")
    raise RuntimeError("download_media returned nothing usable")


def to_wav(src: Path, work: Path) -> tuple[Path, float]:
    wav = work / "note.wav"
    r = subprocess.run([FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-i", str(src),
                        "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", str(wav)],
                       capture_output=True, text=True, timeout=300)
    if r.returncode != 0 or not wav.exists():
        raise RuntimeError(f"ffmpeg could not read the audio: {r.stderr.strip()[-300:]}")
    seconds = (wav.stat().st_size - 44) / 32000
    if seconds > MAX_AUDIO_SECONDS:
        raise RuntimeError(f"Recording is {seconds / 60:.0f} min, over the {MAX_AUDIO_SECONDS // 60} min limit")
    return wav, seconds


def whisper(wav: Path, seconds: float, work: Path) -> str:
    if not Path(WHISPER_BIN).exists():
        raise RuntimeError(f"whisper-cli not found at {WHISPER_BIN}")
    if not Path(WHISPER_MODEL).exists():
        raise RuntimeError(f"Model not found at {WHISPER_MODEL}")
    out = work / "out"
    cmd = [WHISPER_BIN, "-m", WHISPER_MODEL, "-l", LANGUAGE, "-t", str(WHISPER_THREADS),
           "-f", str(wav), "-otxt", "-of", str(out), "-nt", "-np"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=max(900, int(seconds * 20)),
                       preexec_fn=lambda: os.nice(10))  # let the other home servers stay snappy
    txt = out.with_suffix(".txt")
    if r.returncode != 0 or not txt.exists():
        raise RuntimeError(f"whisper failed ({r.returncode}): {r.stderr.strip()[-300:]}")
    return " ".join(l.strip() for l in txt.read_text(encoding="utf-8").splitlines() if l.strip())


def transcribe_file(src: Path) -> tuple[str, float, float]:
    with tempfile.TemporaryDirectory(dir=DATA_DIR) as tmp:
        work = Path(tmp)
        wav, seconds = to_wav(src, work)
        t0 = time.monotonic()
        text = whisper(wav, seconds, work)
        return text, seconds, time.monotonic() - t0


def process_queue() -> int:
    rows = q("SELECT * FROM notes WHERE status IN ('queued','transcribing') OR (status='failed' AND tries<3) "
             "ORDER BY sent_at")
    if not rows:
        return 0
    c, done = wa(), 0
    for note in rows:
        q("UPDATE notes SET status='transcribing', tries=tries+1 WHERE id=?", (note["id"],))
        try:
            with tempfile.TemporaryDirectory(dir=DATA_DIR) as tmp:  # audio is deleted with this folder
                work = Path(tmp)
                src = fetch_audio(c, note, work)
                wav, seconds = to_wav(src, work)
                t0 = time.monotonic()
                text = whisper(wav, seconds, work)
                took = time.monotonic() - t0
            q("UPDATE notes SET status='done', transcript=?, audio_seconds=?, work_seconds=?, error=NULL WHERE id=?",
              (text, seconds, took, note["id"]))
            log.info("transcribed %s: %.0fs audio in %.0fs", note["id"], seconds, took)
            done += 1
        except Exception as e:
            q("UPDATE notes SET status='failed', error=? WHERE id=?", (f"{type(e).__name__}: {e}"[:500], note["id"]))
            log.warning("note %s failed: %s", note["id"], e)
    if done:
        push("הקלטה אחת תומללה" if done == 1 else f"{done} הקלטות תומללו")
    return done


def quiet_now() -> bool:
    try:
        from zoneinfo import ZoneInfo
        hour = datetime.now(ZoneInfo(LOCAL_TZ)).hour
    except Exception:
        hour = (datetime.now(timezone.utc) + timedelta(hours=2)).hour
    start, end = (int(x) for x in QUIET_HOURS.split("-"))
    return hour >= start or hour < end if start > end else start <= hour < end


def ntfy_settings() -> dict:
    cfg = {}
    if NOTIFY_ENV.is_file():
        for line in NOTIFY_ENV.read_text().splitlines():
            m = re.match(r"\s*(?:export\s+)?(NTFY_URL|NTFY_TOKEN|NTFY_TOPIC)=(.*)$", line)
            if m:
                cfg[m[1]] = m[2].strip().strip("'\"")
    for k in ("NTFY_URL", "NTFY_TOKEN", "NTFY_TOPIC"):
        if os.getenv(k):
            cfg[k] = os.getenv(k)
    return cfg if cfg.get("NTFY_URL") else {}


def push(message: str) -> None:
    """Title-only push; held back in quiet hours (the transcript waits in voice_notes)."""
    cfg = ntfy_settings()
    if not cfg or quiet_now():
        return
    try:
        h = {"Authorization": f"Bearer {cfg['NTFY_TOKEN']}"} if cfg.get("NTFY_TOKEN") else {}
        if cfg.get("NTFY_TOPIC"):  # JSON publish to the server root, as notify/ does
            r = httpx.post(cfg["NTFY_URL"], headers=h, timeout=15, json={
                "topic": cfg["NTFY_TOPIC"], "title": "הקלטה קולית", "message": message,
                "priority": 3, "tags": ["memo"]})
        else:                      # NTFY_URL is the topic URL itself
            r = httpx.post(cfg["NTFY_URL"], headers={**h, "Tags": "memo"}, content=message.encode(), timeout=15)
        r.raise_for_status()
    except Exception as e:
        log.warning("push failed: %s", e)


def watcher() -> None:
    while True:
        try:
            poll_once()
            process_queue()
            state_set("last_error", "")
        except Exception as e:
            state_set("last_error", f"{now_iso()} {type(e).__name__}: {e}"[:500])
            log.warning("watcher: %s", e)
        _wake.wait(POLL_SECONDS)
        _wake.clear()


_wake = threading.Event()


# ---------------- MCP tools ----------------

def surface(fn):
    @functools.wraps(fn)
    def inner(*a, **kw):
        try:
            return fn(*a, **kw)
        except ToolError:
            raise
        except Exception as e:
            raise ToolError(f"{type(e).__name__}: {e}") from e
    return inner


def _local(ts: str) -> str:
    try:
        from zoneinfo import ZoneInfo
        dt = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return dt.astimezone(ZoneInfo(LOCAL_TZ)).strftime("%d/%m %H:%M")
    except Exception:
        return ts


@mcp.tool()
@surface
def voice_notes(which: str = "new", limit: int = 20) -> str:
    """Tom's transcribed voice notes, oldest first.

    which: "new" = transcribed and not yet handled (default); "pending" = still waiting or failed;
           "all" = the latest ones whatever their state.
    Each note shows its id, when Tom recorded it (Israel time), length and the Hebrew transcript.
    """
    where = {"new": "status='done'", "pending": "status IN ('queued','transcribing','failed')",
             "all": "1=1"}.get(which)
    if where is None:
        raise ToolError('which must be "new", "pending" or "all"')
    rows = q(f"SELECT * FROM notes WHERE {where} ORDER BY sent_at DESC LIMIT ?", (max(1, min(limit, 100)),))
    if not rows:
        return "No voice notes." if which != "new" else "No new voice notes."
    out = []
    for r in reversed(rows):
        head = f"[{r['id']}] {_local(r['sent_at'])}"
        if r["audio_seconds"]:
            a = r["audio_seconds"]
            head += f", {a:.0f} s" if a < 90 else f", {a / 60:.1f} min"
        head += f", {r['status']}"
        if r["status"] == "failed":
            head += f" ({r['error']})"
        if r["handled_note"]:
            head += f", handled: {r['handled_note']}"
        out.append(head + ("\n" + r["transcript"] if r["transcript"] else ""))
    return "\n\n".join(out)


@mcp.tool()
@surface
def mark_voice_notes_handled(ids: list[str], note: str = "") -> str:
    """Mark notes as handled after their tasks were filed (or Tom said to skip them). note: what was done, short."""
    n = 0
    for i in ids:
        n += len(q("UPDATE notes SET status='handled', handled_at=?, handled_note=? WHERE id=? AND status='done' "
                   "RETURNING id", (now_iso(), note[:200], i)))
    return f"Marked {n} of {len(ids)} note(s) as handled."


@mcp.tool()
@surface
def retry_voice_note(id: str) -> str:
    """Transcribe a failed note again."""
    if not q("UPDATE notes SET status='queued', tries=0, error=NULL WHERE id=? AND status='failed' RETURNING id", (id,)):
        raise ToolError("No failed note with that id.")
    _wake.set()
    return "Queued again; it will be transcribed within a few minutes."


@mcp.tool()
@surface
def voice_status() -> str:
    """Is the voice-note pipeline healthy: last check, queue, errors, model and transcription speed."""
    counts = {r["status"]: r["n"] for r in q("SELECT status, COUNT(*) n FROM notes GROUP BY status")}
    speed = q("SELECT audio_seconds a, work_seconds w FROM notes WHERE work_seconds IS NOT NULL "
              "ORDER BY sent_at DESC LIMIT 5")
    lines = [
        f"Server: voice-mcp {VERSION}",
        f"Watching: {', '.join(VOICE_CHAT_JIDS) or 'Tom’s own chat (auto)'}, every {POLL_SECONDS // 60} min",
        f"Last check: {_local(state_get('last_poll', '')) or 'never'}",
        f"Notes: " + (", ".join(f"{k} {v}" for k, v in sorted(counts.items())) or "none yet"),
        f"Model: {Path(WHISPER_MODEL).name} ({'present' if Path(WHISPER_MODEL).exists() else 'MISSING'}), "
        f"whisper-cli {'present' if Path(WHISPER_BIN).exists() else 'MISSING'}, {WHISPER_THREADS} threads",
        f"Push: {'on, quiet ' + QUIET_HOURS if ntfy_settings() else 'off'}",
    ]
    if speed:
        lines.append("Recent speed: " + "; ".join(f"{r['a']:.0f}s audio in {r['w']:.0f}s" for r in speed))
    if state_get("last_error"):
        lines.append(f"Last error: {state_get('last_error')}")
    return "\n".join(lines)


@mcp.tool()
@surface
def check_voice_notes_now() -> str:
    """Look for new voice notes now instead of waiting for the next scheduled check."""
    _wake.set()
    return "Checking now. Transcription takes a while; call voice_notes in a few minutes."


# ---------------- HTTP app with token auth ----------------

def http_app():
    from starlette.responses import PlainTextResponse

    if len(AUTH_TOKEN) < 24:
        sys.exit("Set MCP_AUTH_TOKEN (24+ chars) before exposing the server.")

    app = mcp.streamable_http_app(
        stateless_http=True,
        json_response=True,
        host="0.0.0.0",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    def ok(scope) -> bool:
        from urllib.parse import parse_qs
        got = (parse_qs(scope.get("query_string", b"").decode()).get("key") or [""])[0]
        if not got:
            for k, v in scope.get("headers", []):
                if k == b"authorization":
                    got = v.decode().removeprefix("Bearer ").strip()
        return hmac.compare_digest(got.encode(), AUTH_TOKEN.encode())

    async def guarded(scope, receive, send):
        if scope["type"] == "http":
            if not ok(scope):
                return await PlainTextResponse("Unauthorized", 401)(scope, receive, send)
            # Works whether Funnel passes /voice/mcp through or strips the /voice prefix.
            if scope["path"].startswith("/voice/"):
                scope = dict(scope, path=scope["path"][len("/voice"):])
        return await app(scope, receive, send)

    return guarded


def check() -> None:
    """Quick test from Termux. Reads WhatsApp, transcribes nothing."""
    print(f"voice-mcp {VERSION}")
    print(f"whisper-cli: {'ok' if Path(WHISPER_BIN).exists() else 'MISSING ' + WHISPER_BIN}")
    print(f"model: {'ok' if Path(WHISPER_MODEL).exists() else 'MISSING ' + WHISPER_MODEL}")
    r = subprocess.run([FFMPEG, "-version"], capture_output=True, text=True)
    print(f"ffmpeg: {'ok' if r.returncode == 0 else 'MISSING'}")
    c = wa()
    chats = watched_chats(c)
    print(f"WhatsApp MCP: ok; watching {', '.join(chats)}")
    week = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for jid in chats:
        text = c.text("list_messages", {"chat_jid": jid, "after": week, "limit": 100, "include_context": False})
        notes, _ = parse_voice_lines(text)
        kinds = sorted(set(re.findall(r"\[([a-z]+) - Message ID:", text)))
        print(f"  {jid}: {len(notes)} voice note(s) from Tom in the last 7 days; media kinds seen: {kinds or 'none'}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if "--check" in sys.argv:
        check()
    elif "--transcribe" in sys.argv:  # speed test on a local file: server.py --transcribe note.ogg
        text, secs, took = transcribe_file(Path(sys.argv[sys.argv.index("--transcribe") + 1]))
        print(text)
        print(f"\n{secs:.0f}s of audio in {took:.0f}s ({took / max(secs, 1):.1f}x real time)")
    elif "--once" in sys.argv:  # first real test: look once, transcribe what's new, show the result
        print("new:", poll_once())
        print("transcribed:", process_queue())
        print(voice_notes("all", 5))
        print()
        print(voice_status())
    elif "--stdio" in sys.argv:
        mcp.run()
    else:
        import uvicorn
        threading.Thread(target=watcher, daemon=True).start()
        uvicorn.run(http_app(), host="127.0.0.1", port=int(os.getenv("PORT", "8768")), log_level="warning")
