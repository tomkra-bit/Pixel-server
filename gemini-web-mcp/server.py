"""MCP server for the Gemini consumer app (gemini.google.com) via the user's own session cookies.

Runs on the always-on Pixel (Termux). Exposed over Streamable HTTP behind a token,
so claude.ai, the Claude mobile app and Claude Code can all reach it.
"""

import asyncio
import base64
import hmac
import io
import json
import mimetypes
import os
import re
import sys
import tempfile
import time
from pathlib import Path

import httpx
from gemini_webapi import GeminiClient
from gemini_webapi.constants import AccountStatus
import functools

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.utilities.types import Image
from mcp.server.transport_security import TransportSecuritySettings

try:
    from PIL import Image as PILImage
except ImportError:  # Pillow is optional: without it, full-size images go back to Claude as-is
    PILImage = None

DATA_DIR = Path(os.getenv("GEMINI_DATA_DIR", Path.home() / "gemini-data")).expanduser()
OUT_DIR = Path(os.getenv("GEMINI_OUTPUT_DIR", DATA_DIR / "images")).expanduser()
COOKIE_FILE = DATA_DIR / "cookies.json"  # {"__Secure-1PSID": "...", "__Secure-1PSIDTS": "..."}
os.environ.setdefault("GEMINI_COOKIE_PATH", str(DATA_DIR / "cookie-cache"))  # where the lib persists rotated cookies

AUTH_TOKEN = os.getenv("MCP_AUTH_TOKEN", "")
PUBLIC_URL = os.getenv("PUBLIC_URL", "").rstrip("/")  # e.g. https://pixel.tailnet.ts.net
PREVIEW_MAX_PX = 1568  # what Claude sees; the full-size original stays on disk

mcp = MCPServer(
    "gemini-web",
    instructions=(
        "Tools that talk to Gemini (gemini.google.com) using the user's own subscription. "
        "Use generate_image/edit_image for Nano Banana images, ask_gemini for a second opinion, "
        "review_file to have Gemini check a document or image Claude produced."
    ),
)

_client: GeminiClient | None = None
_lock = asyncio.Lock()


async def client() -> GeminiClient:
    global _client
    async with _lock:
        if _client is None:
            if not COOKIE_FILE.exists():
                raise RuntimeError(f"Missing {COOKIE_FILE}. Export __Secure-1PSID/__Secure-1PSIDTS from Chrome.")
            ck = json.loads(COOKIE_FILE.read_text())
            c = GeminiClient(ck["__Secure-1PSID"], ck.get("__Secure-1PSIDTS"))
            await c.init(timeout=300, auto_close=False, auto_refresh=True)
            # Gemini silently serves logged-out guests; refuse that instead of running without the subscription.
            if c.account_status != AccountStatus.AVAILABLE:
                await c.close()
                raise RuntimeError(
                    f"Gemini login failed ({c.account_status.name}: {c.account_status.description}). "
                    f"Re-export cookies from Chrome into {COOKIE_FILE}."
                )
            _client = c
        return _client


# ---------- input / output helpers ----------

async def load_input(src: str) -> Path:
    """URL, data: URI or a path on the phone -> local file path (the lib uploads from paths)."""
    tmp = DATA_DIR / "inputs"
    tmp.mkdir(parents=True, exist_ok=True)
    if src.startswith("data:"):
        m = re.match(r"data:([^;]+);base64,(.*)", src, re.S)
        if not m:
            raise ValueError("Invalid data URI")
        ext = mimetypes.guess_extension(m[1]) or ".bin"
        p = tmp / f"{time.time_ns()}{ext}"
        p.write_bytes(base64.b64decode(m[2]))
        return p
    if re.match(r"https?://", src):
        async with httpx.AsyncClient(follow_redirects=True, timeout=60) as h:
            r = await h.get(src)
            r.raise_for_status()
        ext = mimetypes.guess_extension(r.headers.get("content-type", "").split(";")[0]) \
            or Path(httpx.URL(src).path).suffix or ".bin"
        p = tmp / f"{time.time_ns()}{ext}"
        p.write_bytes(r.content)
        return p
    p = Path(src).expanduser()
    if not p.is_file():
        raise FileNotFoundError(src)
    return p


def preview(path: Path) -> Image:
    if PILImage is None:
        return Image(path=path)
    im = PILImage.open(path)
    im.thumbnail((PREVIEW_MAX_PX, PREVIEW_MAX_PX))
    buf = io.BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=88)
    return Image(data=buf.getvalue(), format="jpeg")


def slug(text: str) -> str:
    return re.sub(r"[^\w]+", "-", text, flags=re.U).strip("-")[:40] or "image"


async def image_reply(out, hint: str) -> list:
    if not out.images:
        return [f"Gemini returned no image. Its reply:\n{out.text}"]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d_%H%M%S")
    parts, lines = [], []
    for i, img in enumerate(out.images, 1):
        saved = Path(await img.save(path=str(OUT_DIR), filename=f"{stamp}_{slug(hint)}_{i}.png"))
        parts.append(preview(saved))
        line = str(saved)
        if PUBLIC_URL:
            line += f"\n  full size: {PUBLIC_URL}/files/{saved.name}  (needs the same key)"
        lines.append(line)
    if out.text:
        parts.append(out.text)
    parts.append("Saved:\n" + "\n".join(lines))
    return parts


# ---------- tools ----------

def surface(fn):
    """Show Claude the real error (expired cookies, quota, bad URL) instead of a generic message."""
    @functools.wraps(fn)
    async def inner(*a, **kw):
        try:
            return await fn(*a, **kw)
        except Exception as e:
            raise ToolError(f"{type(e).__name__}: {e}") from e
    return inner


@mcp.tool()
@surface
async def generate_image(prompt: str, model: str | None = None, keep_in_history: bool = False) -> list:
    """Generate an image with Nano Banana in the user's Gemini app.

    Write a full scene description, not keywords; put aspect ratio / style in the prompt
    (e.g. "16:9, flat vector illustration"). model: optional, see list_models.
    keep_in_history: show this chat in the user's Gemini history (default off).
    """
    c = await client()
    out = await c.generate_content(f"Generate an image: {prompt}", model=model, temporary=not keep_in_history)
    return await image_reply(out, prompt)


@mcp.tool()
@surface
async def edit_image(images: list[str], prompt: str, model: str | None = None, keep_in_history: bool = False) -> list:
    """Edit or combine images with Nano Banana (remove background, restyle, merge, add/remove objects).

    images: URLs, data:<mime>;base64,... URIs, or file paths on the server.
    """
    c = await client()
    files = [await load_input(s) for s in images]
    out = await c.generate_content(prompt, files=files, model=model, temporary=not keep_in_history)
    return await image_reply(out, prompt)


@mcp.tool()
@surface
async def ask_gemini(prompt: str, model: str | None = None, deep_think: bool = False) -> str:
    """Ask Gemini a question — for an independent second opinion or cross-check of Claude's answer."""
    c = await client()
    out = await c.generate_content(prompt, model=model, temporary=True, extended_thinking=deep_think)
    return out.text or "(empty reply)"


@mcp.tool()
@surface
async def review_file(files: list[str], instruction: str = "Review this critically. List concrete errors, "
                      "weak points and what to fix, most important first.", model: str | None = None) -> str:
    """Have Gemini review files Claude produced (PDF, image, slides export, text).

    files: URLs, data: URIs, or file paths on the server.
    """
    c = await client()
    paths = [await load_input(s) for s in files]
    out = await c.generate_content(instruction, files=paths, model=model, temporary=True)
    return out.text or "(empty reply)"


@mcp.tool()
@surface
async def list_models() -> str:
    """List the Gemini models this account can use (pass model_name to the other tools)."""
    c = await client()
    models = c.list_models() or []
    return "\n".join(
        f"{m.model_name}  —  {m.display_name}{'' if m.is_available else '  (unavailable)'}" for m in models
    ) or "No models reported."


# ---------- HTTP app with token auth ----------

def http_app():
    from starlette.responses import FileResponse, PlainTextResponse

    if len(AUTH_TOKEN) < 24:
        sys.exit("Set MCP_AUTH_TOKEN (24+ chars) before exposing the server.")

    app = mcp.streamable_http_app(
        stateless_http=True,
        json_response=True,
        host="0.0.0.0",
        # Token auth below is the gate; the public hostname comes from Tailscale Funnel.
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    def ok(scope) -> bool:
        from urllib.parse import parse_qs
        qs = parse_qs(scope.get("query_string", b"").decode())
        got = (qs.get("key") or [""])[0]
        if not got:
            for k, v in scope.get("headers", []):
                if k == b"authorization":
                    got = v.decode().removeprefix("Bearer ").strip()
        return hmac.compare_digest(got.encode(), AUTH_TOKEN.encode())

    async def guarded(scope, receive, send):
        if scope["type"] == "http":
            if not ok(scope):
                return await PlainTextResponse("Unauthorized", 401)(scope, receive, send)
            path = scope["path"]
            if path.startswith("/files/"):
                f = (OUT_DIR / Path(path).name).resolve()
                if f.parent != OUT_DIR.resolve() or not f.is_file():
                    return await PlainTextResponse("Not found", 404)(scope, receive, send)
                return await FileResponse(f)(scope, receive, send)
        return await app(scope, receive, send)

    return guarded


if __name__ == "__main__":
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if "--stdio" in sys.argv:
        mcp.run()
    else:
        import uvicorn
        uvicorn.run(http_app(), host="127.0.0.1", port=int(os.getenv("PORT", "8765")), log_level="warning")
