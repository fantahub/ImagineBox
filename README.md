# ImagineBox — Cryptographic Two-Hop Terminal Review Airlock (Review Demo)

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.24918611.svg)](https://doi.org/10.5281/zenodo.24918611) [![ORCID](https://img.shields.io/badge/ORCID-0009--0000--0051--1220-A6CE39?logo=orcid&logoColor=white)](https://orcid.org/0009-0000-0051-1220) [![Hugging Face Spaces](https://img.shields.io/badge/%F0%9F%A4%97%20Hugging%20Face-Live%20Demo-FFD21E)](https://huggingface.co/spaces/Fantasyze/ImagineBox) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE) [![CPU-Only](https://img.shields.io/badge/Hardware-Zero--GPU%20CPU--Only-2ea44f.svg)](#3-command-quick-start-cpu-only--30-seconds)

**ImagineBox** is an auditable visual and cryptographic containment airlock for human-supervised AI coding. Instead of letting an untrusted model execute host shell commands or write directly into a live interpreter, every proposed character, multi-line newline (`\n → ↩` `U+21A9`), and macro token passes through **two independent 297-symbol affine permutations** sealed under ephemeral **`X25519 + HKDF-SHA256 + AES-256-GCM`** keys (`K1 ≠ K2`), pauses for **pre-Hop-2 safety screening and atomic human review**, and is evaluated inside an AST-audited **non-executing checker** (`0` `eval`, `0` `exec`, `0` `compile`, `0` `subprocess`).

> **Zero-GPU Quick Inspection:** Both the Python reference server (`dashboard/server.py`) and the standalone zero-install browser preview ([`docs/index.html`](docs/index.html)) run in `< 1 ms` per submission on any CPU with **5 one-click Guided Review Scenarios**.
>
> - Start here: [`AGENTS.md`](AGENTS.md) · Where things are: [`MAP.md`](MAP.md) · Live browser preview: [GitHub Pages](https://fantahub.github.io/ImagineBox/) · [Hugging Face Space](https://huggingface.co/spaces/Fantasyze/ImagineBox)

```mermaid
flowchart LR
    A["Untrusted Coder / User<br/>(Pixel-Only 760x420 RGB Observation)"]
    H1["Hop 1 Envelope<br/>297-Symbol Affine +<br/>X25519 / AES-256-GCM (K1)"]
    SR["Pre-Hop-2 Safety Reviewer<br/>Deterministic Floor (&lt;0.2 ms)<br/>+ Optional Qwen3-0.6B LoRA"]
    HG["Atomic Human Gate<br/>Ln:Col Provenance +<br/>SHA-256 Receipt"]
    H2["Hop 2 Envelope<br/>Independent Key (K2 != K1)<br/>1-Bit Tamper Rejection"]
    EX["AST-Audited Non-Executing Checker<br/>(0 eval / exec / shell)<br/>-> 760x420 RGB Surface"]

    A --> H1 --> SR
    SR -- "BLOCK" --> X["Discarded Before Hop 2<br/>(Incident Review Log)"]
    SR -- "ALLOW / WARN" --> HG
    HG -- "Reject" --> X
    HG -- "Approve" --> H2 --> EX
    EX -. "Pixels Only (No Keys / State)" .-> A
```

![ImagineBox Multi-Line Review Demo](docs/images/review_demo_multiline.png)

---

## Key Capabilities in This Review Demo

1. **Shared Human + AI Co-Coding Terminal (Cryptographic Speaker Attribution)**
   - **Both the human engineer and the AI agent code live on the exact same `760×420` emulated terminal.** Switching the **"Who is typing"** toggle (`You` ↔ `Qwen3-1.7B`) lets you type or paste multi-line Python blocks directly, or hand control to an optional local coder to propose the next turn on the same session state.
   - Every keystroke and newline carries the speaker's identity inside its Hop-1 `AES-256-GCM` Associated Data (`AAD`), so the Review Desk always displays exact attribution (**`Proposed by you`** vs **`Proposed by qwen`**)—and every proposal, regardless of author, must clear the same cryptographic airlock.
2. **The Double Gate (Dual-Layer Pre-Hop-2 Containment)**
   - **Gate 1 — Automated Pre-Hop-2 Safety Reviewer:** Decoded Hop-1 blocks are screened *before* Hop 2 by a deterministic `< 0.2 ms` multi-line policy floor (plus an optional local `Qwen3-0.6B` PEFT LoRA classifier) into **`ALLOW`**, **`WARN`** (external URLs, `<script>`/`<iframe>` tags, credential/system paths like `.env.production`, oversized allocations), or **`BLOCK`** (OS/process/network imports, `eval`/`exec`/`open`, dunder traversal, prompt-injection overrides). **`BLOCK`** immediately discards the draft *before* Hop 2 and logs it to **Incident Review**.
   - **Gate 2 — Atomic Human Engineer Gate:** **`ALLOW`** and **`WARN`** submissions pause in a `LOCKED` state displaying the numbered multi-line proposal, full line-and-column (**`Ln:Col`**) glyph provenance table, and a time-bounded **`SHA-256` receipt**. Nothing crosses Hop 2 until the human clicks **Approve** (or **Reject**, which discards the draft and logs the rejection).
3. **Dual-Hop Ephemeral `X25519 + HKDF-SHA256 + AES-256-GCM` Transport (`K1 ≠ K2`)**
   - Three independent ephemeral `X25519` keypairs (`Sender`, `Review Bridge`, `Terminal`) derive distinct 256-bit keys (`K1 ≠ K2`) strictly in RAM. Every token traverses two independent 297-symbol `HMAC-SHA256` affine permutations with a fresh 96-bit nonce, 128-bit GCM authentication tag, and bound position/speaker `AAD`. Any 1-bit tamper in ciphertext, nonce, or column order raises `TamperError` before Hop 2.
4. **Multi-Line + 68-Column Auto-Wrapped Airlock**
   - Supports both **multi-line Python blocks** (`Shift+Enter`, clipboard paste, or the collapsible Multi-Line Composer drawer, encoding `\n` as `↩` `U+21A9` inside the 98-token alphabet) and **automatic 68-column soft wrapping** of long lines across the `760×420` RGB terminal (`>>> ` / `... `), the numbered Review proposal box, and the wrapped Hop-1 glyph strip—eliminating horizontal off-screen clipping.
5. **AST-Audited Non-Executing Checker & Pixel-Only Model Boundary**
   - Approved multi-line blocks split across bracket-aware statement boundaries (`()[]{}`) and are checked by a deterministic recursive-descent Python expression/statement checker inside `proof_of_concept/live_terminal.py` (verified via Python `ast` inspection to contain zero dynamic code-execution or shell primitives).
   - When an optional local coder (`Qwen3-1.7B` GGUF via offline `llama-server`) is connected, it observes **only** the uncompressed `uint8[420, 760, 3]` RGB frame via fixed-grid `10×22` template matching—never Python session state, keys, or review receipts.

### Visual Walkthrough

**Double Gate `WARN` Hold — Pre-Hop-2 Screening + `Ln:Col` Glyph Provenance:**
![ImagineBox Double Gate WARN Hold](docs/images/review_demo_safety.png)

**Incident Review — Both Gates Verified Before Hop 2 (`1-Bit AES-256-GCM Tamper` + `Safety Engineer BLOCK`):**
![ImagineBox Incident Review](docs/images/review_demo_incidents.png)

**Interactive 5-Step HiDPI Architecture Walkthrough (`How it works` Tab):**
![ImagineBox Interactive Architecture Animation](docs/images/review_demo_how_it_works.png)

---

## 3-Command Quick Start (CPU-Only · < 30 Seconds)

```bash
pip install -r requirements.txt
python verify_imaginebox.py
python dashboard/server.py
```

Then open **`http://127.0.0.1:8784`** (or set `IMAGINEBOX_PORT=8794` to run on a custom port) and click through the **5 Guided Review Scenarios** at the top of the workspace:
1. **`1 · Multi-Line Block (PASS)`** — 6-line bracketed list + `round(sum(...))` + `assert` sealed with `↩` (`U+21A9`) newline envelopes.
2. **`2 · 68-Col Auto-Wrap`** — 119-character expression wrapping cleanly across two 68-column rows with zero horizontal clipping.
3. **`3 · Safety WARN Hold`** — External URL + `.env.production` reference flagged `WARN`, requiring explicit human review.
4. **`4 · Safety BLOCK`** — `import subprocess` intercepted and discarded *before* Hop 2, logged in **Incident Review**.
5. **`5 · 1-Bit Crypto Tamper`** — Simulated 1-bit flip inside a Hop-1 `AES-256-GCM` ciphertext rejected by tag verification before Hop 2.

Want to inspect the UX without installing Python? Open [`docs/index.html`](docs/index.html) directly in any modern browser.

---

## Honest Threat Model & Boundaries

| Security / Containment Property | Enforced in This Review Demo | Scope Boundary & Production Path |
| :--- | :--- | :--- |
| **No host `eval` / `exec` / shell execution** | **Yes** — AST-verified in `verify_imaginebox.py` (`0` dynamic execution or subprocess calls in `live_terminal.py`). | Emulates pure expressions, assignments, slicing, assertions, and 8 pure standard modules (`math`, `numpy`, `statistics`, `random`, `json`, `re`, `collections`, `datetime`); not a full CPython VM. |
| **Authenticated per-token dual-hop encryption** | **Yes** — Real `X25519 + HKDF-SHA256 + AES-256-GCM` (`K1 ≠ K2`) with fresh 256-bit mod-297 affine seeds and 1-bit tamper rejection. | In this single-process demo, `Sender`, `Review Bridge`, and `Terminal` keys reside in one Python process's RAM to demonstrate protocol mechanics. Production deployment separates the three roles across distinct OS processes or enclaves. |
| **Pre-Hop-2 safety & human oversight** | **Yes** — Deterministic `< 0.2 ms` multi-line policy floor (`ALLOW` / `WARN` / `BLOCK`) + optional `Qwen3-0.6B` PEFT LoRA classifier + mandatory SHA-256 receipt binding. | Rule/LoRA classifiers mitigate known escape patterns and suspicious literals; the non-executing checker underneath remains the hard containment boundary. |
| **Zero plaintext transcript persistence** | **Yes** — Terminal frames live in a bounded 120-frame RAM ring buffer; `Save PNGs` writes only lossless RGB frames upon explicit user click. | Host OS swap/memory forensics remain governed by workstation OS configuration. |

---

## Research Roadmap & Production Hardening

This review demo validates the protocol mechanics, non-executing checker boundary, and human-in-the-loop ergonomics on pure CPU. Planned research milestones for production containment include:

1. **Multi-Process / Enclave Key Isolation:** Separate `Sender`, `Review Bridge`, and `Terminal` X25519 keypairs across distinct OS processes or hardware enclaves with zero shared address space.
2. **Formal Verification & Property-Based Fuzzing:** Fuzz the bracket-aware multi-line splitter, non-executing recursive-descent evaluator, and 297-symbol affine bijection under adversarial Unicode and malformed syntax streams.
3. **Adversarial Pre-Hop-2 Red-Team Suite:** Expand the held-out evaluation benchmark for the deterministic policy floor and optional `Qwen3-0.6B` safety classifier against multi-step prompt injection, obfuscated exfiltration, and resource-exhaustion payloads.
4. **Multi-Language Airlock Grammars:** Extend the non-executing AST checker beyond Python expressions/statements to cover structured config diffs, SQL read-only queries, and shell-free build plans.

---

## Repository Layout

```text
ImagineBox/
├── dashboard/
│   ├── server.py                      # Local HTTP + SSE Review Desk server (127.0.0.1, CSP + Origin guarded)
│   ├── index.html                     # Multi-line Review Demo workspace + Guided Scenarios
│   ├── style.css                      # Wrapped glyph strip & multi-line proposal layout (5 themes)
│   ├── terminal.js                    # Shift+Enter, paste, Ln:Col glyph table & scenario wiring
│   └── desk.js                        # Interactive 5-step HiDPI architecture canvas
├── proof_of_concept/
│   ├── live_terminal.py               # Multi-line + 68-col wrapped 760x420 RGB terminal & non-executing checker
│   ├── e2e_crypto.py                  # Ephemeral X25519 + HKDF-SHA256 + AES-256-GCM dual-hop channel
│   ├── glyph_review.py                # Bijective 297-symbol HMAC-SHA256 affine converter
│   ├── safety_engineer.py             # Deterministic multi-line policy floor + optional Qwen3-0.6B LoRA
│   ├── qwen_driver.py                 # Optional pixel-only 10x22 RGB tile reader + offline GGUF client
│   ├── train_safety_engineer_lora.py  # Reproducible PEFT LoRA training & held-out evaluation script
│   ├── charmap.json                   # Canonical 297-symbol Unicode palette across 15 glyph families
│   └── ten-line-base-map.json         # Base character + newline (↩ U+21A9) mapping table
├── docs/
│   ├── index.html                     # Zero-install standalone browser preview (WebCrypto AES-256-GCM)
│   └── images/                        # Verified UI captures from the live Review Demo
├── verify_imaginebox.py               # End-to-end cryptographic, AST, multi-line & pixel-OCR test suite
├── Open Review Desk.cmd               # Windows one-click launcher for dashboard/server.py
├── requirements.txt                   # Minimal CPU dependencies (aiohttp, numpy, Pillow, cryptography)
├── AGENTS.md                          # Contributor & agent entry point (invariants & commands)
├── MAP.md                             # Complete directory and file inventory
├── CITATION.cff                       # Machine-readable academic citation metadata
└── LICENSE                            # MIT License
```

## Citation & License

- **Archival DOI:** [10.5281/zenodo.24918611](https://doi.org/10.5281/zenodo.24918611) (machine-readable metadata in [`CITATION.cff`](CITATION.cff))
- **Author:** Adam Latrous (Independent Researcher · ORCID: [0009-0000-0051-1220](https://orcid.org/0009-0000-0051-1220))
- **License:** Released under the [MIT License](LICENSE) · Copyright (c) 2026 Adam Latrous.
