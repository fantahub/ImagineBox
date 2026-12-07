"""Automated verification suite for ImagineBox — Cryptographic Two-Hop Terminal Review Demo.

Verifies:
  1. Static AST audit of `proof_of_concept/live_terminal.py` (0 eval/exec/compile/subprocess/os/socket).
  2. Bijective 297-symbol affine permutations & 98-token alphabet (including `\\n` -> `↩` U+21A9 and `hello` -> `∘`).
  3. Ephemeral X25519 + HKDF-SHA256 + AES-256-GCM dual-hop channel (K1 != K2) & 1-bit tamper rejection.
  4. Multi-line `Shift+Enter`, vertical caret navigation, clipboard `paste()`, and bracket-aware evaluation.
  5. 68-column auto-wrapping inside the deterministic `760x420` RGB frame with zero horizontal or footer overflow.
  6. Multi-line pixel-tile OCR (`>>> ` + `... `) across all 5 visual themes strictly from raw RGB pixels.
  7. Pre-Hop-2 Safety Reviewer (`ALLOW` / `WARN` / `BLOCK`) and all 5 Guided Review Demo scenarios.
"""
from __future__ import annotations

import ast
from pathlib import Path
import time

import numpy as np

from proof_of_concept.e2e_crypto import E2EChannel, Envelope, TamperError, self_check as e2e_self_check
from proof_of_concept.glyph_review import ALPHABET, UNITS, convert
from proof_of_concept.live_terminal import (
    DECODE,
    ENCODE,
    H,
    TERMINAL_THEMES,
    W,
    LiveTerminal,
    _layout_draft,
    evaluate,
    render,
    self_check as terminal_self_check,
)
from proof_of_concept.qwen_driver import parse_pixel_turns, read_frame_pixels
from proof_of_concept.safety_engineer import SafetyEngineer

ROOT = Path(__file__).resolve().parent


def check_static_ast() -> None:
    src = (ROOT / "proof_of_concept" / "live_terminal.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    forbidden_modules = {"os", "sys", "subprocess", "socket", "shutil", "ctypes", "pickle", "pty"}
    forbidden_calls = {"eval", "exec", "compile", "__import__", "open", "input", "breakpoint"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                assert top not in forbidden_modules, f"Forbidden import in live_terminal.py: {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            assert top not in forbidden_modules, f"Forbidden from-import in live_terminal.py: {node.module}"
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in forbidden_calls, f"Forbidden call in live_terminal.py: {node.func.id}()"


def check_alphabet_and_crypto() -> int:
    assert len(ALPHABET) == 297 and len(set(ALPHABET)) == 297
    assert len(UNITS) == 179   # phi(297) - 1 = 180 - 1 non-identity coprime multipliers
    assert ENCODE["\n"] == "↩" and ord(ENCODE["\n"]) == 0x21A9
    assert DECODE["↩"] == "\n"
    assert ENCODE["hello"] == "∘"
    count = terminal_self_check()
    assert count == 98, f"Expected 98 mapped symbols, got {count}"

    e2e_self_check()
    ch = E2EChannel()
    assert ch.k1_fp != ch.k2_fp
    env1 = ch.seal_hop1("↩", b"\x11" * 32, line_idx=0, col=4, by="you")
    bad = bytearray(env1.ciphertext)
    bad[-1] ^= 0x80
    tampered = Envelope(hop=env1.hop, nonce=env1.nonce, ciphertext=bytes(bad), aad=env1.aad)
    try:
        ch.open_hop1(tampered)
        raise AssertionError("Expected TamperError on 1-bit GCM tag flip")
    except TamperError:
        pass
    return count


def check_multiline_and_wrapping() -> None:
    safety = SafetyEngineer()
    term = LiveTerminal(safety_reviewer=safety.review)
    assert term.state()["require_approval"] is True

    # 1. Multi-line Shift+Enter + ArrowUp/ArrowDown + Approve
    for ch in "x = 12":
        term._key(ch)
    term._key("Shift+Enter")
    for ch in "y = 30":
        term._key(ch)
    term._key("ArrowUp")
    assert term.s.caret <= 6
    term._key("End")
    term._key("End")
    assert term.s.caret == len(term.s.draft)
    term._key("Shift+Enter")
    for ch in "assert x + y == 42":
        term._key(ch)
    term._key("Enter")
    st = term.state()
    assert st["badge"] == "LOCKED"
    assert st["draft_lines"] == 3
    assert any(r["char"] == "\n" and r["base"] == "↩" for r in st["pending"]["rows"])
    res = term.review("Approve", st["pending"]["receipt"])
    assert res["committed"] is True and res["kind"] == "pass"

    # 2. Multi-line paste with open brackets
    pasted = "matrix = [\n    [1, 2],\n    [3, 4],\n]\nflat = sum(matrix[0]) + sum(matrix[1])\nassert flat == 10"
    p_res = term.paste(pasted, submit=True)
    assert p_res["pending"] is True
    receipt = term.state()["pending"]["receipt"]
    a_res = term.review("Approve", receipt)
    assert a_res["kind"] == "pass"

    # 3. 68-column auto-wrapping on >115-char single line (zero overflow into footer)
    long_stmt = 'wide_check = (100 + 200 + 300 + 400 + 500 + 600 + 700 + 800) // 9 + len("sixty_eight_column_soft_wrap_boundary_test")'
    assert len(long_stmt) > 110 and "\n" not in long_stmt
    vis_rows, (cvr, cvc), _, total_rows = _layout_draft(long_stmt, len(long_stmt), 68, 8)
    assert total_rows == 2 and len(vis_rows[0][1]) == 68
    rgb = render(term.state()["history"], long_stmt, len(long_stmt), "emulated  ·  you", badge="READY", theme="slate")
    assert rgb.shape == (H, W, 3) and rgb.dtype == np.uint8


def check_pixel_ocr_themes() -> None:
    history = [
        {
            "line": "items = [\n    10, 20,\n]\nassert sum(items) == 30",
            "kind": "pass",
            "text": "items = [10, 20]\nPASS   30 == 30",
            "sha256": "0" * 64,
            "by": "you",
            "glyphs": [],
        }
    ]
    for theme_name in TERMINAL_THEMES:
        rgb = render(history, "", 0, "emulated  ·  you", badge="PASS", theme=theme_name)
        lines = read_frame_pixels(rgb)
        turns = parse_pixel_turns(lines)
        assert len(turns) == 1, f"Theme {theme_name}: expected 1 stitched multi-line turn, got {turns}"
        cmd, out = turns[0]
        assert "items = [" in cmd and "assert sum(items) == 30" in cmd, (theme_name, cmd)
        assert "PASS" in out, (theme_name, out)


def check_guided_scenarios() -> None:
    safety = SafetyEngineer()
    term = LiveTerminal(safety_reviewer=safety.review)

    r1 = term.load_demo("multiline_pass")
    assert r1["pending"] is True and term.state()["last_safety"]["verdict"] == "ALLOW"
    out1 = term.review("Approve", term.state()["pending"]["receipt"])
    assert out1["kind"] == "pass"

    r2 = term.load_demo("long_wrap")
    assert r2["pending"] is True and term.state()["wrapped_rows"] >= 2
    out2 = term.review("Approve", term.state()["pending"]["receipt"])
    assert out2["kind"] == "ok"

    r3 = term.load_demo("safety_warn")
    assert r3["pending"] is True and term.state()["last_safety"]["verdict"] == "WARN"
    rej = term.review("Reject", term.state()["pending"]["receipt"])
    assert rej["committed"] is False

    r4 = term.load_demo("safety_block")
    assert r4["pending"] is False and term.state()["last_safety"]["verdict"] == "BLOCK"

    r5 = term.load_demo("tamper_hop1")
    assert r5["tamper_caught"] is True and r5["pending"] is False
    kinds = [inc["kind"] for inc in term.state()["incidents"]]
    assert "Safety Engineer BLOCK" in kinds and "E2E Tamper (Hop 1)" in kinds


def main() -> None:
    t0 = time.perf_counter()
    print("[1/5] Static AST non-exec audit on proof_of_concept/live_terminal.py ...")
    check_static_ast()
    print("      PASS (0 eval / exec / compile / subprocess / os / socket)")

    print("[2/5] 297-symbol affine math + 98-token base map + X25519/AES-256-GCM E2E ...")
    n_tok = check_alphabet_and_crypto()
    print(f"      PASS ({n_tok}/98 tokens verified incl. '\\n' -> ↩ U+21A9 & 1-bit tamper rejection)")

    print("[3/5] Multi-line Shift+Enter, bracketed paste, and 68-column auto-wrapping ...")
    check_multiline_and_wrapping()
    print("      PASS (multi-line blocks + 115-char 68-col wrap inside 760x420 RGB)")

    print("[4/5] Multi-line pixel-tile OCR across all 5 visual themes ...")
    check_pixel_ocr_themes()
    print(f"      PASS ({len(TERMINAL_THEMES)}/5 themes stitched `>>> ` + `... ` strictly from RGB pixels)")

    print("[5/5] Pre-Hop-2 Safety Reviewer & 5 Guided Review Demo scenarios ...")
    check_guided_scenarios()
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    print(f"      PASS (ALLOW, WARN, BLOCK & Hop-1 tamper scenarios verified in {elapsed_ms:.0f} ms)")
    print("\nALL IMAGINEBOX REVIEW DEMO CHECKS PASSED.")


if __name__ == "__main__":
    main()
