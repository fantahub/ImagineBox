# AGENTS.md: start here

ImagineBox is an auditable visual and cryptographic two-hop terminal review airlock for human-supervised AI coding.

## Read order
1. `AGENTS.md`: this file (invariants and workflow)
2. `MAP.md`: exact directory and file inventory
3. `README.md`: architecture, threat model, and 3-command quick start

## Hard invariants
- **Non-executing checker boundary:** `proof_of_concept/live_terminal.py` must contain zero `eval`, `exec`, `compile`, `__import__`, `open`, `input`, `breakpoint`, or `os`/`sys`/`subprocess`/`socket`/`shutil`/`ctypes`/`pickle`/`pty` imports (AST-enforced by `verify_imaginebox.py`).
- **Dual-hop ephemeral cryptography:** Every token (including `\n -> ↩` `U+21A9`) traverses two independent 297-symbol affine permutations sealed under distinct ephemeral `X25519 + HKDF-SHA256 + AES-256-GCM` keys (`K1 != K2`) with 1-bit tamper rejection before Hop 2.
- **Zero-GPU, cross-platform CPU-first:** Everything in this repository must run on CPU/RAM in `< 1s` on macOS, Linux, and Windows using only `requirements.txt` (`aiohttp`, `numpy`, `Pillow`, `cryptography`). Optional local models (`Qwen3-1.7B` GGUF, `Qwen3-0.6B` Safety Engineer LoRA) remain strictly opt-in.
- **No hardcoded local paths or stray artifacts:** Keep the layout closed; update `MAP.md` whenever adding, renaming, or removing a file.
- **Isolated local testing:** When smoke-testing `dashboard/server.py`, bind an isolated port (e.g., `IMAGINEBOX_PORT=8794`) on `127.0.0.1`.

## Commands
```bash
pip install -r requirements.txt
python verify_imaginebox.py
IMAGINEBOX_PORT=8794 python dashboard/server.py
```

A change is done only when `verify_imaginebox.py` passes `5/5` checks and `MAP.md` matches the repository tree.
