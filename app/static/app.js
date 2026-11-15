// Minimal chat client: no build step, no framework. Talks to POST /chat and renders the
// answer, citations, the pending-action banner, and the operational trace.
(() => {
  const $ = (id) => document.getElementById(id);
  const messages = $("messages"), form = $("form"), input = $("input"), emp = $("emp");
  const send = $("send"), pending = $("pending"), pendingText = $("pending-text");
  let sessionId = null, busy = false;

  const RATE_NOTE = "the free-tier model allows 8,000 tokens per minute and a turn uses 4–5 model calls, so a turn can wait up to a minute for the window; the model itself answers in a few seconds";
  let noticeTimer = null;
  function notice(text, ms = 6000) {
    const n = $("notice");
    n.textContent = text; n.style.display = "block";
    clearTimeout(noticeTimer); noticeTimer = setTimeout(() => { n.style.display = "none"; }, ms);
  }
  function setBusy(on) {
    busy = on; send.disabled = on;
    document.querySelectorAll("#demos button").forEach((b) => { b.disabled = on; });
  }

  const escapeHtml = (s) => String(s).replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  // Tiny markdown: **bold**, bullets, numbered lists, line breaks. Enough for the answer format.
  const render = (text) => escapeHtml(text)
    .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>")
    .replace(/\[([a-z0-9-]+) § ([^\]]+)\]/g, '<span class="cite-inline" style="color:#0969da">[$1 § $2]</span>');

  function add(role, html) {
    const div = document.createElement("div");
    div.className = `msg ${role}`;
    div.innerHTML = html;
    messages.appendChild(div);
    messages.scrollTop = messages.scrollHeight;
    return div;
  }

  function renderCitations(cites) {
    if (!cites || !cites.length) return "";
    const items = cites.map((c) => {
      const mark = c.cited_in_answer ? "" : ' <span class="muted">(supporting, not cited inline)</span>';
      const score = c.score != null ? ` <span class="muted">score ${Number(c.score).toFixed(3)}</span>` : "";
      return `<div class="cite"><span class="key">[${escapeHtml(c.doc_id)} § ${escapeHtml(c.section.split(">").pop().trim())}]</span> ${escapeHtml(c.title)}${score}${mark}<div class="snip">“${escapeHtml(c.snippet)}”</div></div>`;
    }).join("");
    return `<div class="cites"><b>Sources</b>${items}</div>`;
  }

  function renderTrace(t) {
    const lines = [];
    lines.push(`intent: ${t.intent}${t.intent_reason ? "  (" + t.intent_reason + ")" : ""}`);
    lines.push(`mode: ${t.mode}   employee_id: ${t.employee_id || "-"}   llm_calls: ${t.llm_calls}   ${t.duration_ms} ms`);
    if (t.tool_calls.length) {
      lines.push("tool calls:");
      for (const c of t.tool_calls) {
        const args = Object.entries(c.args).map(([k, v]) => `${k}=${JSON.stringify(v)}`).join(", ");
        lines.push(`  ${c.step}. ${c.tool}(${args}) -> ${c.ok ? "ok" : "ERROR " + c.error} [${c.duration_ms} ms]`);
        lines.push(`       ${c.output_summary}`);
        if (c.guardrail_note) lines.push(`       guardrail: ${c.guardrail_note}`);
      }
    } else lines.push("tool calls: none");
    if (t.sources.length) {
      lines.push("sources:");
      for (const s of t.sources) lines.push(`  ${s.cited_in_answer ? "*" : " "} [${s.doc_id} § ${s.section}]${s.score != null ? " score=" + Number(s.score).toFixed(3) : ""}`);
    } else lines.push("sources: none");
    if (t.retrieval_max_score != null) lines.push(`retrieval_max_score: ${Number(t.retrieval_max_score).toFixed(3)}`);
    lines.push(`answer_basis: ${t.answer_basis}`);
    lines.push(`guardrails_triggered: ${t.guardrails_triggered.length ? t.guardrails_triggered.join(", ") : "none"}`);
    lines.push(`escalation: ${t.escalation.decision}${t.escalation.reason ? " — " + t.escalation.reason : ""}`);
    if (t.llm_usage && t.llm_usage.length) {
      lines.push("llm calls: " + t.llm_usage.map((u) => {
        const tok = u.total_tokens ? ` ${u.total_tokens} tok` : "";
        const left = u.rate_limit && u.rate_limit.remaining_tokens ? ` (tpm left ${u.rate_limit.remaining_tokens})` : "";
        return `${u.purpose} ${(u.latency_ms / 1000).toFixed(1)}s${tok}${left}${u.error ? " ERROR" : ""}`;
      }).join(" · "));
    }
    if (t.errors.length) lines.push("errors: " + t.errors.join("; "));
    $("trace").textContent = lines.join("\n");
    $("trace").classList.remove("muted");
    $("trace-meta").textContent = `· ${t.llm_model || ""}`;
  }

  function showPending(p) {
    if (p) { pendingText.textContent = `Pending action (nothing created yet): ${p.tool} — ${p.summary}`; pending.style.display = "block"; }
    else pending.style.display = "none";
  }

  async function ask(text) {
    if (!text.trim()) return;
    if (busy) { notice("Still working on the previous message — " + RATE_NOTE + "."); return; }
    setBusy(true);
    add("user", escapeHtml(text));
    const thinking = add("assistant", '<span class="muted">working… 0 s</span>');
    const started = Date.now();
    const ticker = setInterval(() => {
      const secs = Math.round((Date.now() - started) / 1000);
      const why = secs >= 8 ? ` — waiting on the free-tier rate limit (${RATE_NOTE.split(";")[0]})` : (secs >= 3 ? " — first request after a cold start can take ~20 s" : "");
      thinking.innerHTML = `<span class="muted">working… ${secs} s${escapeHtml(why)}</span>`;
    }, 1000);
    try {
      const body = { message: text, session_id: sessionId };
      if (emp.value.trim()) body.employee_id = emp.value.trim();
      const r = await fetch("/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail ? JSON.stringify(data.detail) : r.statusText);
      sessionId = data.session_id;
      const esc = data.trace.escalation.decision;
      const waited = (data.trace.llm_usage || []).filter((u) => u.latency_ms >= 10000).reduce((a, u) => a + u.latency_ms, 0);
      const waitNote = waited ? `<div class="muted" style="margin-top:8px">⏱ this turn spent ~${Math.round(waited / 1000)} s waiting for the free-tier rate-limit window (see the llm calls line in the trace); the model's own time was a few seconds.</div>` : "";
      thinking.innerHTML = `<span class="badge esc-${esc}">${esc.replace(/_/g, " ")}</span><span class="badge">${data.trace.mode}</span><br>` + render(data.answer) + renderCitations(data.citations) + waitNote;
      renderTrace(data.trace);
      showPending(data.pending_action);
    } catch (e) {
      thinking.innerHTML = `<span style="color:#cf222e">Request failed: ${escapeHtml(e.message)}</span>`;
    } finally {
      clearInterval(ticker);
      setBusy(false); input.focus();
    }
  }

  form.addEventListener("submit", (e) => { e.preventDefault(); const t = input.value; input.value = ""; ask(t); });
  // A disabled submit button blocks implicit (Enter) submission silently, so say what's happening;
  // the typed text stays in the box for when the current turn finishes.
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && busy) {
      e.preventDefault();
      notice("Still answering the previous message; your text is kept — press Enter again when the answer appears. (" + RATE_NOTE + ".)", 9000);
    }
  });
  $("confirm").addEventListener("click", () => ask("yes, go ahead"));
  $("cancel").addEventListener("click", () => ask("no, cancel that"));
  // Reset is synchronous on purpose: the UI and sessionId are cleared immediately, and the
  // server-side DELETE is fire-and-forget housekeeping (the server also expires idle sessions).
  // Awaiting the DELETE before clearing raced with runDemo: the first demo message was posted,
  // then the late clear wiped its "working…" bubble, so its answer never appeared.
  function resetConversation() {
    const old = sessionId;
    sessionId = null; messages.innerHTML = ""; showPending(null);
    add("assistant", "New conversation started.");
    $("trace").textContent = "Send a message to see the trace."; $("trace").classList.add("muted");
    if (old) fetch(`/chat/${old}`, { method: "DELETE" }).catch(() => {});
  }
  $("reset").addEventListener("click", resetConversation);

  async function runDemo(msgs) {
    resetConversation();
    for (const m of msgs) { await ask(m); }
  }

  fetch("/api/demos").then((r) => r.json()).then((d) => {
    const labels = { "remote-work": "Workflow 1 — remote work eligibility (EMP-1003, new hire)", "remote-work-eligible": "Workflow 1 — eligible employee + follow-up (EMP-1005)",
      "pto-request": "Workflow 2 — PTO request, compliant (EMP-1001)", "pto-request-exception": "Workflow 2 — PTO request over balance (EMP-1017)", "guardrails": "Guardrails — refusal, missing ID, ticket + confirmation" };
    const box = $("demos"); box.innerHTML = ""; box.classList.remove("muted");
    for (const demo of d.demos) {
      const b = document.createElement("button");
      b.innerHTML = `${escapeHtml(labels[demo.name] || demo.name)}<small>${demo.messages.length} message${demo.messages.length > 1 ? "s" : ""}: “${escapeHtml(demo.messages[0].slice(0, 70))}…”</small>`;
      b.addEventListener("click", () => runDemo(demo.messages));
      box.appendChild(b);
    }
  }).catch(() => { $("demos").textContent = "demos unavailable"; });

  fetch("/health").then((r) => r.json()).then((h) => {
    const ok = h.mcp.connected && h.llm.configured;
    $("status").innerHTML = `MCP <b class="${h.mcp.connected ? "" : "bad"}">${h.mcp.connected ? h.mcp.tools.length + " tools" : "down"}</b> · LLM <b class="${h.llm.configured ? "" : "bad"}">${h.llm.configured ? h.llm.model : "not configured"}</b> · index <b class="${h.index.exists ? "" : "bad"}">${h.index.exists ? (h.index.warm ? "warm" : "cold") : "missing"}</b>${ok ? "" : " · <b class=\"bad\">degraded</b>"}`;
  }).catch(() => { $("status").textContent = "health check failed"; });
})();
