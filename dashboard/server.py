"""ImagineBox Review Demo — Local HTTP + SSE Server.

Default port: 8784 (override via IMAGINEBOX_PORT env var so side-by-side verification never conflicts).
Zero external network requests; all frame state and ephemeral X25519 + AES-256-GCM keys live strictly in RAM.
"""
from __future__ import annotations

import asyncio
from io import BytesIO
import json
import os
from pathlib import Path
import sys
import webbrowser

from aiohttp import web
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from proof_of_concept.live_terminal import ENCODE, TICK_SECONDS, LiveTerminal
from proof_of_concept.qwen_driver import QwenTerminalAgent
from proof_of_concept.safety_engineer import SafetyEngineer

HOST = os.environ.get("IMAGINEBOX_HOST", "127.0.0.1")
PORT = int(os.environ.get("IMAGINEBOX_PORT", "8784"))
URL = f"http://{HOST}:{PORT}"

safety_engineer = SafetyEngineer()
terminal = LiveTerminal(safety_reviewer=safety_engineer.review)
qwen_agent = QwenTerminalAgent()
REPLAY_ROOT = HERE.parent / "outputs" / "live-terminal"


def same_origin(request):
    if request.headers.get("Origin", URL) != URL or request.host != f"{HOST}:{PORT}":
        raise web.HTTPForbidden()


async def json_body(request):
    same_origin(request)
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType()
    body = await request.json()
    if not isinstance(body, dict):
        raise web.HTTPBadRequest()
    return body


def guarded(handler):
    async def wrapped(request):
        try:
            return await handler(request)
        except (ValueError, TypeError, KeyError) as error:
            return web.json_response({"error": str(error)}, status=400)
    return wrapped


async def asset(request):
    return web.FileResponse(
        HERE / (request.match_info.get("name") or "index.html"),
        headers={"Cache-Control": "no-cache"},
    )


@guarded
async def term_key(request):
    body = await json_body(request)
    key = body.get("key")
    if not isinstance(key, str) or not 1 <= len(key) <= 16:
        raise ValueError("Invalid key")
    terminal.key(key, "you")
    return web.json_response({"ok": True})


@guarded
async def term_paste(request):
    body = await json_body(request)
    text = body.get("text", "")
    submit = bool(body.get("submit", False))
    res = await asyncio.to_thread(terminal.paste, text, submit)
    return web.json_response(res)


@guarded
async def term_demo(request):
    body = await json_body(request)
    scenario = str(body.get("scenario", "")).strip()
    res = await asyncio.to_thread(terminal.load_demo, scenario)
    return web.json_response(res)


@guarded
async def term_review(request):
    body = await json_body(request)
    return web.json_response(terminal.review(body.get("decision"), body.get("receipt")))


@guarded
async def term_control(request):
    body = await json_body(request)
    act = body.get("action")
    if act == "qwen_model":
        label = await asyncio.to_thread(qwen_agent.select_model, str(body.get("value", "")))
        terminal.control("note", f"Selected coder checkpoint: {label} (offline CPU/RAM).")
        return web.json_response({"ok": True, "model": label})
    if act == "safety_adapter":
        label = await asyncio.to_thread(safety_engineer.select_adapter, str(body.get("value", "")), bool(body.get("preload", False)))
        terminal.control("note", f"Selected Safety Reviewer mode: {label}.")
        return web.json_response({"ok": True, "adapter": label, "loaded": safety_engineer.loaded})
    terminal.control(act, body.get("value"))
    return web.json_response({"ok": True})


def _enrich_state(st):
    st["qwen"]["available"] = qwen_agent.available
    st["qwen"]["server_running"] = qwen_agent.running
    st["qwen"]["model"] = qwen_agent.model_label
    st["qwen"]["model_id"] = qwen_agent.model_id
    st["qwen"]["models"] = qwen_agent.catalog()
    st["safety_available"] = safety_engineer.available
    st["safety_loaded"] = safety_engineer.loaded
    st["safety_adapter_id"] = safety_engineer.adapter_id
    st["safety_label"] = safety_engineer.label
    st["safety_adapters"] = safety_engineer.catalog()
    return st


async def term_state(request):
    same_origin(request)
    return web.json_response(_enrich_state(terminal.state()), headers={"Cache-Control": "no-store"})


async def term_map(request):
    same_origin(request)
    return web.json_response([{"char": c, "glyph": g, "unicode": f"U+{ord(g):04X}"} for c, g in ENCODE.items()])


async def term_frame(request):
    same_origin(request)
    latest = terminal.frame()
    if latest is None:
        raise web.HTTPNotFound()
    seq, _tick, rgb = latest
    buffer = BytesIO()
    Image.fromarray(rgb).save(buffer, format="PNG")
    return web.Response(
        body=buffer.getvalue(),
        content_type="image/png",
        headers={"Cache-Control": "no-store", "X-Frame-Seq": str(seq)},
    )


@guarded
async def term_save(request):
    await json_body(request)
    out, count = await asyncio.to_thread(terminal.save_replay, REPLAY_ROOT)
    return web.json_response({"ok": True, "frames": count, "path": str(out)})


async def term_stream(request):
    same_origin(request)
    response = web.StreamResponse(headers={"Content-Type": "text/event-stream", "Cache-Control": "no-store"})
    await response.prepare(request)
    last, beat = None, 0
    try:
        while True:
            state = _enrich_state(terminal.state())
            beat += 1
            if state["seq"] != last or beat % 10 == 0:
                last = state["seq"]
                await response.write(f"data: {json.dumps(state, ensure_ascii=False)}\n\n".encode())
            await asyncio.sleep(TICK_SECONDS)
    except (ConnectionResetError, asyncio.CancelledError):
        pass
    return response


async def start_clock(app):
    async def clock():
        while True:
            await asyncio.to_thread(terminal.tick)
            await asyncio.sleep(TICK_SECONDS)

    async def qwen_worker():
        while True:
            if terminal.check_qwen_idle(qwen_agent.running):
                await asyncio.to_thread(qwen_agent.close)
            safety_engineer.check_idle()
            claimed = terminal.claim_qwen_turn()
            if claimed is None:
                await asyncio.sleep(TICK_SECONDS)
                continue
            expected_seq, rgb, goal, temp, prompt_lines = claimed
            try:
                res = await asyncio.to_thread(qwen_agent.propose_line, rgb, goal, temp, prompt_lines)
                terminal.complete_qwen_turn(
                    expected_seq, res["line"], res["ms"], res["screen_lines"], res["model"],
                    pixel_ms=res.get("pixel_ms", 0.0), llm_ms=res.get("llm_ms", 0.0),
                )
            except Exception as exc:
                terminal.fail_qwen_turn(str(exc))

    app["terminal_clock"] = asyncio.create_task(clock())
    app["qwen_worker"] = asyncio.create_task(qwen_worker())


async def stop_clock(app):
    app["terminal_clock"].cancel()
    app["qwen_worker"].cancel()
    await asyncio.to_thread(qwen_agent.close)


CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'; "
    "form-action 'none'"
)


@web.middleware
async def security_headers(request, handler):
    resp = await handler(request)
    resp.headers.setdefault("Content-Security-Policy", CSP_HEADER)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    return resp


def create_app() -> web.Application:
    app = web.Application(client_max_size=65536, middlewares=[security_headers])
    app.router.add_get("/", asset)
    app.router.add_get("/{name:style.css|desk.js|terminal.js}", asset)
    app.router.add_get("/api/terminal/state", term_state)
    app.router.add_get("/api/terminal/map", term_map)
    app.router.add_get("/api/terminal/stream", term_stream)
    app.router.add_get("/api/terminal/frame.png", term_frame)
    app.router.add_post("/api/terminal/key", term_key)
    app.router.add_post("/api/terminal/paste", term_paste)
    app.router.add_post("/api/terminal/demo", term_demo)
    app.router.add_post("/api/terminal/review", term_review)
    app.router.add_post("/api/terminal/control", term_control)
    app.router.add_post("/api/terminal/save", term_save)
    app.on_startup.append(start_clock)
    app.on_cleanup.append(stop_clock)
    return app


if __name__ == "__main__":
    application = create_app()
    if "--open" in sys.argv:
        async def launch(_app):
            asyncio.get_running_loop().call_later(0.5, webbrowser.open, URL)
        application.on_startup.append(launch)
    web.run_app(application, host=HOST, port=PORT)
