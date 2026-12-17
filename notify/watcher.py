"""Push alerts from the Pixel server to Tom's phone through a self-hosted ntfy.

Every run (default every 10 minutes) checks:
  1. the printer (paper, jam, toner, failed jobs) through print-mcp's IPP client,
  2. WhatsApp (any message from the VIP chats, or one that contains a keyword)
     through the local read-only WhatsApp MCP,
  3. the server itself (battery, charger, local services).
New problems go out as ntfy notifications. During quiet hours only VIP messages
go out at once; everything else waits for one summary when quiet hours end.

Settings come from ~/.notify.env (see termux-install.sh). Secrets stay there.
Usage: watcher.py --once | --loop SECONDS | --test
"""

import asyncio
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

ENV = os.environ.get


def _pairs(spec: str) -> dict[str, str]:
    """'a=1,b=2' -> {'a': '1', 'b': '2'} (a bare item maps to itself)."""
    out = {}
    for item in filter(None, (s.strip() for s in spec.split(","))):
        k, _, v = item.partition("=")
        out[k.strip()] = (v or k).strip()
    return out


class Cfg:
    def __init__(self):
        self.ntfy_url = ENV("NTFY_URL", "http://127.0.0.1:8767").rstrip("/")
        self.topic = ENV("NTFY_TOPIC", "")
        self.token = ENV("NTFY_TOKEN", "")
        self.wa_url = ENV("WA_MCP_URL", "")             # local URL of the WhatsApp MCP, key included
        self.wa_token = ENV("WA_MCP_TOKEN", "")          # if it wants a Bearer header instead
        self.vip = _pairs(ENV("VIP", ""))                # chat_jid=label
        self.keywords = [k for k in (s.strip() for s in ENV("KEYWORDS", "דחוף,תורנות,משמרת").split(",")) if k]
        self.quiet = ENV("QUIET", "20:00-07:00")
        self.tz = ZoneInfo(ENV("TZ_NAME", "Asia/Jerusalem"))
        self.battery_min = int(ENV("BATTERY_MIN", "20"))
        self.health = _pairs(ENV("HEALTH_URLS", ""))     # name=url
        self.preview = ENV("PREVIEW", "1") == "1"        # include message text in the push
        self.printer = ENV("PRINTER_CHECK", "1") == "1"
        self.printer_offline_alert = ENV("PRINTER_OFFLINE_ALERT", "0") == "1"
        self.toner_min = int(ENV("TONER_MIN", "10"))
        self.print_dir = Path(ENV("PRINT_MCP_DIR", str(Path(__file__).resolve().parent.parent / "print-mcp")))
        self.state_file = Path(ENV("NOTIFY_STATE", str(Path.home() / "notify-data" / "state.json"))).expanduser()


# ---------------- alerts ----------------

def alert(key, title, message="", priority=3, tags=(), vip=False):
    return {"key": key, "title": title, "message": message, "priority": priority, "tags": list(tags), "vip": vip}


def in_quiet(cfg: Cfg, now: datetime) -> bool:
    try:
        a, b = cfg.quiet.split("-")
    except ValueError:
        return False
    t = now.astimezone(cfg.tz).strftime("%H:%M")
    return (a <= t or t < b) if a > b else (a <= t < b)


# ---------------- printer ----------------

REASONS_HE = {
    "media-empty": "נגמר הנייר", "media-needed": "צריך להוסיף נייר", "media-low": "הנייר עומד להיגמר",
    "media-jam": "נייר תקוע", "toner-empty": "הטונר נגמר", "toner-low": "הטונר עומד להיגמר",
    "marker-supply-empty": "הטונר נגמר", "marker-supply-low": "הטונר עומד להיגמר",
    "door-open": "דלת פתוחה במדפסת", "cover-open": "מכסה פתוח במדפסת",
    "input-tray-missing": "מגש הנייר לא במקום", "offline": "המדפסת במצב לא מקוון",
    "paused": "המדפסת מושהית", "shutdown": "המדפסת נכבתה",
    "other": "תקלה כללית במדפסת",
}
IGNORED_REASONS = {"none", "moving-to-paused", "connecting-to-device", "timed-out"}


def _reason(r: str) -> tuple[str, str] | None:
    """'media-jam-error' -> ('media-jam', 'error'). Reports (FYI only) are dropped."""
    m = re.match(r"(.+?)(?:-(error|warning|report))?$", r)
    base, level = m[1], m[2] or "error"
    if base in IGNORED_REASONS or level == "report":
        return None
    return base, level


def _load_printer(cfg: Cfg):
    sys.path.insert(0, str(cfg.print_dir))
    import server  # print-mcp/server.py; reads PRINTER_URI from the environment
    return server


def check_printer(cfg: Cfg, st: dict, out: list, srv=None):
    p = st.setdefault("printer", {"reasons": [], "toner_low": [], "aborted": [], "fails": 0, "seeded": False})
    try:
        srv = srv or _load_printer(cfg)
        a = srv.printer_attrs()
    except Exception as e:
        p["fails"] += 1
        if cfg.printer_offline_alert and p["fails"] == 3:
            out.append(alert("printer-offline", "המדפסת לא עונה", f"3 בדיקות ברצף נכשלו ({type(e).__name__})", 3, ["printer"]))
        return
    if p["fails"] >= 3 and cfg.printer_offline_alert:
        out.append(alert("printer-back", "המדפסת חזרה לענות", "", 2, ["printer"]))
    p["fails"] = 0

    now_reasons = {}
    for r in a.get("printer-state-reasons", []):
        parsed = _reason(str(r))
        if parsed:
            now_reasons[parsed[0]] = parsed[1]
    for base, level in now_reasons.items():
        if base not in p["reasons"]:
            text = REASONS_HE.get(base, base)
            out.append(alert(f"printer-{base}", f"מדפסת: {text}", "", 4 if level == "error" else 3, ["printer"]))
    p["reasons"] = sorted(now_reasons)

    for name, level in zip(a.get("marker-names", []), a.get("marker-levels", [])):
        if not isinstance(level, int) or level < 0:
            continue
        if level <= cfg.toner_min and name not in p["toner_low"]:
            if "toner-low" not in now_reasons and "marker-supply-low" not in now_reasons:
                out.append(alert("printer-toner", f"מדפסת: נשארו {level}% טונר", "", 3, ["printer"]))
            p["toner_low"].append(name)
        elif level > cfg.toner_min + 10 and name in p["toner_low"]:
            p["toner_low"].remove(name)  # new cartridge

    try:
        _, groups = srv.ipp(srv.OP_GET_JOBS, [(srv.T_KEYWORD, "which-jobs", "completed"), (srv.T_INT, "limit", 10),
                                             (srv.T_KEYWORD, "requested-attributes", ["job-id", "job-name", "job-state"])])
    except Exception:
        groups = []  # some printers keep no job list
    for g in groups:
        if g.get("_group") != srv.TAG_JOB or g.get("job-state", [0])[0] != 8:
            continue
        jid = g.get("job-id", [0])[0]
        if jid in p["aborted"]:
            continue
        p["aborted"].append(jid)
        if p["seeded"]:
            out.append(alert(f"printer-job-{jid}", "הדפסה נכשלה", f"עבודה {jid} '{g.get('job-name', [''])[0]}'", 4, ["printer", "x"]))
    p["aborted"] = p["aborted"][-50:]
    p["seeded"] = True


# ---------------- WhatsApp ----------------

LINE = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\] \[ID: ([^\]]+)\] Chat: (.*?) From: (.*)$")


def parse_messages(text: str) -> list[dict]:
    """Parse list_messages output. Lines that don't start a message continue the previous one."""
    msgs = []
    for line in text.splitlines():
        m = LINE.match(line)
        if m:
            who, sep, body = m[4].partition(": ")
            msgs.append({"time": m[1], "id": m[2], "chat": m[3], "from": who if sep else m[4], "text": body})
        elif msgs and line.strip() and not line.startswith("next_cursor"):
            msgs[-1]["text"] += "\n" + line
    return msgs


async def _wa_calls(cfg: Cfg, calls: list[dict]) -> list[str]:
    from mcp.client.session import ClientSession
    from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

    headers = {"Authorization": f"Bearer {cfg.wa_token}"} if cfg.wa_token else None
    async with create_mcp_http_client(headers=headers) as http:
        async with streamable_http_client(cfg.wa_url, http_client=http) as (read, write):
            async with ClientSession(read, write) as s:
                await s.initialize()
                texts = []
                for args in calls:
                    r = await s.call_tool("list_messages", args)
                    if getattr(r, "isError", False):
                        raise RuntimeError("list_messages failed")
                    texts.append("\n".join(c.text for c in r.content if getattr(c, "type", "") == "text"))
                return texts


def fetch_whatsapp(cfg: Cfg, calls: list[dict]) -> list[str]:
    return asyncio.run(_wa_calls(cfg, calls))


def _short(s: str, n=140) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def check_whatsapp(cfg: Cfg, st: dict, out: list, now: datetime, fetch=fetch_whatsapp):
    if not cfg.wa_url:
        return
    w = st.setdefault("wa", {"seen": [], "last": None, "fails": 0})
    first = w["last"] is None
    since = datetime.fromisoformat(w["last"]) - timedelta(seconds=120) if w["last"] else now - timedelta(minutes=30)
    after = since.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    calls = [{"chat_jid": jid, "after": after, "limit": 50} for jid in cfg.vip]
    calls += [{"query": kw, "after": after, "limit": 50} for kw in cfg.keywords]
    try:
        texts = fetch(cfg, calls)
    except Exception as e:
        w["fails"] += 1
        if w["fails"] == 3:
            out.append(alert("wa-down", "וואטסאפ: אין חיבור לשרת", f"3 בדיקות ברצף נכשלו ({type(e).__name__})", 3, ["warning"]))
        return
    if w["fails"] >= 3:
        out.append(alert("wa-up", "וואטסאפ: החיבור חזר", "", 2, ["white_check_mark"]))
    w["fails"] = 0
    w["last"] = now.isoformat()

    seen = set(w["seen"])
    vip_hits, kw_hits = [], []
    for i, text in enumerate(texts):
        is_vip = i < len(cfg.vip)
        label = list(cfg.vip.values())[i] if is_vip else None
        kw = None if is_vip else cfg.keywords[i - len(cfg.vip)]
        for m in parse_messages(text):
            if m["id"] in seen or m["from"] == "Me":
                continue
            if kw and kw.casefold() not in m["text"].casefold():
                continue  # the server's search may be fuzzier than a plain substring
            seen.add(m["id"])
            w["seen"].append(m["id"])
            (vip_hits if is_vip else kw_hits).append((label or kw, m))
    w["seen"] = w["seen"][-500:]
    if first:
        return  # first run only remembers what is already there; no backlog

    for label, m in vip_hits:
        body = _short(m["text"]) if cfg.preview else "הודעה חדשה"
        out.append(alert(f"wa-{m['id']}", f"{label} בוואטסאפ", body, 4, ["speech_balloon"], vip=True))
    if len(kw_hits) > 3:
        lines = [f"{m['chat']}: {_short(m['text'], 60) if cfg.preview else kw}" for kw, m in kw_hits[:8]]
        out.append(alert("wa-kw-batch", f"וואטסאפ: {len(kw_hits)} הודעות עם מילות מפתח", "\n".join(lines), 4, ["speech_balloon"]))
    else:
        for kw, m in kw_hits:
            body = f"{m['from']}: {_short(m['text'])}" if cfg.preview else f"מ-{m['from']}"
            out.append(alert(f"wa-{m['id']}", f"'{kw}' ב{m['chat']}", body, 4, ["speech_balloon"]))


# ---------------- server health ----------------

def battery_status() -> dict:
    r = subprocess.run(["termux-battery-status"], capture_output=True, text=True, timeout=30)
    return json.loads(r.stdout)


def service_up(url: str) -> bool:
    """Up = the port answers HTTP at all (401/404/405 still count)."""
    try:
        httpx.get(url, timeout=10, verify=False)
        return True
    except httpx.HTTPError:
        return False


def check_health(cfg: Cfg, st: dict, out: list, battery=battery_status, probe=service_up):
    h = st.setdefault("health", {"low": False, "plugged": None, "fails": {}, "down": []})
    try:
        b = battery()
        pct, plugged = int(b.get("percentage", 100)), b.get("plugged", "UNKNOWN") != "UNPLUGGED"
    except Exception:
        pct, plugged = None, None
    if plugged is not None:
        if h["plugged"] is True and not plugged:
            out.append(alert("power-off", "השרת התנתק מהחשמל", f"סוללה {pct}%", 4, ["electric_plug"]))
        if h["plugged"] is False and plugged:
            out.append(alert("power-on", "השרת חזר לחשמל", f"סוללה {pct}%", 2, ["electric_plug"]))
        h["plugged"] = plugged
    if pct is not None:
        if pct < cfg.battery_min and not plugged and not h["low"]:
            out.append(alert("battery-low", f"סוללת השרת ב-{pct}%", "צריך לחבר למטען", 4, ["battery"]))
            h["low"] = True
        elif pct >= cfg.battery_min + 5 or plugged:
            h["low"] = False

    for name, url in cfg.health.items():
        if probe(url):
            if name in h["down"]:
                out.append(alert(f"svc-up-{name}", f"{name} חזר לעבוד", "", 2, ["white_check_mark"]))
                h["down"].remove(name)
            h["fails"][name] = 0
        else:
            h["fails"][name] = h["fails"].get(name, 0) + 1
            if h["fails"][name] == 2:
                out.append(alert(f"svc-down-{name}", f"{name} לא עונה", "2 בדיקות ברצף", 4, ["rotating_light"]))
                h["down"].append(name)


# ---------------- delivery ----------------

def publish(cfg: Cfg, a: dict) -> bool:
    body = {"topic": cfg.topic, "title": a["title"], "message": a["message"] or a["title"],
            "priority": a["priority"], "tags": a["tags"]}
    try:
        r = httpx.post(cfg.ntfy_url, json=body, timeout=20,
                       headers={"Authorization": f"Bearer {cfg.token}"} if cfg.token else {})
        return r.status_code == 200
    except httpx.HTTPError:
        return False


def deliver(cfg: Cfg, st: dict, alerts: list, now: datetime, send=publish):
    """Send now, hold for after quiet hours, or keep for a retry. Returns what was sent."""
    outbox, held = st.setdefault("outbox", []), st.setdefault("held", [])
    quiet = in_quiet(cfg, now)
    for a in alerts:
        (held if quiet and not a["vip"] else outbox).append(a)
    if held and not quiet:
        if len(held) == 1:
            outbox.append(held[0])
        else:
            lines = [f"• {a['title']}" + (f": {_short(a['message'], 60)}" if a["message"] else "") for a in held[:15]]
            if len(held) > 15:
                lines.append(f"ועוד {len(held) - 15}")
            outbox.append(alert("digest", f"בזמן השקט: {len(held)} התראות", "\n".join(lines),
                                max(a["priority"] for a in held), ["sunrise"]))
        held.clear()
    sent, keep = [], []
    for a in outbox:
        (sent if send(cfg, a) else keep).append(a)
    st["outbox"], st["held"] = keep[-50:], held[-100:]
    return sent


# ---------------- main ----------------

def load_state(cfg: Cfg) -> dict:
    try:
        return json.loads(cfg.state_file.read_text())
    except (OSError, ValueError):
        return {}


def save_state(cfg: Cfg, st: dict):
    cfg.state_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = cfg.state_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1))
    tmp.replace(cfg.state_file)


def run_once(cfg: Cfg, now: datetime | None = None) -> list:
    now = now or datetime.now(timezone.utc)
    st = load_state(cfg)
    alerts = []
    for name, check in (("printer", lambda: cfg.printer and check_printer(cfg, st, alerts)),
                        ("whatsapp", lambda: check_whatsapp(cfg, st, alerts, now)),
                        ("health", lambda: check_health(cfg, st, alerts))):
        try:
            check()
        except Exception as e:  # one broken check must not stop the others
            print(f"{now:%Y-%m-%d %H:%M} {name} check failed: {e!r}", file=sys.stderr)
    sent = deliver(cfg, st, alerts, now)
    save_state(cfg, st)
    for a in sent:
        print(f"{now:%Y-%m-%d %H:%M} sent: {a['key']}")  # key only; titles may hold message text
    return sent


def main():
    cfg = Cfg()
    if not cfg.topic:
        sys.exit("Set NTFY_TOPIC (and NTFY_TOKEN) in ~/.notify.env")
    if "--test" in sys.argv:
        ok = publish(cfg, alert("test", "בדיקה: ההתראות מה-Pixel עובדות", "אם זה הגיע, הכול מחובר.", 3, ["tada"]))
        sys.exit(0 if ok else "Publish failed: check NTFY_URL, NTFY_TOPIC and NTFY_TOKEN")
    if "--loop" in sys.argv:
        every = int(sys.argv[sys.argv.index("--loop") + 1])
        while True:
            run_once(cfg)
            time.sleep(every)
    run_once(cfg)


if __name__ == "__main__":
    main()
