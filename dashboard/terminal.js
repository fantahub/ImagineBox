"use strict";
// Multi-line Review Demo UI: 760x420 RGB frame sync, multi-row glyph strip,
// numbered multi-line proposal preview, Guided Scenarios, paste, and telemetry.
(() => {
    const $ = id => document.getElementById(id);
    let state = null, shownSeq = -1, requestedSeq = -1, errorUntil = 0, modelsBuilt = false, judgesBuilt = false;
    const KEYS = new Set([
        "Enter", "Tab", "Backspace", "Delete",
        "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End",
    ]);
    const WHO_BY = {you: "you", qwen: "Qwen3 coder (pixel-only)"};

    async function post(path, body) {
        const res = await fetch(path, {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify(body || {}),
        });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw Error(data.error || "Request failed");
        return data;
    }

    function flash(message, bad) {
        const n = $("termNote");
        if (!n) return;
        n.textContent = message;
        n.classList.toggle("bad", Boolean(bad));
        if (bad) errorUntil = Date.now() + 4500;
    }

    function uplus(g) {
        return "U+" + g.codePointAt(0).toString(16).toUpperCase().padStart(4, "0");
    }

    function showToken(ch) {
        if (ch === " ") return "␠";
        if (ch === "\t") return "⇥";
        if (ch === "\n") return "↵";
        return ch;
    }

    function fmtMs(ms) {
        if (ms == null) return "Active";
        return ms < 1 ? Math.max(1, Math.round(ms * 1000)) + " µs" : ms.toFixed(2) + " ms";
    }

    function updateFrame(seq, tick) {
        if (seq === requestedSeq || seq <= shownSeq) return;
        requestedSeq = seq;
        const preload = new Image();
        const url = "/api/terminal/frame.png?seq=" + seq + "&t=" + tick;
        preload.onload = () => {
            if (seq > shownSeq) {
                shownSeq = seq;
                $("termRaw").src = url;
            }
        };
        preload.src = url;
    }

    function renderStrip(s) {
        const strip = $("strip");
        strip.replaceChildren();
        if (!s.glyphs || !s.glyphs.length) {
            strip.textContent = "Draft Hop-1 glyph strip (base → Hop 1) · Shift+Enter inserts ↵ (↩ U+21A9)";
            return;
        }
        for (const g of s.glyphs) {
            const isNl = g.char === "\n";
            const cell = document.createElement("div");
            if (isNl) cell.className = "nl-cell";
            cell.title = `Ln ${g.ln || 1}:Col ${g.col || 1} · Base ${uplus(g.base)} → Hop-1 ${uplus(g.first)}`;
            const c = document.createElement("b");
            c.textContent = showToken(g.char);
            const base = document.createElement("span");
            base.textContent = g.base;
            const first = document.createElement("span");
            first.textContent = g.first;
            cell.append(c, base, first);
            strip.append(cell);
            if (isNl) {
                const br = document.createElement("div");
                br.className = "nl-break";
                br.setAttribute("aria-hidden", "true");
                strip.append(br);
            }
        }
        strip.scrollTop = strip.scrollHeight;
    }

    function renderProposalLines(container, text) {
        container.replaceChildren();
        if (!text) {
            const empty = document.createElement("span");
            empty.className = "proposal-empty";
            empty.textContent = "No submission awaiting review — click a Guided Scenario above or type & press Enter";
            container.append(empty);
            return;
        }
        const lines = String(text).split("\n");
        lines.forEach((lnText, idx) => {
            const row = document.createElement("div");
            row.className = "proposal-row";
            const num = document.createElement("span");
            num.className = "proposal-ln";
            num.textContent = String(idx + 1);
            const code = document.createElement("span");
            code.className = "proposal-code";
            code.textContent = lnText || " ";
            row.append(num, code);
            container.append(row);
        });
    }

    function renderReview(s) {
        const p = s.pending, last = s.last_review, shown = p || last, rows = $("termRows");
        const gateOn = Boolean(s.require_approval);
        $("gateToggle").checked = gateOn;
        if ($("safetyToggle")) $("safetyToggle").checked = Boolean(s.safety_enabled);

        if ($("draftStat")) {
            const dLines = s.draft_lines || 1;
            const wRows = s.wrapped_rows || 1;
            $("draftStat").textContent = s.glyphs?.length
                ? `Draft: ${s.glyphs.length} tok · ${dLines} line${dLines !== 1 ? "s" : ""} (${wRows} visual row${wRows !== 1 ? "s" : ""})`
                : "Shift+Enter = new line · Enter = submit · Paste supported";
        }

        const jSel = $("judgeSelect");
        if (jSel && Array.isArray(s.safety_adapters) && !judgesBuilt) {
            jSel.replaceChildren();
            for (const a of s.safety_adapters) {
                const opt = new Option(a.installed ? a.label : `${a.label} (optional · not installed)`, a.id);
                opt.disabled = !a.installed;
                jSel.add(opt);
            }
            judgesBuilt = true;
        }
        if (jSel && judgesBuilt && s.safety_adapter_id && jSel.value !== s.safety_adapter_id) {
            jSel.value = s.safety_adapter_id;
        }
        if ($("judgeStateBadge")) {
            $("judgeStateBadge").textContent = !s.safety_enabled
                ? "Safety Reviewer OFF (deterministic Hop-1/Hop-2 check only)"
                : `Active · ${s.safety_label || "Deterministic Policy Floor"}`;
        }

        const pill = $("safetyPill"), sf = s.last_safety;
        if (pill) {
            if (sf && sf.verdict) {
                const v = sf.verdict.toLowerCase();
                pill.hidden = false;
                pill.className = `safety-pill ${v}`;
                const lat = sf.ms != null ? ` (${sf.ms < 1 ? "<1" : Math.round(sf.ms)} ms)` : "";
                pill.textContent = `SAFETY REVIEWER · ${sf.verdict} · ${sf.reason}${lat}`;
            } else {
                pill.hidden = true;
            }
        }

        renderProposalLines($("termLine"), shown ? shown.line : "");
        const shownLines = shown ? shown.line.split("\n").length : 0;
        if ($("lineCountBadge")) {
            $("lineCountBadge").textContent = p
                ? `Pending · ${shownLines} line${shownLines !== 1 ? "s" : ""} · ${p.rows.length} tokens`
                : last
                    ? `Committed · ${shownLines} line${shownLines !== 1 ? "s" : ""}`
                    : "Idle";
        }

        if (p) {
            $("termMeta").textContent = `Proposed by ${WHO_BY[p.by] || p.by} · ${shownLines} line${shownLines !== 1 ? "s" : ""} (${p.line.length} chars) · receipt expires in ${Math.floor(p.expires_in / 60)}:${String(p.expires_in % 60).padStart(2, "0")}`;
        } else if (last) {
            $("termMeta").textContent = `Last committed (${WHO_BY[last.by] || last.by}) · ${shownLines} line${shownLines !== 1 ? "s" : ""} (${last.line.length} chars) · ${last.auto ? "auto-verified" : "engineer approved"}`;
        } else {
            $("termMeta").textContent = gateOn
                ? "Engineer Must Approve is ON — press Enter (or click a Guided Scenario) to inspect every glyph before Hop 2."
                : "Engineer Must Approve is OFF — ALLOW submissions verify both hops automatically; WARN still pauses.";
        }

        $("termSha").textContent = shown ? `SHA-256 ${shown.sha256}` : "";
        const e2eEl = $("e2eMeta");
        if (e2eEl && s.e2e) {
            e2eEl.textContent = `E2E ${s.e2e.suite} · K1 ${s.e2e.k1_fp} · K2 ${s.e2e.k2_fp}`;
            e2eEl.title = `Session ${s.e2e.session_id} · sender ${s.e2e.sender_fp} → bridge ${s.e2e.bridge_fp} → terminal ${s.e2e.term_fp}`;
        }

        rows.replaceChildren();
        let allMatch = Boolean(shown);
        for (const [i, r] of (shown ? shown.rows : []).entries()) {
            const tr = rows.insertRow(), ok = r.base === r.decoded;
            if (r.char === "\n") tr.className = "nl-row";
            allMatch = allMatch && ok;
            tr.insertCell().textContent = `${r.ln || 1}:${r.col || (i + 1)}`;
            tr.insertCell().textContent = showToken(r.char);
            for (const g of [r.base, r.first, r.decoded]) {
                const td = tr.insertCell();
                td.textContent = g;
                const small = document.createElement("small");
                small.textContent = uplus(g);
                td.append(small);
            }
            const verdict = tr.insertCell();
            verdict.textContent = ok ? "=" : "≠";
            verdict.className = ok ? "match" : "mismatch";
        }

        $("termVerdict").textContent = p
            ? (allMatch ? "All Hop-1 envelopes verified & matched" : "First-hop mismatch")
            : last
                ? (last.auto ? "Both hops verified (auto)" : "Approved & committed through Hop 2")
                : "Waiting for a submission";
        $("termApprove").disabled = !p || !allMatch;
        $("termReject").disabled = !p;
        $("termApprove").classList.toggle("pass", Boolean(p && allMatch));
        $("termReject").classList.toggle("fail", Boolean(p));
    }

    function renderWorkstation(s) {
        const q = s.qwen || {};
        const activeWork = Boolean(q.thinking || (s.driver === "qwen" && s.agent_running && !s.pending));
        $("cpuUnit").classList.toggle("working", activeWork);
        $("ramUnit").classList.toggle("working", activeWork);
        if ($("cryptoUnit")) $("cryptoUnit").classList.toggle("working", Boolean(s.pending));
        $("cpuSub").textContent = s.driver === "qwen"
            ? `CPU · symbol hops, pixel reader & ${q.model || "Qwen3-1.7B"}`
            : "CPU · mod-297 hops, non-executing checker & 760×420 renderer";
        $("ramSub").textContent = `Volatile RAM · ${s.buffer[0]}/${s.buffer[1]} lossless RGB frames (0 disk writes)`;
        if ($("cryptoSub") && s.e2e) {
            $("cryptoSub").textContent = `Session ${s.e2e.session_id} · K1 ${s.e2e.k1_fp} · K2 ${s.e2e.k2_fp}`;
        }
        $("runtimeState").textContent = s.activity_state || "Waiting for input";

        const list = $("activity");
        list.replaceChildren();
        const stages = s.stages || [];
        if (!stages.length) {
            const li = document.createElement("li");
            const who = document.createElement("div"); who.className = "actor";
            const name = document.createElement("strong"); name.textContent = "Airlock ready";
            const kind = document.createElement("span"); kind.textContent = "Software · CPU / RAM";
            who.append(name, kind);
            const detail = document.createElement("span"); detail.className = "operation";
            detail.textContent = "Launch a Guided Scenario above, type directly in the 760×420 terminal (Shift+Enter for new lines), or paste a multi-line snippet.";
            const dur = document.createElement("small"); dur.textContent = "—";
            li.append(who, detail, dur);
            list.append(li);
            return;
        }
        for (const st of stages) {
            const li = document.createElement("li");
            li.classList.toggle("inference", Boolean(st.inference));
            const who = document.createElement("div"); who.className = "actor";
            const name = document.createElement("strong"); name.textContent = st.actor;
            const kind = document.createElement("span"); kind.textContent = st.kind;
            who.append(name, kind);
            const detail = document.createElement("span"); detail.className = "operation";
            detail.textContent = st.detail;
            const dur = document.createElement("small"); dur.textContent = fmtMs(st.ms);
            li.append(who, detail, dur);
            list.append(li);
        }
    }

    function renderBenchAndIncidents(s) {
        const rows = $("rows");
        rows.replaceChildren();
        const appendGlyphRow = (label, char, base, first, decoded, second, tag, status) => {
            const tr = rows.insertRow();
            tr.insertCell().textContent = label;
            tr.insertCell().textContent = showToken(char);
            for (const g of [base, first, decoded, second]) {
                const td = tr.insertCell();
                td.textContent = g || "—";
                if (g) {
                    const small = document.createElement("small");
                    small.textContent = uplus(g);
                    td.append(small);
                }
            }
            const tagTd = tr.insertCell();
            tagTd.className = "mono";
            tagTd.textContent = tag || "—";
            tr.insertCell().textContent = status;
        };
        if (s.pending) {
            s.pending.rows.forEach((r, idx) => appendGlyphRow(
                `Pending · ${r.ln || 1}:${r.col || (idx + 1)}`,
                r.char, r.base, r.first, r.decoded, null, r.tag1 || "—", "Awaiting review"
            ));
        }
        s.history.slice(-10).reverse().forEach((h, hIdx) => {
            const blockNum = s.history.length - hIdx;
            (h.glyphs || []).forEach((g, idx) => appendGlyphRow(
                `B${blockNum} · ${g.ln || 1}:${g.col || (idx + 1)}`,
                g.char, g.base, g.first, g.decoded, g.second,
                g.tag2 ? `${g.tag1}→${g.tag2}` : (g.tag1 || "—"),
                "Approved"
            ));
        });

        const issues = $("issues");
        issues.replaceChildren();
        const inc = s.incidents || [];
        if (!inc.length) {
            issues.textContent = "No cryptographic tamper events, Safety Reviewer blocks, or rejected submissions in this session yet.";
            return;
        }
        for (const item of inc.slice().reverse()) {
            const div = document.createElement("div");
            div.className = "issue";
            const h2 = document.createElement("h2");
            h2.textContent = item.kind;
            const p = document.createElement("p");
            p.textContent = `${item.detail}\nSubmission:\n${item.line}`;
            div.append(h2, p);
            issues.append(div);
        }
    }

    function renderQwenBar(s) {
        const q = s.qwen || {};
        const coderSel = $("coderSelect");
        if (coderSel && Array.isArray(q.models) && !modelsBuilt) {
            coderSel.replaceChildren();
            for (const m of q.models) {
                const opt = new Option(m.installed ? m.label : `${m.label} (optional · not installed)`, m.id);
                opt.disabled = !m.installed;
                coderSel.add(opt);
            }
            modelsBuilt = true;
        }
        if (coderSel && modelsBuilt && q.model_id && coderSel.value !== q.model_id) {
            coderSel.value = q.model_id;
        }
        $("drvQwen").disabled = !q.available;
        const statusBit = !q.available
            ? "optional local GGUF not installed · CPU demo & review airlock 100% active"
            : q.thinking
                ? "inferring from 760×420 RGB pixels…"
                : q.server_running
                    ? `online · auto-off in ${q.idle_left}s`
                    : "standby · send prompt to wake";
        $("qwenBadge").textContent = `Coder (${statusBit}) · X25519+AES-256-GCM Hop 1 → Safety Reviewer → Engineer Gate → Hop 2`;
    }

    function render(s) {
        if (state && s.seq < state.seq) { shownSeq = -1; requestedSeq = -1; }
        state = s;
        updateFrame(s.seq, s.tick);
        renderStrip(s);
        renderReview(s);
        renderQwenBar(s);
        renderWorkstation(s);
        renderBenchAndIncidents(s);
        $("drvYou").setAttribute("aria-pressed", String(s.driver === "you"));
        $("drvQwen").setAttribute("aria-pressed", String(s.driver === "qwen"));
        if (s.driver === "qwen") {
            $("termProgress").hidden = false;
            $("termProgress").textContent = `Qwen: ${s.qwen?.lines || 0}${s.qwen?.thinking ? " (pixels…)" : ""}`;
        } else {
            $("termProgress").hidden = true;
            $("termProgress").textContent = "";
        }
        $("termClock").textContent = `tick ${s.tick} · frame ${s.seq} · RAM ${s.buffer[0]}/${s.buffer[1]}`;
        if (Date.now() > errorUntil) flash(s.note);
    }

    function connect() {
        const source = new EventSource("/api/terminal/stream");
        source.onmessage = e => render(JSON.parse(e.data));
        source.onerror = () => { $("termLink").textContent = "Reconnecting…"; };
        source.onopen = () => { shownSeq = -1; requestedSeq = -1; $("termLink").textContent = "Live"; };
    }

    function focusIfYou() {
        if (!state || state.driver === "you") $("console").focus({preventScroll: true});
    }

    // ---- Keyboard & Paste on #console
    $("console").addEventListener("keydown", async e => {
        if (!state || e.ctrlKey || e.metaKey || e.altKey) return;
        if (state.driver !== "you" && (state.agent_running || state.qwen?.thinking)) return;
        if (e.key === "Enter" && e.shiftKey) {
            e.preventDefault();
            try { await post("/api/terminal/key", {key: "Shift+Enter"}); } catch (err) { flash(err.message, true); }
            return;
        }
        if (!(KEYS.has(e.key) || e.key.length === 1)) return;
        e.preventDefault();
        try { await post("/api/terminal/key", {key: e.key}); } catch (err) { flash(err.message, true); }
    });

    $("console").addEventListener("paste", async e => {
        const text = e.clipboardData?.getData("text");
        if (!text) return;
        e.preventDefault();
        try {
            const res = await post("/api/terminal/paste", {text, submit: false});
            flash(`Pasted ${res.inserted} characters into Hop-1 draft (${res.tokens} sealed tokens). Press Enter to review.`);
        } catch (err) {
            flash(err.message, true);
        }
    });

    $("console").addEventListener("click", () => $("console").focus());

    // ---- Multi-Line Composer Drawer
    async function sendComposer(submitNow) {
        const box = $("composerInput");
        const text = box ? box.value : "";
        if (!text.trim()) {
            flash("Enter or paste at least one line in the composer first.", true);
            return;
        }
        try {
            await post("/api/terminal/paste", {text, submit: submitNow});
            box.value = "";
            if (!submitNow) focusIfYou();
        } catch (err) {
            flash(err.message, true);
        }
    }
    if ($("composerInsertBtn")) $("composerInsertBtn").onclick = () => sendComposer(false);
    if ($("composerSubmitBtn")) $("composerSubmitBtn").onclick = () => sendComposer(true);
    if ($("composerInput")) {
        $("composerInput").addEventListener("keydown", e => {
            if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                e.preventDefault();
                sendComposer(true);
            }
        });
    }

    // ---- Guided Review Scenario Buttons
    document.querySelectorAll("[data-demo]").forEach(btn => {
        btn.onclick = async () => {
            const scenario = btn.dataset.demo;
            document.querySelectorAll("[data-demo]").forEach(b => b.removeAttribute("aria-pressed"));
            btn.setAttribute("aria-pressed", "true");
            try {
                const res = await post("/api/terminal/demo", {scenario});
                flash(res.note || `Loaded scenario: ${scenario}`);
            } catch (err) {
                flash(err.message, true);
            }
        };
    });

    // ---- Controls & Review Gate
    $("drvYou").onclick = () => post("/api/terminal/control", {action: "driver", value: "you"}).then(focusIfYou).catch(err => flash(err.message, true));
    $("drvQwen").onclick = () => post("/api/terminal/control", {action: "driver", value: "qwen"}).then(() => $("qwenGoal").focus({preventScroll: true})).catch(err => flash(err.message, true));
    $("termReset").onclick = () => {
        shownSeq = -1; requestedSeq = -1;
        document.querySelectorAll("[data-demo]").forEach(b => b.removeAttribute("aria-pressed"));
        post("/api/terminal/control", {action: "reset"}).then(focusIfYou).catch(err => flash(err.message, true));
    };
    $("gateToggle").onchange = () => post("/api/terminal/control", {action: "approval_gate", value: $("gateToggle").checked}).catch(err => flash(err.message, true));
    if ($("safetyToggle")) $("safetyToggle").onchange = () => post("/api/terminal/control", {action: "safety_gate", value: $("safetyToggle").checked}).catch(err => flash(err.message, true));
    $("termApprove").onclick = () => post("/api/terminal/review", {decision: "Approve", receipt: state?.pending?.receipt}).then(focusIfYou).catch(err => flash(err.message, true));
    $("termReject").onclick = () => post("/api/terminal/review", {decision: "Reject", receipt: state?.pending?.receipt}).then(focusIfYou).catch(err => flash(err.message, true));
    $("termSave").onclick = () => post("/api/terminal/save").then(d => flash(`Saved ${d.frames} lossless PNG frames to ${d.path}`)).catch(err => flash(err.message, true));

    if ($("coderSelect")) {
        $("coderSelect").onchange = e => post("/api/terminal/control", {action: "qwen_model", value: e.target.value})
            .then(d => flash(`Selected coder checkpoint: ${d.model}`))
            .catch(err => flash(err.message, true));
    }
    if ($("judgeSelect")) {
        $("judgeSelect").onchange = e => post("/api/terminal/control", {action: "safety_adapter", value: e.target.value, preload: false})
            .then(d => flash(`Selected Safety Reviewer: ${d.adapter}`))
            .catch(err => flash(err.message, true));
    }
    if ($("judgePreloadBtn")) {
        $("judgePreloadBtn").onclick = () => {
            const val = $("judgeSelect")?.value || "floor_only";
            post("/api/terminal/control", {action: "safety_adapter", value: val, preload: true})
                .then(d => flash(`Active Safety Reviewer: ${d.adapter}`))
                .catch(err => flash(err.message, true));
        };
    }

    $("qwenGoal").addEventListener("keydown", e => {
        if (e.key === "Enter") { e.preventDefault(); $("qwenApply").click(); }
    });
    $("qwenApply").onclick = () => {
        const text = $("qwenGoal").value.trim();
        if (!text) return;
        $("qwenGoal").value = "";
        post("/api/terminal/control", {action: "qwen_goal", value: {goal: text, autostart: true}})
            .catch(err => flash(err.message, true));
    };

    fetch("/api/terminal/state").then(r => r.json()).then(render).catch(() => {});
    if (!new URLSearchParams(location.search).has("nosse")) connect();
})();
