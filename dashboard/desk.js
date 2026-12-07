"use strict";
// Workspace navigation, Model Stack helpers, and HiDPI interactive "How it works" canvas animation.
(() => {
    const el = id => document.getElementById(id);

    // ---- Theme selector (persisted in localStorage + synced to 760x420 RGB terminal)
    const themeSelect = el("themeSelect");
    const syncTerminalTheme = t => {
        fetch("/api/terminal/control", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({action: "theme", value: t}),
        }).catch(() => {});
    };
    const applyTheme = name => {
        const t = name || "slate";
        if (t === "slate") delete document.documentElement.dataset.theme;
        else document.documentElement.dataset.theme = t;
        if (themeSelect && themeSelect.value !== t) themeSelect.value = t;
        try { localStorage.setItem("imaginebox_theme", t); } catch {}
        syncTerminalTheme(t);
    };
    try { applyTheme(localStorage.getItem("imaginebox_theme") || "slate"); } catch { applyTheme("slate"); }
    if (themeSelect) themeSelect.onchange = () => applyTheme(themeSelect.value);

    function tab(name) {
        for (const item of document.querySelectorAll("[data-tab]")) {
            const selected = item.dataset.tab === name;
            item.classList.toggle("active", selected);
            if (selected) item.setAttribute("aria-current", "page"); else item.removeAttribute("aria-current");
            el(item.dataset.tab).hidden = !selected;
        }
        if (name === "terminal") el("console")?.focus({preventScroll: true});
    }
    window.imagineboxTab = tab;
    document.querySelectorAll("[data-tab]").forEach(button => button.onclick = () => tab(button.dataset.tab));
    const initialTab = location.hash.slice(1);
    if (initialTab && document.querySelector(`[data-tab="${CSS.escape(initialTab)}"]`)) tab(initialTab);
    else el("console")?.focus({preventScroll: true});

    const scoreSet = el("scoreSet");
    if (scoreSet) {
        scoreSet.onchange = event => {
            for (const chart of document.querySelectorAll(".score-chart [data-set]")) {
                chart.toggleAttribute("hidden", chart.dataset.set !== event.target.value);
            }
        };
    }
    document.querySelectorAll("[data-copy-url]").forEach(button => {
        button.onclick = async () => {
            const field = el("manualUrl");
            field.hidden = true;
            try {
                await navigator.clipboard.writeText(button.dataset.copyUrl);
                el("copyStatus").textContent = button.closest("li").querySelector("strong").textContent + " link copied.";
            } catch {
                field.value = button.dataset.copyUrl;
                field.hidden = false;
                field.focus(); field.select();
                el("copyStatus").textContent = "Press Ctrl+C to copy the selected URL.";
            }
        };
    });

    // ---- HiDPI Interactive "How it works" 5-step canvas animation
    const canvas = el("guideCanvas");
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    const W = 600, H = 460;
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    canvas.width = W * dpr;
    canvas.height = H * dpr;

    const STEP_TITLES = [
        "Step 1 / 5 · Lossless 760×420 RGB Surface",
        "Step 2 / 5 · Pixel-Only Qwen3-1.7B (CPU/RAM)",
        "Step 3 / 5 · 10 Hz Keystrokes & Hop 1",
        "Step 4 / 5 · Safety Engineer Reviewer & Hop 2",
        "Step 5 / 5 · Telemetry & Lossless PNG Replay",
    ];
    let step = 0, playing = false, finished = false, stepStart = performance.now();
    const STEP_MS = 5800;
    const playBtn = el("guidePlay");

    function syncPlayBtn() {
        playBtn.textContent = playing ? "Pause" : (finished ? "Replay" : "Play");
    }

    function setStep(idx, autoPlay = false) {
        step = ((idx % 5) + 5) % 5;
        finished = false;
        stepStart = performance.now();
        if (autoPlay) playing = true;
        syncPlayBtn();
        el("guideStageLabel").textContent = STEP_TITLES[step];
        for (const li of document.querySelectorAll("#guideSteps li")) {
            li.classList.toggle("active", Number(li.dataset.step) === step);
        }
        for (const b of document.querySelectorAll("#guideDots button")) {
            b.setAttribute("aria-pressed", String(Number(b.dataset.step) === step));
        }
    }
    for (const li of document.querySelectorAll("#guideSteps li")) li.onclick = () => setStep(Number(li.dataset.step), true);
    for (const b of document.querySelectorAll("#guideDots button")) b.onclick = () => setStep(Number(b.dataset.step), true);
    playBtn.onclick = () => {
        if (playing) {
            playing = false;
        } else {
            if (finished) setStep(0, true);
            else { playing = true; stepStart = performance.now(); }
        }
        syncPlayBtn();
    };

    const clamp01 = v => Math.max(0, Math.min(1, v));
    const ease = t => 1 - Math.pow(1 - clamp01(t), 3);

    function rrect(x, y, w, h, r, fill, stroke, lw = 1.4) {
        ctx.beginPath();
        ctx.roundRect(x, y, w, h, r);
        if (fill) { ctx.fillStyle = fill; ctx.fill(); }
        if (stroke) { ctx.strokeStyle = stroke; ctx.lineWidth = lw; ctx.stroke(); }
    }
    function glowRect(x, y, w, h, r, fill, stroke, glowCol, blur = 14) {
        ctx.save();
        ctx.shadowColor = glowCol;
        ctx.shadowBlur = blur;
        rrect(x, y, w, h, r, fill, stroke, 1.6);
        ctx.restore();
    }
    function arrow(x1, y1, x2, y2, col, prog = 1) {
        const ex = x1 + (x2 - x1) * clamp01(prog), ey = y1 + (y2 - y1) * clamp01(prog);
        ctx.strokeStyle = col; ctx.lineWidth = 2;
        ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(ex, ey); ctx.stroke();
        if (prog > 0.88) {
            const ang = Math.atan2(y2 - y1, x2 - x1);
            ctx.fillStyle = col;
            ctx.beginPath();
            ctx.moveTo(ex, ey);
            ctx.lineTo(ex - 8.5 * Math.cos(ang - 0.42), ey - 8.5 * Math.sin(ang - 0.42));
            ctx.lineTo(ex - 8.5 * Math.cos(ang + 0.42), ey - 8.5 * Math.sin(ang + 0.42));
            ctx.closePath(); ctx.fill();
        }
    }
    function drawMiniTerminal(x, y, w, h, lines, badge, badgeCol, caretOn = false) {
        rrect(x, y, w, h, 8, "#111921", "#2b3f52");
        rrect(x, y, w, 24, [8, 8, 0, 0], "#182430", null);
        ["#3b5266", "#4b6b82", "#5ce0a8"].forEach((c, i) => {
            ctx.fillStyle = c; ctx.beginPath(); ctx.arc(x + 14 + i * 11, y + 12, 3, 0, Math.PI * 2); ctx.fill();
        });
        ctx.fillStyle = "#9fb8ca"; ctx.font = "11px Consolas, monospace";
        const titleTxt = w < 280 ? "ImagineBox · 760×420" : "ImagineBox · 760×420 RGB";
        ctx.fillText(titleTxt, x + 50, y + 16);
        lines.forEach(([txt, col], i) => {
            ctx.fillStyle = col; ctx.font = "12.5px Consolas, monospace";
            ctx.fillText(txt, x + 14, y + 48 + i * 22);
        });
        if (caretOn && lines.length) {
            const last = lines[lines.length - 1][0];
            ctx.font = "12.5px Consolas, monospace";
            const tw = ctx.measureText(last).width;
            ctx.fillStyle = "#64ffcf";
            ctx.fillRect(x + 15 + tw, y + 36 + (lines.length - 1) * 22, 2, 13);
        }
        rrect(x, y + h - 22, w, 22, [0, 0, 8, 8], "#16212c", null);
        ctx.fillStyle = badgeCol; ctx.font = "bold 11px Consolas, monospace";
        ctx.fillText(badge, x + 12, y + h - 7);
    }

    // ---- Step 1: Lossless 760x420 RGB Surface + 3 fixed bands + 120-frame RAM ring
    function drawStep0(p, now) {
        const blink = Math.floor(now / 500) % 2 === 0;
        drawMiniTerminal(34, 34, 388, 250, [
            [">>> nums = [10, 20, 30]", "#eef2f6"],
            ["    nums = [10, 20, 30]", "#9ec1d4"],
            [">>> total = sum(nums)", "#eef2f6"],
            ["    total = 60", "#9ec1d4"],
            [">>> assert total == 60", "#f2d078"],
        ], "READY · emulated · 0 disk writes", "#5ce0a8", blink);

        // Glowing scanline inside Band 2
        const scanY = 60 + ((p * 1.4) % 1) * 196;
        const grad = ctx.createLinearGradient(0, scanY - 12, 0, scanY + 2);
        grad.addColorStop(0, "rgba(78,207,176,0)");
        grad.addColorStop(1, "rgba(78,207,176,.22)");
        ctx.fillStyle = grad; ctx.fillRect(36, scanY - 12, 384, 14);
        ctx.strokeStyle = "rgba(92,224,168,.8)"; ctx.lineWidth = 1.4;
        ctx.beginPath(); ctx.moveTo(36, scanY); ctx.lineTo(420, scanY); ctx.stroke();

        // 3 fixed band callouts on right
        const bands = [
            {y: 34, h: 24, label: "Band 1 · Header", sub: "y = 0..32", active: p < 0.28},
            {y: 62, h: 196, label: "Band 2 · 14×72 Grid", sub: "y = 44..376", active: p >= 0.28 && p < 0.72},
            {y: 262, h: 22, label: "Band 3 · Status", sub: "y = 388..419", active: p >= 0.72},
        ];
        bands.forEach(b => {
            const col = b.active ? "#4ecfb0" : "#3a5064";
            ctx.strokeStyle = col; ctx.lineWidth = 1.3;
            ctx.beginPath();
            ctx.moveTo(428, b.y + 2); ctx.lineTo(436, b.y + 2);
            ctx.lineTo(436, b.y + b.h - 2); ctx.lineTo(428, b.y + b.h - 2);
            ctx.stroke();
            const mid = b.y + b.h / 2;
            ctx.fillStyle = b.active ? "#eef6fc" : "#8fa6bb";
            ctx.font = "600 11.5px Consolas, monospace";
            ctx.fillText(b.label, 444, mid - 2);
            ctx.fillStyle = b.active ? "#5ce0a8" : "#667f95";
            ctx.font = "11px Consolas, monospace";
            ctx.fillText(b.sub, 444, mid + 13);
        });

        // Packet dropping from terminal to RAM buffer
        arrow(228, 286, 228, 324, "#4ecfb0", 1, (p * 3) % 1);

        // 120-frame RAM buffer bar
        rrect(34, 328, 532, 102, 9, "#121d28", "#26394b");
        ctx.fillStyle = "#e6eef6"; ctx.font = "600 12.5px Inter, Segoe UI, sans-serif";
        ctx.fillText("Bounded 120-Frame RAM Ring Buffer (uncompressed uint8 RGB)", 52, 353);
        rrect(476, 338, 74, 21, 5, "rgba(78,207,176,.12)", "rgba(78,207,176,.4)");
        ctx.fillStyle = "#5ce0a8"; ctx.font = "bold 10.5px Consolas, monospace";
        ctx.fillText("0 DISK I/O", 483, 352);
        const head = Math.floor(p * 34) % 34;
        for (let i = 0; i < 34; i++) {
            const dist = (head - i + 34) % 34;
            const alpha = dist < 10 ? 1 - dist / 10 : 0.14;
            const fill = dist === 0 ? "#64ffcf" : `rgba(78,207,176,${alpha.toFixed(2)})`;
            rrect(52 + i * 14.6, 372, 10.5, 36, 2.5, fill, null);
        }
    }

    // ---- Step 2: Pixel-Only Qwen3-1.7B + Loupe + Air-Gapped Host State
    function drawStep1(p) {
        drawMiniTerminal(30, 34, 248, 178, [
            [">>> x = 6 * 7", "#eef2f6"],
            ["    x = 42", "#9ec1d4"],
            [">>> ", "#f2d078"],
        ], "READY · pixels", "#8eb2c9");

        // Gliding 10x22 pixel-tile scanner locked to characters of ">>> x = 6 * 7"
        ctx.font = "12.5px Consolas, monospace";
        const cw = ctx.measureText("M").width;
        const scanLine = ">>> x = 6 * 7";
        const scanIdx = Math.floor(p * scanLine.length) % scanLine.length;
        const sx = 44 + scanIdx * cw - 1, sy = 69;
        glowRect(sx, sy, cw + 2, 18, 2, "rgba(78,207,176,.22)", "#5ce0a8", "rgba(78,207,176,.65)", 10);

        // Zoomed 5x7 pixel-tile loupe below terminal
        rrect(30, 228, 114, 96, 8, "#0e1720", "#2d4558");
        ctx.fillStyle = "#72bca6"; ctx.font = "10.5px Consolas, monospace";
        ctx.fillText("10×22 tile", 42, 244);
        const glyphBits = [
            "01110", "10001", "00010", "00100", "01000", "10000", "11111"
        ];
        for (let gy = 0; gy < 7; gy++) {
            for (let gx = 0; gx < 5; gx++) {
                const on = glyphBits[gy][gx] === "1";
                ctx.fillStyle = on ? "#5ce0a8" : "#182532";
                ctx.fillRect(52 + gx * 12, 252 + gy * 9, 9, 7);
            }
        }

        // Blocked host memory firewall
        rrect(154, 228, 124, 96, 8, "#1b141a", "#78383d");
        ctx.fillStyle = "#ff7870"; ctx.font = "bold 11.5px Consolas, monospace";
        ctx.fillText("AIR-GAPPED", 174, 252);
        ctx.fillStyle = "#c99498"; ctx.font = "11px Consolas, monospace";
        ctx.fillText("Session.env", 172, 276);
        ctx.fillText("history[]", 178, 294);
        ctx.strokeStyle = "#ff645a"; ctx.lineWidth = 2;
        ctx.beginPath(); ctx.moveTo(166, 306); ctx.lineTo(266, 264); ctx.stroke();

        // Stream from pixels -> Qwen3-1.7B
        arrow(282, 122, 344, 122, "#4ecfb0", 1, (p * 2.4) % 1);

        // Pulsing Qwen3-1.7B node
        const pulseBlur = 10 + 10 * Math.sin(p * Math.PI * 6);
        glowRect(348, 52, 222, 162, 10, "#12212d", "#4ecfb0", "rgba(78,207,176,.45)", pulseBlur);
        ctx.fillStyle = "#5ce0a8"; ctx.font = "bold 14.5px Consolas, monospace";
        ctx.fillText("Qwen3-1.7B · Q4_0", 368, 84);
        ctx.fillStyle = "#9ab4ca"; ctx.font = "11.5px Inter, sans-serif";
        ctx.fillText("Offline CPU / RAM · 1.05 GB", 368, 106);
        ctx.fillText("Auto-shuts off after 1m idle", 368, 124);
        // Live typed proposal preview
        const fullOut = "assert x == 42";
        const typed = fullOut.slice(0, Math.max(1, Math.floor(ease(p * 1.15) * fullOut.length)));
        rrect(368, 146, 182, 36, 6, "#0b1219", "#2b4255");
        ctx.fillStyle = "#f2d078"; ctx.font = "13px Consolas, monospace";
        ctx.fillText(typed, 380, 169);

        // Summary bar
        rrect(30, 346, 540, 82, 9, "#121d28", "#26394b");
        ctx.fillStyle = "#e6eef6"; ctx.font = "600 12.5px Inter, sans-serif";
        ctx.fillText("Strict Pixel-Only Boundary", 48, 374);
        ctx.fillStyle = "#8fa6bb"; ctx.font = "12px Consolas, monospace";
        ctx.fillText("raw 760×420 RGB  →  10×22 tile matcher  →  ChatML  →  1 statement", 48, 402);
    }

    // ---- Step 3: 10 Hz Clock + Rotating 297-Symbol Permutation Ring
    function drawStep2(p) {
        const chars = ["a", "s", "s", "e", "r", "t", " ", "x"];
        const baseG = ["α", "σ", "σ", "ε", "λ", "τ", "□", "⇒"];
        const hop1G = ["♞", "チ", "⊗", "☄", "✧", "⇕", "♗", "Ф"];
        const active = Math.floor(p * chars.length) % chars.length;
        const beat = (p * chars.length) % 1;

        // 10 Hz Metronome Bar
        rrect(34, 28, 532, 46, 8, "#121d28", "#26394b");
        ctx.strokeStyle = `rgba(92,224,168,${(1 - beat).toFixed(2)})`;
        ctx.lineWidth = 2;
        ctx.beginPath(); ctx.arc(58, 51, 7 + beat * 8, 0, Math.PI * 2); ctx.stroke();
        ctx.fillStyle = "#5ce0a8";
        ctx.beginPath(); ctx.arc(58, 51, 5, 0, Math.PI * 2); ctx.fill();
        ctx.font = "bold 12.5px Consolas, monospace";
        ctx.fillText("10 Hz Fixed Cadence (100 ms / char) · zero timing side-channel", 78, 55);

        // Keystroke strip
        chars.forEach((c, i) => {
            const x = 40 + i * 66;
            const hi = i === active;
            if (hi) glowRect(x, 94, 56, 82, 7, "#16303b", "#4ecfb0", "rgba(78,207,176,.5)", 12);
            else rrect(x, 94, 56, 82, 7, "#101923", "#243546");
            ctx.fillStyle = "#f2d078"; ctx.font = "bold 15px Consolas, monospace";
            ctx.fillText(c === " " ? "␠" : c, x + 22, 118);
            ctx.fillStyle = "#eef2f6"; ctx.font = "17px Segoe UI Symbol, sans-serif";
            ctx.fillText(baseG[i], x + 20, 143);
            ctx.fillStyle = "#66d9b8";
            ctx.fillText(hop1G[i], x + 20, 166);
        });

        // Rotating 297-Symbol Permutation Wheel (left) + Math card (right)
        const cx = 148, cy = 312, rad = 82;
        ctx.strokeStyle = "#24384a"; ctx.lineWidth = 1.5;
        ctx.beginPath(); ctx.arc(cx, cy, rad, 0, Math.PI * 2); ctx.stroke();
        ctx.beginPath(); ctx.arc(cx, cy, rad - 28, 0, Math.PI * 2); ctx.stroke();
        const wheelGlyphs = ["α", "β", "γ", "δ", "⊕", "⊗", "♞", "☄", "✧", "⇕", "♗", "Ф"];
        const rot = p * Math.PI * 2;
        wheelGlyphs.forEach((g, i) => {
            const a = rot + (i / wheelGlyphs.length) * Math.PI * 2;
            const gx = cx + Math.cos(a) * (rad - 14), gy = cy + Math.sin(a) * (rad - 14);
            ctx.fillStyle = i === active % wheelGlyphs.length ? "#64ffcf" : "#6c89a0";
            ctx.font = "14px Segoe UI Symbol, sans-serif";
            ctx.fillText(g, gx - 6, gy + 5);
        });
        ctx.fillStyle = "#5ce0a8"; ctx.font = "bold 13px Consolas, monospace";
        ctx.fillText("mod 297", cx - 26, cy + 5);

        rrect(256, 224, 310, 184, 10, "#121d28", "#2b4255");
        ctx.fillStyle = "#eef5fc"; ctx.font = "bold 14px Consolas, monospace";
        ctx.fillText("Hop 1 · Affine Permutation", 276, 256);
        ctx.fillStyle = "#f2d078"; ctx.font = "13px Consolas, monospace";
        ctx.fillText(`'${chars[active]}'  →  ${baseG[active]}  →  ${hop1G[active]}`, 276, 288);
        const seedHex = ((active + 1) * 0x9e3779b1 >>> 0).toString(16).padStart(8, "0");
        ctx.fillStyle = "#72bca6"; ctx.font = "12px Consolas, monospace";
        ctx.fillText(`seed: ${seedHex}… (fresh 256-bit)`, 276, 318);
        ctx.fillStyle = "#8fa6bb"; ctx.font = "11.5px Consolas, monospace";
        ctx.fillText("idx' = (a · idx + b) mod 297", 276, 348);
        ctx.fillText("95 ASCII + Tab + Newline (↩) mapped", 276, 376);
    }

    // ---- Step 4: Safety Engineer Reviewer + Optional Airlock + Hop 2 + Emulated Parser
    function drawStep3(p) {
        // Left: Safety Engineer Reviewer + Airlock card
        glowRect(34, 34, 244, 174, 10, "#121d28", "#4ecfb0", "rgba(78,207,176,.28)", 12);
        ctx.fillStyle = "#f2d078"; ctx.font = "bold 12.5px Consolas, monospace";
        ctx.fillText("Safety Engineer LoRA", 50, 60);
        rrect(210, 45, 56, 20, 10, "rgba(92,224,168,.16)", "#5ce0a8");
        ctx.fillStyle = "#5ce0a8"; ctx.font = "bold 10px Consolas, monospace";
        ctx.fillText("ALLOW", 220, 58);
        const rows = [["a", "α", "α"], ["s", "σ", "σ"], ["=", "►", "►"], ["4", "⇕", "⇕"]];
        rows.forEach(([ch, b, d], i) => {
            const lit = p * 5 > i + 0.4;
            ctx.fillStyle = lit ? "#eef2f6" : "#5d7488";
            ctx.font = "11.5px Consolas, monospace";
            ctx.fillText(`${ch}   ${b}  =  ${d}`, 52, 88 + i * 20);
            ctx.fillStyle = lit ? "#5ce0a8" : "#3a5064";
            ctx.fillText(lit ? "✓" : "·", 236, 88 + i * 20);
        });
        ctx.fillStyle = "#8fa6bb"; ctx.font = "10.5px Consolas, monospace";
        ctx.fillText("ALLOW → Hop 2 · WARN → Hold", 50, 176);
        ctx.fillStyle = "#72bca6"; ctx.font = "10.5px Consolas, monospace";
        ctx.fillText("BLOCK → Reject before Hop 2", 50, 194);

        arrow(282, 120, 328, 120, "#4ecfb0", 1, (p * 2.2) % 1);

        // Right: Hop 2
        rrect(332, 34, 234, 174, 10, "#121d28", "#2b4255");
        ctx.fillStyle = "#66d9b8"; ctx.font = "bold 13px Consolas, monospace";
        ctx.fillText("Hop 2 · Fresh Partner Seed", 350, 62);
        ctx.fillStyle = "#c7d8e8"; ctx.font = "12px Consolas, monospace";
        ctx.fillText("• New 256-bit partner key", 350, 96);
        ctx.fillText("• Independent mod-297 map", 350, 120);
        ctx.fillText("• Byte-exact SHA-256 match", 350, 144);
        ctx.fillStyle = "#5ce0a8";
        ctx.fillText("• Receipt consumed ✓", 350, 178);

        arrow(448, 212, 448, 248, "#5ce0a8", 1, ((p * 2.2) + 0.5) % 1);

        // Bottom: Emulated Parser
        rrect(34, 252, 532, 174, 10, "#111b24", "#2e485c");
        ctx.fillStyle = "#eef5fc"; ctx.font = "bold 13.5px Consolas, monospace";
        ctx.fillText("Emulated Recursive-Descent Parser (zero eval / exec / shell)", 54, 282);
        rrect(54, 300, 492, 104, 7, "#0b1219", "#243546");
        ctx.fillStyle = "#eef2f6"; ctx.font = "13.5px Consolas, monospace";
        ctx.fillText(">>> assert x == 42", 72, 330);
        if (p > 0.32) {
            ctx.save();
            ctx.shadowColor = "rgba(92,224,168,.55)"; ctx.shadowBlur = 10;
            ctx.fillStyle = "#5ce0a8"; ctx.font = "bold 14px Consolas, monospace";
            ctx.fillText("    PASS   42 == 42", 72, 360);
            ctx.restore();
            ctx.fillStyle = "#8fa6bb"; ctx.font = "11px Consolas, monospace";
            ctx.fillText("slicing, f-strings, +=, safe methods & 8 allowlisted modules", 72, 388);
        }
    }

    // ---- Step 5: Closed-Loop Orbit + Telemetry + Sandbox Export
    function drawStep4(p) {
        // Top left: Workstation Telemetry
        rrect(34, 34, 246, 134, 10, "#121d28", "#4ecfb0");
        ctx.fillStyle = "#5ce0a8"; ctx.font = "bold 13px Consolas, monospace";
        ctx.fillText("Workstation Telemetry", 52, 62);
        ctx.fillStyle = "#c7d8e8"; ctx.font = "12px Consolas, monospace";
        ctx.fillText("Local CPU · Host", 52, 90);
        ctx.fillText("System RAM · 120 RGB frames", 52, 112);
        ctx.fillStyle = "#72bca6";
        ctx.fillText("Live µs / ms per stage", 52, 140);

        // Dashed gold export arrow to Separate Sandbox
        ctx.save();
        ctx.setLineDash([6, 4]);
        arrow(284, 101, 344, 101, "#f2d078", 1, (p * 1.8) % 1);
        ctx.restore();

        rrect(350, 34, 216, 134, 10, "#151f29", "#f2d078");
        ctx.fillStyle = "#f2d078"; ctx.font = "bold 13px Consolas, monospace";
        ctx.fillText("Save Replay (PNG)", 368, 62);
        ctx.fillStyle = "#d9e6f2"; ctx.font = "11.5px Consolas, monospace";
        ctx.fillText("Lossless still frames", 368, 90);
        ctx.fillText("Zero code text exported", 368, 112);
        ctx.fillText("Eyes-only airlock", 368, 136);

        // Bottom: Animated Closed-Loop Orbit
        rrect(34, 196, 532, 232, 10, "#111921", "#2b3f52");
        ctx.fillStyle = "#eef5fc"; ctx.font = "bold 13px Consolas, monospace";
        ctx.fillText("Closed-Loop Visual Containment Cycle", 54, 224);

        const nodes = [
            {x: 112, y: 274, lbl: "RGB Frame", ms: "1.1 ms"},
            {x: 242, y: 274, lbl: "Pixel Tiles", ms: "12 ms"},
            {x: 372, y: 274, lbl: "Qwen3-1.7B", ms: "CPU/RAM"},
            {x: 496, y: 342, lbl: "Hop 1 + 2", ms: "95 µs"},
            {x: 242, y: 368, lbl: "Emulated Check", ms: "24 µs"},
        ];
        // Draw loop track
        ctx.strokeStyle = "#263b4e"; ctx.lineWidth = 2;
        ctx.beginPath();
        nodes.forEach((n, i) => (i === 0 ? ctx.moveTo(n.x, n.y) : ctx.lineTo(n.x, n.y)));
        ctx.closePath(); ctx.stroke();

        // Active stage along the 5-node loop
        const si = Math.floor((p * nodes.length) % nodes.length);

        nodes.forEach((n, i) => {
            const hi = i === si;
            const bw = 104, bh = 42;
            if (hi) glowRect(n.x - bw / 2, n.y - bh / 2, bw, bh, 7, "#17323c", "#4ecfb0", "rgba(78,207,176,.55)", 12);
            else rrect(n.x - bw / 2, n.y - bh / 2, bw, bh, 7, "#14202c", "#2a3f53");
            ctx.fillStyle = hi ? "#64ffcf" : "#dce8f4";
            ctx.font = "bold 11px Consolas, monospace";
            ctx.fillText(n.lbl, n.x - bw / 2 + 8, n.y - 2);
            ctx.fillStyle = hi ? "#f2d078" : "#7892a8";
            ctx.font = "10.5px Consolas, monospace";
            ctx.fillText(n.ms, n.x - bw / 2 + 8, n.y + 13);
        });
        ctx.fillStyle = "#7b96a8"; ctx.font = "11px Consolas, monospace";
        ctx.fillText("Deterministic RAM frame loop · zero host eval / exec / shell", 54, 414);
    }

    const DRAWERS = [drawStep0, drawStep1, drawStep2, drawStep3, drawStep4];
    function frame(now) {
        if (!el("guide").hidden) {
            let p = finished ? 1 : 0.58;
            if (playing) {
                const elapsed = now - stepStart;
                if (elapsed >= STEP_MS) {
                    if (step < 4) {
                        setStep(step + 1, true);
                        p = 0;
                    } else {
                        playing = false;
                        finished = true;
                        p = 1;
                        syncPlayBtn();
                    }
                } else {
                    p = elapsed / STEP_MS;
                }
            }
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
            ctx.clearRect(0, 0, W, H);
            ctx.fillStyle = "#162330";
            for (let gx = 18; gx < W; gx += 26) {
                for (let gy = 18; gy < H; gy += 26) ctx.fillRect(gx, gy, 1.4, 1.4);
            }
            DRAWERS[step](p, now);
            ctx.fillStyle = "#192836"; ctx.fillRect(0, H - 4, W, 4);
            ctx.fillStyle = "#4ecfb0"; ctx.fillRect(0, H - 4, W * p, 4);
        }
        requestAnimationFrame(frame);
    }
    setStep(0, false);
    requestAnimationFrame(frame);
})();
