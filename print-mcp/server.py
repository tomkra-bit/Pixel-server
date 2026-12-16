"""MCP server that prints files on the home Xerox Phaser 3020 over Wi-Fi (AirPrint / IPP).

Runs on the always-on Pixel (Termux). Claude sends a PDF or an image; the server renders it
with Ghostscript to the raster format the printer advertises (PWG raster or Apple URF)
and submits it with a plain IPP Print-Job. No CUPS and no Xerox driver needed.
Exposed over Streamable HTTP behind a token, like gemini-web-mcp.
"""

import base64
import functools
import hmac
import mimetypes
import os
import re
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import logging

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

DATA_DIR = Path(os.getenv("PRINT_DATA_DIR", Path.home() / "print-data")).expanduser()
PRINTER_URI = os.getenv("PRINTER_URI", "")          # e.g. ipp://192.168.1.50/ipp/print
AUTH_TOKEN = os.getenv("MCP_AUTH_TOKEN", "")
MAX_PAGES = int(os.getenv("MAX_PAGES", "30"))        # sheets per call (pages x copies)
MAX_BYTES = 40 * 1024 * 1024
GS = os.getenv("GS_BIN", "gs")
VERSION = "2026-12-16 (URF sGray fix)"
logging.getLogger("httpx").setLevel(logging.WARNING)  # don't log every request (the URL is harmless, but noisy)

mcp = MCPServer(
    "home-printer",
    instructions=(
        "Prints on Tom's home laser printer (black and white, A4, one-sided). "
        "Print only when Tom asks for it. Send a PDF (convert other documents to PDF first) or an image. "
        "Call printer_status first if a print may have failed or to check toner and paper."
    ),
)

# ---------------- minimal IPP client (RFC 8010) ----------------

TAG_OPER, TAG_JOB, TAG_END, TAG_PRINTER = 0x01, 0x02, 0x03, 0x04
T_INT, T_BOOL, T_ENUM = 0x21, 0x22, 0x23
T_RANGE, T_RES = 0x33, 0x32
T_TEXT, T_NAME, T_KEYWORD, T_URI, T_CHARSET, T_LANG, T_MIME = 0x41, 0x42, 0x44, 0x45, 0x47, 0x48, 0x49
OP_PRINT_JOB, OP_GET_JOB_ATTRS, OP_GET_PRINTER_ATTRS, OP_CANCEL_JOB, OP_GET_JOBS = 0x0002, 0x0009, 0x000B, 0x0008, 0x000A

_req_id = int(time.time()) & 0xFFFF


def _attr(tag: int, name: str, value) -> bytes:
    if tag in (T_INT, T_ENUM):
        v = struct.pack(">i", value)
    elif tag == T_BOOL:
        v = bytes([1 if value else 0])
    else:
        v = str(value).encode()
    n = name.encode()
    return struct.pack(">BH", tag, len(n)) + n + struct.pack(">H", len(v)) + v


def _encode(op: int, oper_attrs: list, job_attrs: list | None = None) -> bytes:
    global _req_id
    _req_id = (_req_id + 1) & 0x7FFFFFFF
    out = struct.pack(">BBHI", 2, 0, op, _req_id) + bytes([TAG_OPER])
    base = [(T_CHARSET, "attributes-charset", "utf-8"), (T_LANG, "attributes-natural-language", "en")]
    for tag, name, value in base + oper_attrs:
        if isinstance(value, list):  # 1setOf: extra values use an empty name
            out += _attr(tag, name, value[0]) + b"".join(_attr(tag, "", v) for v in value[1:])
        else:
            out += _attr(tag, name, value)
    if job_attrs:
        out += bytes([TAG_JOB]) + b"".join(_attr(t, n, v) for t, n, v in job_attrs)
    return out + bytes([TAG_END])


def _decode_value(tag: int, raw: bytes):
    if tag in (T_INT, T_ENUM) and len(raw) == 4:
        return struct.unpack(">i", raw)[0]
    if tag == T_BOOL:
        return bool(raw[0])
    if tag == T_RANGE and len(raw) == 8:
        return struct.unpack(">ii", raw)
    if tag == T_RES and len(raw) == 9:
        x, y, u = struct.unpack(">iiB", raw)
        return (x, y, u)
    if 0x40 <= tag <= 0x4F:
        return raw.decode("utf-8", "replace")
    return raw


def _decode(data: bytes) -> tuple[int, list[dict]]:
    """-> (status-code, [attribute groups]); each group maps name -> list of values."""
    status = struct.unpack(">H", data[2:4])[0]
    i, groups, cur, last = 8, [], None, None
    while i < len(data):
        tag = data[i]
        i += 1
        if tag == TAG_END:
            break
        if tag < 0x10:
            cur = {"_group": tag}
            groups.append(cur)
            continue
        nlen = struct.unpack(">H", data[i:i + 2])[0]
        name = data[i + 2:i + 2 + nlen].decode()
        i += 2 + nlen
        vlen = struct.unpack(">H", data[i:i + 2])[0]
        val = _decode_value(tag, data[i + 2:i + 2 + vlen])
        i += 2 + vlen
        if name:
            last = name
            cur.setdefault(name, []).append(val)
        elif last:
            cur[last].append(val)
    return status, groups


def _http_url(uri: str) -> str:
    m = re.match(r"ipp(s?)://([^/]+)(/.*)?$", uri)
    if not m:
        raise ValueError("PRINTER_URI must look like ipp://<printer-ip>/ipp/print")
    host = m[2] if ":" in m[2] else f"{m[2]}:631"
    return f"http{m[1]}://{host}{m[3] or '/ipp/print'}"


def ipp(op: int, oper_attrs: list, job_attrs: list | None = None, document: bytes = b"") -> tuple[int, list[dict]]:
    if not PRINTER_URI:
        raise RuntimeError("PRINTER_URI is not set in ~/.print-mcp.env")
    body = _encode(op, [(T_URI, "printer-uri", PRINTER_URI)] + oper_attrs, job_attrs) + document
    # verify=False: the printer's IPPS certificate is self-signed; it lives on the home LAN only.
    r = httpx.post(_http_url(PRINTER_URI), content=body, headers={"Content-Type": "application/ipp"},
                   timeout=180, verify=False)
    r.raise_for_status()
    status, groups = _decode(r.content)
    if status >= 0x0400:
        msg = next((g.get("status-message", [""])[0] for g in groups if g["_group"] == TAG_OPER), "")
        raise RuntimeError(f"Printer refused the request (IPP status 0x{status:04x}) {msg}".strip())
    return status, groups


def printer_attrs() -> dict:
    _, groups = ipp(OP_GET_PRINTER_ATTRS, [(T_KEYWORD, "requested-attributes", ["all", "media-col-database"])])
    attrs = {}
    for g in groups:
        if g["_group"] == TAG_PRINTER:
            attrs.update(g)
    return attrs


# ---------------- document preparation ----------------

def load_input(src: str, work: Path) -> Path:
    """URL, data: URI or a path on the phone -> local file."""
    if src.startswith("data:"):
        m = re.match(r"data:([^;,]+)(;base64)?,(.*)", src, re.S)
        if not m or not m[2]:
            raise ValueError("Use a base64 data URI: data:application/pdf;base64,...")
        raw = base64.b64decode(m[3])
        ext = mimetypes.guess_extension(m[1]) or ".bin"
    elif re.match(r"https?://", src):
        with httpx.stream("GET", src, follow_redirects=True, timeout=60) as r:
            r.raise_for_status()
            raw = b""
            for chunk in r.iter_bytes():
                raw += chunk
                if len(raw) > MAX_BYTES:
                    raise ValueError("File is larger than 40 MB")
        ctype = r.headers.get("content-type", "").split(";")[0]
        ext = mimetypes.guess_extension(ctype) or Path(httpx.URL(src).path).suffix or ".bin"
    else:
        p = Path(src).expanduser()
        if not p.is_file():
            raise FileNotFoundError(src)
        raw, ext = p.read_bytes(), p.suffix
    if len(raw) > MAX_BYTES:
        raise ValueError("File is larger than 40 MB")
    if raw[:5] == b"%PDF-":
        ext = ".pdf"
    out = work / f"input{ext.lower()}"
    out.write_bytes(raw)
    return out


def to_pdf(path: Path, work: Path) -> Path:
    if path.suffix == ".pdf":
        return path
    try:
        from PIL import Image, ImageOps
    except ImportError as e:
        raise ToolError("Only PDF is supported until python-pillow is installed") from e
    try:
        im = ImageOps.exif_transpose(Image.open(path))
    except Exception as e:
        raise ToolError(f"Not a PDF or an image I can read ({path.suffix}). Convert it to PDF first.") from e
    if im.width > im.height:  # landscape photo: rotate to fill the A4 page
        im = im.rotate(90, expand=True)
    pdf = work / "image.pdf"
    # Fit inside A4 with ~5 mm margins at 300 dpi.
    page = Image.new("RGB", (2480, 3508), "white")
    im = im.convert("RGB")
    im.thumbnail((2480 - 120, 3508 - 120))
    page.paste(im, ((2480 - im.width) // 2, (3508 - im.height) // 2))
    page.save(pdf, "PDF", resolution=300)
    return pdf


def page_count(pdf: Path) -> int:
    from pypdf import PdfReader
    return len(PdfReader(str(pdf)).pages)


def parse_pages(spec: str | None, total: int) -> list[int]:
    if not spec:
        return list(range(1, total + 1))
    pages: list[int] = []
    for part in spec.replace(" ", "").split(","):
        a, _, b = part.partition("-")
        lo, hi = int(a), int(b) if b else int(a)
        if lo < 1 or hi > total or lo > hi:
            raise ValueError(f"Page range '{part}' is outside 1-{total}")
        pages.extend(range(lo, hi + 1))
    return pages


def pick_format(attrs: dict) -> tuple[str, str, int]:
    """-> (mime type, ghostscript device, dpi) from what the printer advertises and this gs build has.

    For URF, Ghostscript only renders plain pixels (pgmraw or ppmraw) and this file packs the URF
    itself. Ghostscript's own urfgray device marks pages as colour space 4 ("device gray"), which the
    Phaser 3020 firmware rejects with "URF ERROR - StImageInfo.ubColorSpace < 2" (error 11-1114).
    The packer writes sGray (0) or sRGB (1), the same as CUPS and iOS.
    """
    fmts = attrs.get("document-format-supported", [])
    if "image/urf" in fmts:
        urf = [k.upper() for k in attrs.get("urf-supported", [])]
        res = [int(x) for k in urf if k.startswith("RS") for x in re.findall(r"\d+", k)]
        dpi = 600 if 600 in res else (min(res) if res else 600)
        # Gray when the printer lists W8 (or lists no colour modes); else 24-bit sRGB.
        gray = "W8" in urf or not any(k.startswith("SRGB") for k in urf)
        return "image/urf", "pgmraw" if gray else "ppmraw", dpi
    if "image/pwg-raster" in fmts and "pwgraster" in gs_devices():
        res = [r for r in attrs.get("pwg-raster-document-resolution-supported", []) if isinstance(r, tuple)]
        dpi = 600 if any(r[0] == 600 for r in res) else (res[0][0] if res else 600)
        return "image/pwg-raster", "pwgraster", dpi
    raise ToolError(f"The printer doesn't accept Apple URF. It lists: {', '.join(fmts) or 'nothing'}")


# ---- Apple URF writer ----
# Layout as in CUPS (cups/raster-stream.c) and ppm2pwg: "UNIRAST\0", page count, then per page a
# 32-byte header and PackBits-style rows. Colour space: 0 = sGray, 1 = sRGB (4 = device gray is
# what the printer refuses).

URF_SGRAY, URF_SRGB = 0, 1


@functools.cache
def _run_re(bpp: int) -> re.Pattern:
    return re.compile(rb"(.{%d})\1*" % bpp, re.S)  # a pixel and its repeats; keeps pixel alignment


def _urf_line(line: bytes, bpp: int) -> bytes:
    """One row in units of bpp-byte pixels: 0..127 = next pixel repeated b+1 times;
    129..255 = 257-b literal pixels."""
    out, lit = bytearray(), bytearray()

    def flush():
        while lit:
            chunk = lit[:128 * bpp]
            del lit[:128 * bpp]
            n = len(chunk) // bpp
            out.append(257 - n if n > 1 else 0)
            out.extend(chunk)
    for m in _run_re(bpp).finditer(line):
        n = (m.end() - m.start()) // bpp
        if n == 1:
            lit.extend(m[1])
            continue
        flush()
        while n:
            k = min(n, 128)
            out.append(k - 1)
            out.extend(m[1])
            n -= k
    flush()
    return bytes(out)


def _urf_page(pix: bytes, w: int, h: int, dpi: int, bpp: int) -> bytes:
    # bits/pixel, colour space, duplex 1 = one-sided, quality 4 = normal, media type/slot 0 = auto.
    cs = URF_SGRAY if bpp == 1 else URF_SRGB
    out = bytearray(struct.pack(">BBBB8xIII8x", 8 * bpp, cs, 1, 4, w, h, dpi))
    stride = w * bpp
    y = 0
    while y < h:
        row = pix[y * stride:(y + 1) * stride]
        rep = 1
        while y + rep < h and rep < 256 and pix[(y + rep) * stride:(y + rep + 1) * stride] == row:
            rep += 1
        out.append(rep - 1)
        out.extend(_urf_line(row, bpp))
        y += rep
    return bytes(out)


def _read_pnm(path: Path) -> tuple[int, int, int, bytes]:
    """-> (width, height, bytes per pixel, pixels) of a binary PGM (P5) or PPM (P6)."""
    d = path.read_bytes()
    m = re.match(rb"P([56])\s+(?:#[^\n]*\n\s*)*(\d+)\s+(\d+)\s+(\d+)\s", d)
    if not m or int(m[4]) != 255:
        raise ToolError("Ghostscript wrote an unexpected image format")
    return int(m[2]), int(m[3]), 1 if m[1] == b"5" else 3, d[m.end():]


@functools.cache
def gs_devices() -> set[str]:
    out = subprocess.run([GS, "-h"], capture_output=True, text=True, timeout=30).stdout
    return set(out.split())


def render(pdf: Path, pages: list[int], device: str, dpi: int, work: Path) -> bytes:
    pnm = device in ("pgmraw", "ppmraw")
    out = work / ("page-%03d.pnm" if pnm else "job.raster")
    cmd = [GS, "-q", "-dNOPAUSE", "-dBATCH", "-dSAFER", f"-sDEVICE={device}", f"-r{dpi}",
           "-sPAPERSIZE=a4", "-dFIXEDMEDIA", "-dPDFFitPage",
           f"-sPageList={','.join(map(str, pages))}", f"-sOutputFile={out}"]
    if device == "pwgraster":  # CUPS-raster family: ask for 8-bit sGray
        cmd += ["-dcupsColorSpace=18", "-dcupsBitsPerColor=8", "-dcupsColorOrder=0"]
    r = subprocess.run(cmd + [str(pdf)], capture_output=True, text=True, timeout=600)
    files = sorted(work.glob("page-*.pnm")) if pnm else [out]
    if r.returncode != 0 or not files or not files[0].exists():
        raise ToolError(f"Ghostscript could not render the file: {(r.stderr or r.stdout).strip()[-400:]}")
    if pnm:
        body = bytearray()
        for f in files:
            w, h, bpp, pix = _read_pnm(f)
            body += _urf_page(pix, w, h, dpi, bpp)
            f.unlink()  # a 600 dpi page is ~35 MB; don't keep them all
        return b"UNIRAST\0" + struct.pack(">I", len(files)) + bytes(body)
    return out.read_bytes()


JOB_STATES = {3: "pending", 4: "held", 5: "printing", 6: "stopped", 7: "canceled", 8: "aborted", 9: "completed"}
PRINTER_STATES = {3: "idle", 4: "printing", 5: "stopped"}

# ---------------- tools ----------------


def surface(fn):
    @functools.wraps(fn)
    def inner(*a, **kw):
        try:
            return fn(*a, **kw)
        except ToolError:
            raise
        except httpx.ConnectError as e:
            raise ToolError("Can't reach the printer. Is it on and connected to the home Wi-Fi? "
                            f"({PRINTER_URI})") from e
        except Exception as e:
            raise ToolError(f"{type(e).__name__}: {e}") from e
    return inner


@mcp.tool()
@surface
def print_file(source: str, pages: str | None = None, copies: int = 1, title: str = "Claude print") -> str:
    """Print a PDF or an image on the home printer (A4, black and white, one-sided).

    source: an https URL, a data:<mime>;base64,... URI, or a file path on the phone.
            For Word, slides, web pages or text: make a PDF first, then send the PDF.
    pages: optional, like "1-3,5". Default: all pages.
    copies: 1 to 10.
    A call may print at most MAX_PAGES sheets (pages x copies, default 30); split bigger jobs only if Tom agrees.
    """
    if not 1 <= copies <= 10:
        raise ToolError("copies must be 1 to 10")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DATA_DIR) as tmp:
        work = Path(tmp)
        pdf = to_pdf(load_input(source, work), work)
        wanted = parse_pages(pages, page_count(pdf))
        sheets = len(wanted) * copies
        if sheets > MAX_PAGES:
            raise ToolError(f"That is {sheets} sheets, over the limit of {MAX_PAGES} per call. "
                            "Ask Tom before printing it in parts.")
        attrs = printer_attrs()
        mime, device, dpi = pick_format(attrs)
        data = render(pdf, wanted, device, dpi, work)
        cmax = attrs.get("copies-supported", [(1, 1)])[0]
        printer_copies = isinstance(cmax, tuple) and cmax[1] >= copies
        rounds = 1 if printer_copies else copies
        job_attrs = [(T_INT, "copies", copies)] if printer_copies and copies > 1 else []
        ids = []
        for _ in range(rounds):
            _, groups = ipp(OP_PRINT_JOB, [(T_NAME, "requesting-user-name", "claude"),
                                           (T_NAME, "job-name", title[:60]),
                                           (T_MIME, "document-format", mime)], job_attrs, data)
            job = next((g for g in groups if g["_group"] == TAG_JOB), {})
            ids.append(job.get("job-id", ["?"])[0])
    return (f"Sent {len(wanted)} page(s) x {copies} cop{'y' if copies == 1 else 'ies'} "
            f"({mime}{' sGray' if device == 'pgmraw' else ' sRGB' if device == 'ppmraw' else ''}, {dpi} dpi). Job id(s): {', '.join(map(str, ids))}. "
            "Use printer_status to see whether it finished.")


@mcp.tool()
@surface
def printer_status() -> str:
    """Printer state, problems (paper jam, no paper, low toner), toner level and the latest jobs."""
    a = printer_attrs()
    lines = [
        f"Printer: {a.get('printer-make-and-model', ['?'])[0]}",
        f"State: {PRINTER_STATES.get(a.get('printer-state', [0])[0], '?')}",
        f"Problems: {', '.join(r for r in a.get('printer-state-reasons', []) if r != 'none') or 'none'}",
    ]
    for name, level in zip(a.get("marker-names", []), a.get("marker-levels", [])):
        lines.append(f"Toner {name}: {level}%" if level >= 0 else f"Toner {name}: unknown")
    if a.get("media-ready"):
        lines.append(f"Paper loaded: {', '.join(map(str, a['media-ready']))}")
    try:
        mime, device, dpi = pick_format(a)
        kind = {"pgmraw": "8-bit sGray", "ppmraw": "24-bit sRGB"}.get(device, device)
        lines.append(f"Server: print-mcp {VERSION}; sends {mime} {kind} at {dpi} dpi "
                     f"(printer lists URF: {','.join(a.get('urf-supported', [])) or '?'})")
    except Exception as e:
        lines.append(f"Server: print-mcp {VERSION}; format problem: {e}")
    try:
        _, groups = ipp(OP_GET_JOBS, [(T_KEYWORD, "which-jobs", "all"), (T_INT, "limit", 5),
                                      (T_KEYWORD, "requested-attributes",
                                       ["job-id", "job-name", "job-state", "job-state-reasons"])])
        for g in groups:
            if g["_group"] == TAG_JOB:
                lines.append(f"Job {g.get('job-id', ['?'])[0]} '{g.get('job-name', [''])[0]}': "
                             f"{JOB_STATES.get(g.get('job-state', [0])[0], '?')}")
    except Exception:
        pass  # some printers don't keep a job list; the state above is still useful
    return "\n".join(lines)


@mcp.tool()
@surface
def cancel_job(job_id: int) -> str:
    """Cancel a print job that hasn't finished (job id from print_file or printer_status)."""
    ipp(OP_CANCEL_JOB, [(T_INT, "job-id", job_id), (T_NAME, "requesting-user-name", "claude")])
    return f"Job {job_id} canceled."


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
            # Works whether Funnel passes /print/mcp through or strips the /print prefix.
            if scope["path"].startswith("/print/"):
                scope = dict(scope, path=scope["path"][len("/print"):])
        return await app(scope, receive, send)

    return guarded


if __name__ == "__main__":
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if "--check" in sys.argv:  # quick test from Termux: talks to the printer, prints nothing
        print(printer_status())
        print("Format:", pick_format(printer_attrs()))
    elif "--stdio" in sys.argv:
        mcp.run()
    else:
        import uvicorn
        uvicorn.run(http_app(), host="127.0.0.1", port=int(os.getenv("PORT", "8766")), log_level="warning")
