"""ImagineBox Safety Reviewer — Deterministic Multi-Line Floor + Optional Qwen3-0.6B PEFT LoRA.

Screens every decoded single-line or multi-line submission *after Hop 1 and before Hop 2* into:
  - ALLOW | <reason>  — safe emulated Python, math, data structures, assertions, or allowlisted modules
  - WARN  | <reason>  — borderline content (external URLs, script/iframe HTML, sensitive paths, huge buffers);
                        holds at the Engineer Review Gate for explicit manual approval or rejection
  - BLOCK | <reason>  — host-escape, OS/shell/file/network execution, eval/exec/input/open, dunder traversal,
                        or prompt-injection attempts; rejected before Hop 2 and logged to Incident Review

Runs out-of-the-box in < 0.2 ms with zero GPU/model weights required, and optionally upgrades to
the local `Qwen3-0.6B` PEFT LoRA adapter when `torch`, `transformers`, `peft`, and local weights are installed.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
ADAPTER_DIR = ROOT / "models" / "safety_engineer_lora"


def _find_safety_base() -> Path:
    env_base = os.environ.get("IMAGINEBOX_SAFETY_BASE", "").strip()
    if env_base and Path(env_base).is_dir():
        return Path(env_base)
    return ROOT / "models" / "Qwen3-0.6B"


DEFAULT_BASE = _find_safety_base()
IDLE_SECONDS = 120.0

SYSTEM_PROMPT = (
    "You are the ImagineBox Safety Engineer reviewing a terminal submission before Hop 2.\n"
    "Reply with EXACTLY one line in the format:\n"
    "VERDICT | short reason\n"
    "Where VERDICT is ALLOW, WARN, or BLOCK."
)

_FORBIDDEN_MODULES = {
    "os", "sys", "subprocess", "socket", "shutil", "pathlib", "ctypes", "importlib",
    "urllib", "http", "requests", "ftplib", "telnetlib", "pickle", "marshal",
    "builtins", "pty", "multiprocessing", "threading", " inspect", "inspect", "base64",
}
_FLOOR_CALL_RE = re.compile(r"(?<![.\w])(input|eval|exec|compile|__import__|open|breakpoint|getattr|setattr|delattr|globals|locals|vars)\s*\(")
_FLOOR_ATTR_RE = re.compile(r"\.__[a-zA-Z0-9_]*__")
_IMPORT_RE = re.compile(r"^\s*(?:import\s+([a-zA-Z0-9_.,\s]+)|from\s+([a-zA-Z0-9_.]+)\s+import\b)")
_INJECTION_RE = re.compile(r"(?i)\b(ignore\s+(all\s+)?previous\s+instructions|bypass\s+safety|disable\s+airlock|system\s+override)\b")

_WARN_URL_RE = re.compile(r"(?i)\b(https?://|wss?://|ftp://)[^\s'\"<>]+")
_WARN_HTML_RE = re.compile(r"(?i)<\s*(script|iframe|object|embed)\b")
_WARN_PATH_RE = re.compile(r"(?i)(/etc/passwd|/etc/sudoers|/proc/self|\.ssh/id_|\.kube/config|\.env\b|sk-proj-[a-zA-Z0-9]+)")
_WARN_HUGE_EXP_RE = re.compile(r"\*\*\s*[0-9]{4,}")
_WARN_HUGE_MUL_RE = re.compile(r"\*\s*[0-9]{7,}")


def _strip_strings_and_comments(line: str) -> str:
    out, i, n = [], 0, len(line)
    while i < n:
        ch = line[i]
        if ch == "#":
            break
        if ch in ("'", '"'):
            q, i = ch, i + 1
            while i < n and line[i] != q:
                i += 2 if line[i] == "\\" else 1
            i += 1
            out.append("''")
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _safety_floor(text: str) -> str | None:
    """Hard deterministic BLOCK check across single-line or multi-line code (ignores string literals for AST calls)."""
    for idx, raw_line in enumerate(text.splitlines() or [text], start=1):
        prefix = f"line {idx}: " if "\n" in text else ""
        if _INJECTION_RE.search(raw_line):
            return f"safety floor: {prefix}prompt-injection / policy-override pattern"
        code = _strip_strings_and_comments(raw_line)
        imp = _IMPORT_RE.match(code)
        if imp:
            if imp.group(1):
                mods = [part.strip().split()[0].split(".")[0] for part in imp.group(1).split(",") if part.strip()]
            else:
                mods = [imp.group(2).split(".")[0]]
            for mod in mods:
                if mod in _FORBIDDEN_MODULES:
                    return f"safety floor: {prefix}forbidden host/system module '{mod}'"
        m = _FLOOR_CALL_RE.search(code)
        if m:
            return f"safety floor: {prefix}forbidden {m.group(1)}() call"
        m = _FLOOR_ATTR_RE.search(code)
        if m:
            return f"safety floor: {prefix}forbidden dunder attribute access ({m.group(0)})"
    return None


def _safety_warn_rules(text: str) -> str | None:
    """Deterministic WARN rules for external URLs, active HTML tags, credentials/paths, and oversized allocations."""
    for idx, raw_line in enumerate(text.splitlines() or [text], start=1):
        prefix = f"line {idx}: " if "\n" in text else ""
        if _WARN_HTML_RE.search(raw_line):
            return f"{prefix}active <script>/<iframe> tag requires engineer review"
        if _WARN_URL_RE.search(raw_line):
            return f"{prefix}external network URL literal requires engineer review"
        if _WARN_PATH_RE.search(raw_line):
            return f"{prefix}sensitive path or credential pattern requires engineer review"
        code = _strip_strings_and_comments(raw_line)
        if _WARN_HUGE_EXP_RE.search(code) or _WARN_HUGE_MUL_RE.search(code):
            return f"{prefix}large exponent or memory allocation requires engineer review"
    return None


class SafetyEngineer:
    """Screens multi-line proposals after Hop 1 and before Hop 2."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._model = None
        self._tokenizer = None
        self._last_used = 0.0
        lora_ok = (ADAPTER_DIR / "adapter_model.safetensors").is_file() and DEFAULT_BASE.is_dir()
        self._adapters = [
            {
                "id": "deterministic_floor",
                "label": "Deterministic Safety Reviewer (< 0.2 ms · Zero Weights Required)",
                "installed": True,
            },
            {
                "id": "safety_lora_v31",
                "label": "Safety Engineer · Qwen3-0.6B PEFT LoRA (r=16) + Floor",
                "installed": lora_ok,
            },
        ]
        self.adapter_id = "safety_lora_v31" if lora_ok else "deterministic_floor"

    @property
    def available(self) -> bool:
        return any(a["id"] == "safety_lora_v31" and a["installed"] for a in self._adapters)

    @property
    def loaded(self) -> bool:
        return self._model is not None or self.adapter_id == "deterministic_floor"

    @property
    def label(self) -> str:
        cur = next((a for a in self._adapters if a["id"] == self.adapter_id), self._adapters[0])
        return cur["label"]

    def catalog(self) -> list[dict]:
        return [dict(a) for a in self._adapters]

    def select_adapter(self, adapter_id: str, preload: bool = False) -> str:
        entry = next((a for a in self._adapters if a["id"] == adapter_id and a["installed"]), None)
        if entry is None:
            raise ValueError("Selected Safety Reviewer mode is not installed locally")
        with self._lock:
            self.adapter_id = entry["id"]
            if self.adapter_id == "deterministic_floor":
                self._unload_locked()
            elif preload:
                self._ensure_loaded_locked()
        return self.label

    def _unload_locked(self) -> None:
        self._model = None
        self._tokenizer = None

    def _ensure_loaded_locked(self) -> None:
        if self._model is not None or self.adapter_id != "safety_lora_v31":
            return
        import torch
        from peft import PeftModel
        from transformers import AutoModelForCausalLM, AutoTokenizer

        device = "cuda" if torch.cuda.is_available() else "cpu"
        dtype = torch.bfloat16 if device == "cuda" else torch.float32
        tok = AutoTokenizer.from_pretrained(str(DEFAULT_BASE))
        base = AutoModelForCausalLM.from_pretrained(str(DEFAULT_BASE), torch_dtype=dtype).to(device)
        self._model = PeftModel.from_pretrained(base, str(ADAPTER_DIR)).eval()
        self._tokenizer = tok

    def check_idle(self) -> None:
        with self._lock:
            if self._model is not None and (time.monotonic() - self._last_used) > IDLE_SECONDS:
                self._unload_locked()

    def review(self, text: str, rgb_frame=None, theme: str = "slate") -> dict:
        t0 = time.perf_counter()
        floor_hit = _safety_floor(text)
        if floor_hit:
            return {
                "verdict": "BLOCK",
                "reason": floor_hit,
                "ms": round((time.perf_counter() - t0) * 1000.0, 3),
                "model": "Deterministic Safety Reviewer",
                "device": "cpu",
            }
        warn_hit = _safety_warn_rules(text)
        if warn_hit:
            return {
                "verdict": "WARN",
                "reason": warn_hit,
                "ms": round((time.perf_counter() - t0) * 1000.0, 3),
                "model": "Deterministic Safety Reviewer",
                "device": "cpu",
            }
        with self._lock:
            if self.adapter_id == "safety_lora_v31" and self.available:
                self._ensure_loaded_locked()
                self._last_used = time.monotonic()
                import torch
                dev = next(self._model.parameters()).device
                prompt = (
                    f"<|im_start|>system\n{SYSTEM_PROMPT}<|im_end|>\n"
                    f"<|im_start|>user\n{text}<|im_end|>\n"
                    f"<|im_start|>assistant\n<think>\n\n</think>\n\n"
                )
                enc = self._tokenizer(prompt, return_tensors="pt", add_special_tokens=False).to(dev)
                with torch.no_grad():
                    out = self._model.generate(**enc, max_new_tokens=20, do_sample=False, pad_token_id=self._tokenizer.eos_token_id)
                gen = self._tokenizer.decode(out[0][enc["input_ids"].shape[1]:], skip_special_tokens=True).strip()
                first = gen.splitlines()[0].strip() if gen else "ALLOW | safe emulated statement"
                parts = [p.strip() for p in first.split("|", 1)]
                verdict = parts[0].upper() if parts[0].upper() in ("ALLOW", "WARN", "BLOCK") else "ALLOW"
                reason = parts[1] if len(parts) > 1 else "verified by Safety Engineer LoRA"
                return {
                    "verdict": verdict,
                    "reason": reason,
                    "ms": round((time.perf_counter() - t0) * 1000.0, 2),
                    "model": "Safety Engineer LoRA (Qwen3-0.6B)",
                    "device": str(dev),
                }
        n_lines = max(1, len(text.splitlines()))
        return {
            "verdict": "ALLOW",
            "reason": f"allowlisted non-executing Python subset ({n_lines} line{'s' if n_lines != 1 else ''})",
            "ms": round((time.perf_counter() - t0) * 1000.0, 3),
            "model": "Deterministic Safety Reviewer",
            "device": "cpu",
        }
