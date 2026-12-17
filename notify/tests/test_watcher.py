"""Run: python -m pytest notify/tests -q   (needs mcp, httpx, uvicorn, pytest)."""
import socket
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import watcher as w  # noqa: E402

UTC = timezone.utc


def cfg(tmp_path, **kw):
    c = w.Cfg()
    c.topic, c.token, c.wa_url = "t", "tk", "http://wa"
    c.vip = {"111@s.whatsapp.net": "נטלי"}
    c.keywords = ["דחוף", "תורנות", "משמרת"]
    c.health = {}
    c.state_file = tmp_path / "state.json"
    for k, v in kw.items():
        setattr(c, k, v)
    return c


def at(hhmm, day=17):  # Asia/Jerusalem is UTC+2 in December
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 12, day, h - 2, m, tzinfo=UTC)


# ---------- quiet hours ----------

def test_quiet_hours(tmp_path):
    c = cfg(tmp_path)
    assert w.in_quiet(c, at("20:00")) and w.in_quiet(c, at("23:59")) and w.in_quiet(c, at("06:59"))
    assert not w.in_quiet(c, at("07:00")) and not w.in_quiet(c, at("19:59"))


def test_quiet_holds_non_vip_and_digests_after(tmp_path):
    c, st, sent = cfg(tmp_path), {}, []
    send = lambda cfg_, a: sent.append(a) or True
    w.deliver(c, st, [w.alert("p", "מדפסת: נייר תקוע"), w.alert("v", "נטלי", vip=True)], at("23:00"), send)
    assert [a["key"] for a in sent] == ["v"] and len(st["held"]) == 1
    w.deliver(c, st, [w.alert("b", "סוללה")], at("03:00"), send)
    assert len(sent) == 1 and len(st["held"]) == 2
    w.deliver(c, st, [], at("07:05"), send)
    assert sent[-1]["key"] == "digest" and "2" in sent[-1]["title"] and st["held"] == []


def test_failed_send_retries_next_run(tmp_path):
    c, st = cfg(tmp_path), {}
    w.deliver(c, st, [w.alert("x", "X")], at("12:00"), lambda *_: False)
    assert len(st["outbox"]) == 1
    sent = w.deliver(c, st, [], at("12:10"), lambda *_: True)
    assert [a["key"] for a in sent] == ["x"] and st["outbox"] == []


# ---------- WhatsApp ----------

SAMPLE = """[2026-12-17 13:01:00] [ID: AAA1] Chat: נטלי From: נטלי: מה עם ערב?
[2026-12-17 13:02:00] [ID: AAA2] Chat: נטלי From: Me: בדרך
[2026-12-17 13:03:00] [ID: AAA3] Chat: נטלי From: נטלי: שורה ראשונה
ושורה שנייה
next_cursor: abc"""


def test_parse_messages():
    msgs = w.parse_messages(SAMPLE + "\n[2026-12-17 13:04:00] [ID: B1] Chat: מחלקה From: Dr :): תורנות מחר")
    assert [m["id"] for m in msgs] == ["AAA1", "AAA2", "AAA3", "B1"]
    assert msgs[1]["from"] == "Me" and msgs[2]["text"] == "שורה ראשונה\nושורה שנייה"
    assert msgs[3]["from"] == "Dr :)" and msgs[3]["text"] == "תורנות מחר"


def test_whatsapp_seeds_then_alerts(tmp_path):
    c, st = cfg(tmp_path), {}
    replies = {"vip": SAMPLE, "kw": ""}
    fetch = lambda cfg_, calls: [replies["vip"]] + [replies["kw"]] * len(c.keywords)
    out = []
    w.check_whatsapp(c, st, out, at("13:05"), fetch)
    assert out == []  # first run: no backlog
    replies["vip"] = SAMPLE + "\n[2026-12-17 13:10:00] [ID: AAA4] Chat: נטלי From: נטלי: חדש"
    replies["kw"] = "[2026-12-17 13:11:00] [ID: K1] Chat: כירורגיה From: יוסי: מי לוקח משמרת? דחוף"
    w.check_whatsapp(c, st, out, at("13:15"), fetch)
    keys = [a["key"] for a in out]
    assert keys == ["wa-AAA4", "wa-K1"]  # K1 matched three keywords but alerts once
    assert out[0]["vip"] and out[0]["message"] == "חדש" and not out[1]["vip"]


def test_whatsapp_keyword_must_really_match_and_batch(tmp_path):
    c, st, out = cfg(tmp_path), {"wa": {"seen": [], "last": at("13:00").isoformat(), "fails": 0}}, []
    lines = "\n".join(f"[2026-12-17 13:1{i}:00] [ID: K{i}] Chat: קבוצה{i} From: x: תורנות {i}" for i in range(5))
    lines += "\n[2026-12-17 13:19:00] [ID: Z] Chat: ז From: y: משהו אחר לגמרי"
    fetch = lambda cfg_, calls: ["", lines, lines, ""]  # same text under "דחוף" too: filtered locally
    w.check_whatsapp(c, st, out, at("13:20"), fetch)
    assert [a["key"] for a in out] == ["wa-kw-batch"] and "5" in out[0]["title"]
    assert "Z" not in st["wa"]["seen"]


def test_whatsapp_preview_off(tmp_path):
    c, st, out = cfg(tmp_path, preview=False), {"wa": {"seen": [], "last": at("13:00").isoformat(), "fails": 0}}, []
    fetch = lambda cfg_, calls: ["[2026-12-17 13:10:00] [ID: Q] Chat: נטלי From: נטלי: סוד"] + [""] * 3
    w.check_whatsapp(c, st, out, at("13:20"), fetch)
    assert "סוד" not in out[0]["message"] + out[0]["title"]


def test_whatsapp_down_alerts_once(tmp_path):
    c, st, out = cfg(tmp_path), {}, []
    def boom(*_):
        raise ConnectionError
    for _ in range(5):
        w.check_whatsapp(c, st, out, at("13:00"), boom)
    assert [a["key"] for a in out] == ["wa-down"]


# ---------- printer ----------

class FakePrinter(SimpleNamespace):
    OP_GET_JOBS, T_KEYWORD, T_INT, TAG_JOB = 0x0A, 0x44, 0x21, 0x02

    def printer_attrs(self):
        if self.down:
            raise OSError("no route")
        return {"printer-state-reasons": self.reasons, "marker-names": ["Black"], "marker-levels": [self.toner]}

    def ipp(self, op, attrs):
        return 0, [{"_group": 2, "job-id": [j], "job-name": ["doc"], "job-state": [s]} for j, s in self.jobs]


def test_printer_new_problems_once(tmp_path):
    c, st, out = cfg(tmp_path), {}, []
    pr = FakePrinter(down=False, reasons=["none"], toner=50, jobs=[(340, 9), (344, 8)])
    w.check_printer(c, st, out, pr)
    assert out == []  # old failed job 344 is history, not news
    pr.reasons, pr.jobs = ["media-jam-error", "toner-low-report"], pr.jobs + [(350, 8)]
    w.check_printer(c, st, out, pr)
    w.check_printer(c, st, out, pr)
    assert [a["key"] for a in out] == ["printer-media-jam", "printer-job-350"]
    assert out[0]["title"] == "מדפסת: נייר תקוע"


def test_printer_toner_level_and_reset(tmp_path):
    c, st, out = cfg(tmp_path), {}, []
    pr = FakePrinter(down=False, reasons=["none"], toner=8, jobs=[])
    w.check_printer(c, st, out, pr)
    w.check_printer(c, st, out, pr)
    pr.toner = 100
    w.check_printer(c, st, out, pr)
    pr.toner = 9
    w.check_printer(c, st, out, pr)
    assert [a["key"] for a in out] == ["printer-toner", "printer-toner"]


def test_printer_offline_is_quiet_by_default(tmp_path):
    out = []
    pr = FakePrinter(down=True)
    for flag, expect in ((False, []), (True, ["printer-offline"])):
        st, out = {}, []
        c = cfg(tmp_path, printer_offline_alert=flag)
        for _ in range(5):
            w.check_printer(c, st, out, pr)
        assert [a["key"] for a in out] == expect


# ---------- health ----------

def test_battery_and_power(tmp_path):
    c, st, out = cfg(tmp_path), {}, []
    seq = iter([{"percentage": 90, "plugged": "PLUGGED_AC"}, {"percentage": 60, "plugged": "UNPLUGGED"},
                {"percentage": 19, "plugged": "UNPLUGGED"}, {"percentage": 15, "plugged": "UNPLUGGED"},
                {"percentage": 16, "plugged": "PLUGGED_AC"}])
    for _ in range(5):
        w.check_health(c, st, out, battery=lambda: next(seq))
    assert [a["key"] for a in out] == ["power-off", "battery-low", "power-on"]


def test_service_down_and_up(tmp_path):
    c, st, out = cfg(tmp_path, health={"print": "http://x"}), {}, []
    for ok in (True, False, False, False, True):
        w.check_health(c, st, out, battery=lambda: {}, probe=lambda url, ok=ok: ok)
    assert [a["key"] for a in out] == ["svc-down-print", "svc-up-print"]


# ---------- end to end against a real MCP server and a fake ntfy ----------

def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture
def servers():
    import uvicorn
    from mcp.server.mcpserver import MCPServer
    from mcp.server.transport_security import TransportSecuritySettings
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import JSONResponse, PlainTextResponse
    from starlette.routing import Route

    calls, pushes = [], []
    wa = MCPServer("fake-wa")

    @wa.tool()
    def list_messages(chat_jid: str = "", query: str = "", after: str = "", limit: int = 20) -> str:
        calls.append({"chat_jid": chat_jid, "query": query, "after": after})
        if chat_jid:
            return "[2026-12-17 13:10:00] [ID: N1] Chat: נטלי From: נטלי: היי"
        return ""

    wa_app = wa.streamable_http_app(stateless_http=True, json_response=True, host="127.0.0.1",
                                    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

    async def publish(req: Request):
        if req.headers.get("authorization") != "Bearer tk":
            return PlainTextResponse("no", 403)
        pushes.append(await req.json())
        return JSONResponse({"id": "x"})

    ntfy = Starlette(routes=[Route("/", publish, methods=["POST"])])
    ports, srvs = [_free_port(), _free_port()], []
    for app, port in zip((wa_app, ntfy), ports):
        s = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        threading.Thread(target=s.run, daemon=True).start()
        srvs.append(s)
    for s in srvs:
        while not s.started:
            time.sleep(0.05)
    yield SimpleNamespace(wa=f"http://127.0.0.1:{ports[0]}/mcp", ntfy=f"http://127.0.0.1:{ports[1]}", calls=calls, pushes=pushes)
    for s in srvs:
        s.should_exit = True


def test_end_to_end(tmp_path, servers):
    c = cfg(tmp_path, wa_url=servers.wa, ntfy_url=servers.ntfy, printer=False)
    w.run_once(c, at("13:00"))  # seeds
    st = w.load_state(c)
    st["wa"]["seen"] = []  # pretend N1 is new
    w.save_state(c, st)
    sent = w.run_once(c, at("23:30"))  # quiet hours, but she is VIP
    assert [a["key"] for a in sent] == ["wa-N1"]
    assert servers.pushes[-1]["title"] == "נטלי בוואטסאפ" and servers.pushes[-1]["topic"] == "t"
    assert {x["query"] for x in servers.calls if x["query"]} == set(c.keywords)
    c.token = "wrong"
    assert not w.publish(c, w.alert("x", "x"))
