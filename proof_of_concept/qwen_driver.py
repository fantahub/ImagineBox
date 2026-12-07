"""Pixel-only optional offline Qwen3-1.7B driver for ImagineBox Review Demo.

Containment invariants:
- Reads ONLY the raw RGB terminal frame (`uint8[420, 760, 3]`) via fixed-grid pixel template matching,
  including multi-line `... ` continuation rows across all 5 themes.
  Never accesses `Session.history`, `Session.env`, or internal Python strings.
- Optional: runs local `llama-server` (`Qwen3-1.7B-Q4_0.gguf`) offline on loopback when installed.
"""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import threading
import time

import numpy as np
from PIL import Image, ImageDraw

from .live_terminal import BG_HEX, BG_RGB, CARET_RGBS, CHARSET, FONT, PAD_X, ROW, TEXT_Y, VISIBLE, W

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def _find_llama_server() -> Path:
    env_bin = os.environ.get("IMAGINEBOX_LLAMA_SERVER", "").strip()
    if env_bin and Path(env_bin).is_file():
        return Path(env_bin)
    on_path = shutil.which("llama-server")
    if on_path:
        return Path(on_path)
    return ROOT / "bin" / "llama-server.exe"


def _find_qwen_model() -> Path:
    env_model = os.environ.get("IMAGINEBOX_QWEN_MODEL", "").strip()
    if env_model and Path(env_model).is_file():
        return Path(env_model)
    return ROOT / "models" / "Qwen3-1.7B-Q4_0.gguf"


DEFAULT_LLAMA = _find_llama_server()
CODER_MODELS = [
    {
        "id": "qwen3-1.7b-q4_0",
        "label": "Qwen3-1.7B · Q4_0 (1.05 GB · Optional Offline CPU/RAM)",
        "quant": "Q4_0 GGUF",
        "path": _find_qwen_model(),
        "hf_url": "https://huggingface.co/Qwen/Qwen3-1.7B-GGUF/resolve/main/Qwen3-1.7B-Q4_0.gguf",
    },
]
HOST = "127.0.0.1"
PORT = int(os.environ.get("IMAGINEBOX_QWEN_PORT", "8785"))
DEFAULT_GOAL = "write a 4-line integer calculation, verify the final result with assert, then reply DONE."

# ------------------------------------------------- pure-pixel screen reader
_OCR_CHARS = "".join(chr(c) for c in range(0x20, 0x7F))
_BG = np.array(BG_RGB, dtype=np.float32)
_CARETS = [np.array(c, dtype=np.uint8) for c in CARET_RGBS]


def _build_templates():
    chars = list(_OCR_CHARS)
    masks = []
    for ch in chars:
        im = Image.new("RGB", (10, 22), BG_HEX)
        ImageDraw.Draw(im).text((0, 0), ch, font=FONT, fill="#ffffff")
        arr = np.asarray(im, dtype=np.float32)
        diff = np.linalg.norm(arr - _BG, axis=2)
        hi = float(diff.max())
        if hi > 1.0:
            diff /= hi
        masks.append(diff)
    return chars, np.stack(masks, axis=0)


_CHARS, _STACK = _build_templates()


def read_frame_pixels(rgb: np.ndarray) -> list[str]:
    """Read visible console text strictly from raw RGB frame pixels (`uint8[420, 760, 3]`)."""
    bg = rgb[TEXT_Y + ROW * (VISIBLE - 1) + 18, W - 6].astype(np.float32)
    lines = []
    cols = (W - PAD_X) // 10
    for r in range(VISIBLE):
        y0 = TEXT_Y + r * ROW
        row_chars = []
        for c in range(cols):
            x0 = PAD_X + c * 10
            raw = rgb[y0:y0 + 22, x0:x0 + 10]
            patch = raw.astype(np.float32)
            for caret_rgb in _CARETS:
                patch[np.all(raw == caret_rgb, axis=2)] = bg
            diff = np.linalg.norm(patch - bg, axis=2)
            hi = float(diff.max())
            if hi < 18.0:
                row_chars.append(" ")
                continue
            norm = diff / hi
            dists = np.abs(_STACK - norm[None, :, :]).mean(axis=(1, 2))
            row_chars.append(_CHARS[int(np.argmin(dists))])
        text = "".join(row_chars).rstrip()
        if text:
            lines.append(text)
    return lines


def parse_pixel_turns(screen_lines: list[str]) -> list[tuple[str, str]]:
    """Pair visible `>>> cmd` (+ `... cont`) rows with their following output rows."""
    turns = []
    i = 0
    while i < len(screen_lines):
        ln = screen_lines[i]
        if ln.startswith(">>> "):
            cmd_parts = [ln[4:]]
            while i + 1 < len(screen_lines) and screen_lines[i + 1].startswith("... "):
                i += 1
                cmd_parts.append(screen_lines[i][4:])
            cmd = "\n".join(cmd_parts).strip()
            outs = []
            while i + 1 < len(screen_lines) and not screen_lines[i + 1].startswith((">>>", "...")):
                i += 1
                outs.append(screen_lines[i].strip())
            if cmd and not cmd.startswith("#"):
                turns.append((cmd, "\n".join(outs)))
        i += 1
    return turns


_SYSTEM = (
    "You are coding in an offline emulated Python REPL.\n"
    "Output ONLY the next valid Python statement (no markdown backticks, no prose, no URLs):\n"
    "  import math | numpy as np | statistics | random | json | re | collections | datetime\n"
    "  name = expr   |   name += expr   |   a, b = expr1, expr2\n"
    "  print(expr)\n"
    "  assert expr == expr\n"
    "  DONE\n"
    "Reply `DONE` when the goal is satisfied."
)


def _sanitize_line(raw: str) -> str:
    text = raw.strip().strip("`").strip()
    if text.startswith(">>>"):
        text = text[3:].strip()
    if text.upper() == "DONE":
        return "DONE"
    cleaned = "".join(ch for ch in text if ch in CHARSET and ch != "\n")
    return cleaned[:160].strip()


class QwenTerminalAgent:
    """Manages optional local offline llama-server subprocess."""

    def __init__(self):
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._loaded_path: Path | None = None
        self.models = [
            {
                "id": m["id"],
                "label": m["label"],
                "quant": m["quant"],
                "file": m["path"].name,
                "hf_url": m["hf_url"],
                "path": m["path"],
                "installed": m["path"].is_file(),
            }
            for m in CODER_MODELS
        ]
        first = self.models[0]
        self.model_id: str = first["id"]
        self.model_path: Path | None = first["path"] if first["installed"] else None
        self.llama_bin = DEFAULT_LLAMA if DEFAULT_LLAMA.is_file() else None

    @property
    def available(self) -> bool:
        return self.llama_bin is not None and self.model_path is not None

    @property
    def running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    @property
    def model_label(self) -> str:
        return self.model_path.stem if self.model_path else "Qwen3-1.7B (optional · offline)"

    def catalog(self) -> list[dict]:
        return [{k: v for k, v in m.items() if k != "path"} for m in self.models]

    def select_model(self, model_id: str) -> str:
        entry = next((m for m in self.models if m["id"] == model_id and m["installed"]), None)
        if entry is None:
            raise ValueError("Optional local GGUF checkpoint is not installed in models/")
        self.model_id = entry["id"]
        self.model_path = entry["path"]
        return self.model_label

    def _healthy(self) -> bool:
        try:
            conn = http.client.HTTPConnection(HOST, PORT, timeout=0.6)
            conn.request("GET", "/health")
            resp = conn.getresponse()
            resp.read()
            conn.close()
            return resp.status == 200
        except OSError:
            return False

    def ensure_server(self, wait: float = 15.0) -> None:
        if not self.available:
            raise RuntimeError("Optional Qwen3-1.7B GGUF / llama-server not installed — use Guided Review Scenarios or type/paste directly.")
        with self._lock:
            if self._loaded_path == self.model_path and self._healthy():
                return
            if self._proc is not None and self._proc.poll() is None:
                self._proc.terminate()
            flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
            self._proc = subprocess.Popen(
                [
                    str(self.llama_bin), "--model", str(self.model_path),
                    "--host", HOST, "--port", str(PORT), "--ctx-size", "2048",
                    "--n-gpu-layers", "0", "--threads", "8",
                    "--no-cache-prompt", "--log-disable", "--offline",
                ],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=flags, close_fds=True,
            )
            self._loaded_path = self.model_path
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if self._healthy():
                return
            time.sleep(0.2)
        raise RuntimeError("Timed out starting local llama-server.")

    def propose_line(self, rgb: np.ndarray, goal: str, temp: float = 0.2, prompt_lines: int = 0) -> dict:
        self.ensure_server()
        t_pix = time.perf_counter()
        screen_lines = read_frame_pixels(rgb)
        turns = parse_pixel_turns(screen_lines)
        pixel_ms = (time.perf_counter() - t_pix) * 1000.0
        if prompt_lines >= 12:
            return {"line": "DONE", "ms": round(pixel_ms, 2), "pixel_ms": round(pixel_ms, 2), "llm_ms": 0.0, "screen_lines": len(screen_lines), "model": self.model_label}
        prior = "\n".join(f">>> {c}\n    {o}" if o else f">>> {c}" for c, o in turns)
        prompt = (
            f"<|im_start|>system\n{_SYSTEM}<|im_end|>\n"
            f"<|im_start|>user\n{prior}\nGoal: {goal or DEFAULT_GOAL}<|im_end|>\n"
            f"<|im_start|>assistant\n<think>\n\n</think>\n\n"
        )
        body = json.dumps({"prompt": prompt, "temperature": temp, "top_p": 0.85, "seed": secrets.randbits(24), "n_predict": 64, "cache_prompt": False, "stop": ["\n", "<|im_end|>"]})
        t0 = time.perf_counter()
        conn = http.client.HTTPConnection(HOST, PORT, timeout=15)
        conn.request("POST", "/completion", body, {"Content-Type": "application/json"})
        resp = conn.getresponse()
        raw_bytes = resp.read()
        conn.close()
        llm_ms = (time.perf_counter() - t0) * 1000.0
        cand = _sanitize_line(json.loads(raw_bytes).get("content", "")) or "DONE"
        return {"line": cand, "ms": round(pixel_ms + llm_ms, 2), "pixel_ms": round(pixel_ms, 2), "llm_ms": round(llm_ms, 2), "screen_lines": len(screen_lines), "model": self.model_label}

    def close(self) -> None:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                self._proc.terminate()
            self._proc = None
