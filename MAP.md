# MAP.md: where everything is

Every directory and file in this repository has one line here. Keep this file in sync with the tree.
Not listed: `.git/` and `__pycache__/`.

## Root
- `AGENTS.md`: contributor and agent entry point (read order, hard invariants, verification commands)
- `MAP.md`: this file
- `README.md`: project overview, trust-boundary diagram, threat model, quick start, and roadmap
- `CITATION.cff`: machine-readable academic citation metadata
- `LICENSE`: MIT License
- `Open Review Desk.cmd`: Windows convenience launcher for `dashboard/server.py --open`
- `requirements.txt`: minimal CPU-only Python dependencies (`aiohttp`, `numpy`, `Pillow`, `cryptography`)
- `verify_imaginebox.py`: 5-part automated AST, cryptographic, multi-line, pixel-OCR, and scenario test suite
- `.gitignore`: ignores model weights, bytecode, `.env`, and `outputs/`

## dashboard/: local Review Desk web UI & server
- `dashboard/`: localhost HTTP + SSE Review Desk
- `dashboard/server.py`: `127.0.0.1` HTTP + SSE server with CSP and Origin guards
- `dashboard/index.html`: multi-line Review Demo workspace and 5 Guided Review Scenarios
- `dashboard/style.css`: wrapped glyph strip, multi-line proposal layout, and 5 visual themes
- `dashboard/terminal.js`: `Shift+Enter`, clipboard paste, `Ln:Col` glyph provenance table, and scenario wiring
- `dashboard/desk.js`: interactive 5-step HiDPI architecture canvas

## proof_of_concept/: cryptographic airlock, terminal renderer & optional adapters
- `proof_of_concept/`: core Python package
- `proof_of_concept/__init__.py`: package marker
- `proof_of_concept/live_terminal.py`: multi-line + 68-column wrapped `760x420` RGB terminal and AST-audited non-executing checker
- `proof_of_concept/e2e_crypto.py`: ephemeral `X25519 + HKDF-SHA256 + AES-256-GCM` dual-hop channel (`K1 != K2`)
- `proof_of_concept/glyph_review.py`: bijective 297-symbol `HMAC-SHA256` affine permutation converter
- `proof_of_concept/safety_engineer.py`: deterministic `< 0.2 ms` multi-line policy floor (`ALLOW`/`WARN`/`BLOCK`) + optional `Qwen3-0.6B` LoRA hook
- `proof_of_concept/qwen_driver.py`: optional pixel-only `10x22` RGB tile reader and offline GGUF client
- `proof_of_concept/train_safety_engineer_lora.py`: reproducible PEFT LoRA training and held-out evaluation script
- `proof_of_concept/charmap.json`: canonical 297-symbol Unicode palette across 15 glyph families
- `proof_of_concept/ten-line-base-map.json`: 98-token base mapping table including `\n -> ↩` (`U+21A9`)

## docs/: standalone browser preview & screenshots
- `docs/`: GitHub Pages / zero-install documentation assets
- `docs/index.html`: zero-install standalone browser preview (WebCrypto `AES-256-GCM` + `HMAC-SHA256`)
- `docs/images/`: verified UI captures from the live Review Demo
- `docs/images/review_demo_multiline.png`: multi-line co-coding Review Demo screenshot (`ALLOW` + 68-col wrap)
- `docs/images/review_demo_safety.png`: Double Gate `WARN` hold and `Ln:Col` provenance screenshot
- `docs/images/review_demo_incidents.png`: Incident Review log (`E2E Tamper Hop 1` + `Safety Engineer BLOCK`)
- `docs/images/review_demo_how_it_works.png`: interactive 5-step HiDPI architecture canvas screenshot
