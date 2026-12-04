"use strict";

const state = { csrf: null, session: false, previewPlanHash: null };

async function api(path, options = {}) {
  const headers = { "Content-Type": "application/json" };
  if (state.csrf) headers["X-CSRF-Token"] = state.csrf;
  const response = await fetch(path, { credentials: "same-origin", ...options, headers });
  const text = await response.text();
  let body = {};
  try { body = text ? JSON.parse(text) : {}; } catch { body = {}; }
  if (!response.ok) {
    const error = new Error(body.message || `HTTP ${response.status}`);
    error.code = body.error_code || "ERROR";
    error.status = response.status;
    throw error;
  }
  return body;
}

async function boot() {
  const fragment = new URLSearchParams(location.hash.replace(/^#/, ""));
  const code = fragment.get("code");
  if (code) {
    const body = await api("/api/v1/session/exchange", {
      method: "POST",
      body: JSON.stringify({ code, landing_path: "/" }),
    });
    state.csrf = body.csrf_token;
    state.session = true;
    history.replaceState(null, "", location.pathname + location.search + "#/task");
  } else {
    // Existing cookie session: recover the CSRF token from the live session.
    try {
      const session = await api("/api/v1/session");
      state.csrf = session.csrf_token;
      state.session = true;
    } catch {
      state.session = false;
      document.getElementById("app").replaceChildren(
        el("p", "会话已失效。请从命令行重新打开 Web 地址（一次性交换码）。", { class: "error" })
      );
      return;
    }
  }
  window.addEventListener("hashchange", route);
  await route();
}

function el(tag, text, attrs = {}) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  return node;
}

async function route() {
  const app = document.getElementById("app");
  app.replaceChildren();
  const hash = location.hash || "#/task";
  if (hash.startsWith("#/task")) return renderTask(app);
  if (hash.startsWith("#/review")) return renderReview(app, hash.split("/")[2] || "");
  if (hash.startsWith("#/evidence")) return renderEvidence(app);
  if (hash.startsWith("#/delivery")) return renderDelivery(app);
  if (hash.startsWith("#/agents")) return renderAgents(app);
  if (hash.startsWith("#/packs")) return renderPacks(app);
  if (hash.startsWith("#/history")) return renderHistory(app);
  return renderTask(app);
}

function clone(templateId) {
  return document.getElementById(templateId).content.cloneNode(true);
}

async function renderTask(app) {
  app.appendChild(clone("task-template"));
  const form = document.getElementById("create-form");
  const error = document.getElementById("create-error");
  try {
    const handles = await api("/api/v1/handles");
    const inputSelect = document.getElementById("input-handles");
    const configSelect = document.getElementById("config-handles");
    for (const handle of handles.handles || []) {
      const option = el("option", `${handle.label || handle.handle} (${handle.kind})`);
      option.value = handle.handle;
      if (handle.kind === "input") inputSelect.appendChild(option);
      else configSelect.appendChild(option);
    }
    if (!inputSelect.options.length) {
      error.textContent = "没有已授权输入目录。请先在命令行运行 doctor --register-input <路径>。";
    }
    // Phase C (C-T04/T10): agent catalog + task packs for run creation.
    try {
      const agents = await api("/api/v1/agents");
      const agentRow = el("div");
      agentRow.appendChild(el("label", "Agent 目录（信息性）"));
      const agentList = el("select", undefined, { id: "agent-catalog", disabled: true });
      for (const agent of agents.agents || []) {
        agentList.appendChild(el("option", `${agent.agent_id} (${agent.enabled ? "enabled" : "disabled"})`));
      }
      if (!(agents.agents || []).length) agentList.appendChild(el("option", "（空）"));
      agentRow.appendChild(agentList);
      form.appendChild(agentRow);
    } catch (err) { /* catalog is informational only */ }
    try {
      const packs = await api("/api/v1/packs");
      const packSelect = document.getElementById("pack-select");
      for (const pack of packs.packs || []) {
        const option = el("option", `${pack.pack_id}@${pack.version} (${pack.workspace_type})`);
        option.value = `${pack.pack_id}@${pack.version}`;
        packSelect.appendChild(option);
      }
      if (!packSelect.options.length) {
        error.textContent = "没有可用任务包，将以无包方式启动。";
      }
    } catch (err) { /* packs optional */ }
  } catch (err) {
    error.textContent = err.message;
  }
  // Stale previews must never ride along with a changed form (409 guard).
  for (const eventName of ["input", "change"]) {
    form.addEventListener(eventName, () => {
      state.previewPlanHash = null;
      const preview = document.getElementById("plan-preview");
      if (preview) preview.textContent = "";
    });
  }
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    error.textContent = "";
    const data = new FormData(form);
    const payload = {
      task_text: String(data.get("task_text") || ""),
      input_handle: String(data.get("input_handle") || ""),
      config_ref: String(data.get("config_ref") || "") || undefined,
      workspace_type: String(data.get("workspace_type") || "Document"),
      review_depth: String(document.getElementById("review-depth-select")?.value || "Standard"),
      strategy: String(document.getElementById("strategy-select")?.value || "race"),
      pack_ref: String(document.getElementById("pack-select")?.value || "") || undefined,
      plan_hash: state.previewPlanHash || undefined,
      quick: data.get("quick") === "on",
      create_key: (crypto.randomUUID ? crypto.randomUUID() : String(Date.now())),
    };
    try {
      // One-shot consumption: a replayed submit must re-preview first.
      state.previewPlanHash = null;
      const result = await api("/api/v1/runs", { method: "POST", body: JSON.stringify(payload) });
      showRun(result.run_id);
    } catch (err) {
      error.textContent = `${err.code}: ${err.message}`;
    }
  });
  const existing = sessionStorage.getItem("arena.last_run");
  if (existing) showRun(existing);
}

async function showRun(runId) {
  sessionStorage.setItem("arena.last_run", runId);
  const section = document.getElementById("run-status");
  section.hidden = false;
  document.getElementById("run-id").textContent = runId;
  const list = document.getElementById("slot-list");
  const cancel = document.getElementById("cancel-run");
  cancel.onclick = async () => {
    try { await api(`/api/v1/runs/${runId}/cancel`, { method: "POST", body: "{}" }); } catch (err) { alert(err.message); }
  };
  const poll = async () => {
    try {
      const status = await api(`/api/v1/runs/${runId}`);
      document.getElementById("run-state").textContent = status.state;
      list.replaceChildren();
      for (const [slot, info] of Object.entries(status.workers || {})) {
        const item = el("li", `${slot}: ${info.status}`);
        const slotCancel = el("button", "取消此槽");
        slotCancel.type = "button";
        slotCancel.onclick = async () => {
          try { await api(`/api/v1/runs/${runId}/slots/${slot}/cancel`, { method: "POST", body: "{}" }); } catch (err) { alert(err.message); }
        };
        const replay = el("button", "重跑此槽");
        replay.type = "button";
        replay.onclick = async () => {
          try { await api(`/api/v1/runs/${runId}/slots/${slot}/replay`, { method: "POST", body: "{}" }); } catch (err) { alert(err.message); }
        };
        item.appendChild(slotCancel);
        item.appendChild(replay);
        list.appendChild(item);
      }
      if (!["COMPLETED", "FAILED", "CANCELLED", "INTERRUPTED"].includes(status.state)) {
        setTimeout(poll, 1000);
      }
    } catch (err) {
      list.replaceChildren(el("li", `状态读取失败：${err.message}`));
    }
  };
  await poll();
}

async function renderReview(app, runId) {
  app.appendChild(clone("review-template"));
  const pending = document.getElementById("review-pending");
  const cards = document.getElementById("candidates");
  const verdictSection = document.getElementById("verdict");
  const target = runId || sessionStorage.getItem("arena.last_run") || "";
  if (!target) { pending.textContent = "尚未选择运行。请先在任务页启动或从历史进入。"; return; }
  try {
    const body = await api(`/api/v1/runs/${target}/candidates`);
    if (body.pending) { pending.textContent = "候选尚未冻结，等待运行完成…"; return; }
    pending.textContent = "只看匿名槽位与证据，不显示身份。";
    for (const candidate of body.candidates || []) {
      const card = el("article", undefined, { class: "card" });
      card.appendChild(el("h3", `匿名槽 ${candidate.slot}`));
      card.appendChild(el("p", `评分：${candidate.score === null || candidate.score === undefined ? "待 ZCode 裁决" : candidate.score}`));
      const summary = candidate.result && candidate.result.summary ? candidate.result.summary : "（无摘要）";
      card.appendChild(el("p", summary));
      const details = el("details");
      details.appendChild(el("summary", "查看完整结果"));
      details.appendChild(el("pre", JSON.stringify(candidate.result || {}, null, 2)));
      card.appendChild(details);
      cards.appendChild(card);
    }
    const verdict = await api(`/api/v1/runs/${target}/verdict`);
    if (!verdict.pending) {
      verdictSection.hidden = false;
      document.getElementById("verdict-text").textContent = verdict.verdict_markdown || "";
    }
    // BA06: evidence anchors + deterministic verify from the review page
    // (operator identity stays operator-only; nothing here leaks paths).
    try {
      const status = await api(`/api/v1/runs/${target}`);
      const version = status.version;
      const evidence = await api(`/api/v1/runs/${target}/evidence`);
      const panel = el("section", undefined, { class: "card" });
      panel.appendChild(el("h3", "证据锚点（匿名，可复核）"));
      if (evidence.legacy_unverified) {
        panel.appendChild(el("p", "该运行无证据快照（旧 V1）：所有证据保持 unverified。"));
      } else {
        for (const item of evidence.items || []) {
          const note = item.parse_status === "unsupported"
            ? `（${item.parse_status}${item.coverage_limitations ? "：" + item.coverage_limitations.join("；") : ""}）`
            : "";
          const row = el("div", `${item.anchor_id} · ${item.locator_type}${note}`);
          const verify = el("button", "复核此锚点");
          verify.type = "button";
          verify.onclick = async () => {
            try {
              const result = await api(`/api/v1/runs/${target}/verify`, {
                method: "POST",
                body: JSON.stringify({ expected_version: version, anchor_id: item.anchor_id }),
              });
              row.textContent = `${item.anchor_id}：${(result.results || []).map((check) => `L${check.layer} ${check.status}`).join("，") || "无检查结果"}`;
            } catch (err) {
              row.textContent = `${item.anchor_id}：复核失败：${err.message}`;
            }
          };
          row.appendChild(verify);
          panel.appendChild(row);
        }
      }
      const deliver = el("button", "预览交付计划");
      deliver.type = "button";
      deliver.onclick = async () => {
        try {
          const plan = await api(`/api/v1/runs/${target}/deliver`, {
            method: "POST",
            body: JSON.stringify({ expected_version: version, mode: "plan", delivery_strategy: "winner" }),
          });
          alert(`交付策略：${plan.delivery_strategy}；主张数：${(plan.claims_preview || []).length}`);
        } catch (err) { alert(err.message); }
      };
      panel.appendChild(el("p", "交付："));
      panel.appendChild(deliver);
      const decisionForm = el("form");
      decisionForm.onclick = (event) => event.stopPropagation();
      const claimInput = el("input", undefined, { placeholder: "主张 ID", type: "text" });
      const claimRow = el("div");
      claimRow.appendChild(el("label", "对主张做裁定"));
      claimRow.appendChild(claimInput);
      decisionForm.appendChild(claimRow);
      const reasonInput = el("input", undefined, { placeholder: "裁定理由", type: "text" });
      const reasonRow = el("div");
      reasonRow.appendChild(el("label", "理由"));
      reasonRow.appendChild(reasonInput);
      decisionForm.appendChild(reasonRow);
      const submit = el("button", "记录裁定");
      submit.type = "submit";
      submit.onclick = async (event) => {
          event.preventDefault();
          const claim = claimInput.value.trim();
          if (!claim) { alert("请填写主张 ID"); return; }
          try {
            const decision = await api(`/api/v1/runs/${target}/decisions`, {
              method: "POST",
              body: JSON.stringify({ expected_version: version, claim_id: claim, decision_type: "accept", reason: reasonInput.value || "operator decision" }),
            });
            alert(`已记录裁定 ${decision.decision_id}（版本 ${decision.version}）`);
          } catch (err) { alert(err.message); }
        };
      decisionForm.appendChild(submit);
      panel.appendChild(decisionForm);
      cards.appendChild(panel);
    } catch (err) {
      pending.textContent = `最小结构化操作读取失败：${err.message}`;
    }
    // BB03: disputes + arbitration + pending from the review projection
    try {
      const review = await api(`/api/v1/runs/${target}/review`);
      const reviewPanel = el("section", undefined, { class: "card" });
      reviewPanel.appendChild(el("h3", "争议与待核实（Deep）"));
      for (const dispute of review.disputes || []) {
        reviewPanel.appendChild(el("p", `${dispute.dispute_id}：${dispute.resolution || "未决"}${dispute.unresolved_reason ? "（" + dispute.unresolved_reason + "）" : ""}`));
      }
      for (const item of review.pending || []) {
        reviewPanel.appendChild(el("p", `待核实 ${item.claim_id}（${item.kind}）`));
      }
      cards.appendChild(reviewPanel);
    } catch (err) {
      pending.textContent = `争议读取失败：${err.message}`;
    }
  } catch (err) {
    pending.textContent = `读取失败：${err.message}`;
  }
}

async function renderHistory(app) {
  app.appendChild(clone("history-template"));
  const metricsBtn = document.getElementById("metrics-btn");
  metricsBtn?.addEventListener("click", async () => {
    try {
      const metrics = await api("/api/v1/history/metrics");
      document.getElementById("metrics-panel").textContent = JSON.stringify(metrics, null, 2);
      document.getElementById("history-metrics").hidden = false;
    } catch (err) {
      document.getElementById("metrics-panel").textContent = `${err.code}: ${err.message}`;
      document.getElementById("history-metrics").hidden = false;
    }
  });
  const body = document.getElementById("history-body");
  const note = document.getElementById("index-state");
  try {
    const runs = await api("/api/v1/runs");
    note.textContent = runs.index_state === "OK"
      ? "索引正常"
      : `索引状态：${runs.index_state}。请运行 doctor --rebuild-index 后再查看历史。`;
    for (const run of runs.items || []) {
      const row = el("tr");
      const link = el("a", run.run_id);
      link.href = `#/review/${run.run_id}`;
      const cell = el("td"); cell.appendChild(link);
      row.appendChild(cell);
      row.appendChild(el("td", run.run_state));
      row.appendChild(el("td", run.workspace_type || "unknown"));
      row.appendChild(el("td", run.last_seq));
      body.appendChild(row);
    }
    if (!(runs.items || []).length) {
      const row = el("tr");
      const cell = el("td", "暂无已索引运行。旧 V1 运行只读展示，缺字段为 unknown。");
      cell.colSpan = 4;
      row.appendChild(cell);
      body.appendChild(row);
    }
  } catch (err) {
    note.textContent = `历史读取失败：${err.message}`;
  }
}

boot().catch((err) => {
  const app = document.getElementById("app");
  app.replaceChildren(el("p", `初始化失败：${err.message}`, { class: "error" }));
});

// Phase C: plan preview + usage panel — inside the routed task template,
// authenticated through the shared api() helper (CSRF token + same-origin).
document.addEventListener("click", async (event) => {
  const target = event.target;
  if (!(target instanceof HTMLElement) || target.id !== "plan-preview-btn") return;
  const section = document.getElementById("plan-section");
  section.hidden = false;
  const form = document.getElementById("create-form");
  const data = new FormData(form);
  try {
    const plan = await api("/api/v1/plans", {
      method: "POST",
      body: JSON.stringify({
        task_text: String(data.get("task_text") || ""),
        input_handle: String(data.get("input_handle") || ""),
        config_ref: String(data.get("config_ref") || "") || undefined,
        workspace_type: String(data.get("workspace_type") || "Document"),
        strategy: String(document.getElementById("strategy-select")?.value || "race"),
        review_depth: String(document.getElementById("review-depth-select")?.value || "Standard"),
        pack_ref: String(document.getElementById("pack-select")?.value || "") || undefined,
      }),
    });
    state.previewPlanHash = plan.plan_hash;
    document.getElementById("plan-preview").textContent = JSON.stringify({ plan_hash: plan.plan_hash, policy_hash: plan.policy_hash }, null, 2);
  } catch (err) {
    document.getElementById("plan-preview").textContent = `${err.code}: ${err.message}`;
  }
});

document.addEventListener("click", async (event) => {
  const target = event.target;
  if (!(target instanceof HTMLElement) || target.id !== "usage-btn") return;
  const runId = document.getElementById("run-id")?.textContent || sessionStorage.getItem("arena.last_run") || "";
  if (!runId) return;
  try {
    const usage = await api(`/api/v1/runs/${runId}/usage`);
    document.getElementById("usage-panel").textContent = JSON.stringify(usage, null, 2);
  } catch (err) {
    document.getElementById("usage-panel").textContent = `${err.code}: ${err.message}`;
  }
});

async function renderEvidence(app) {
  app.appendChild(clone("evidence-template"));
  document.querySelector("#evidence-load")?.addEventListener("click", async () => {
    const runId = document.querySelector('[name="run_id"]').value.trim();
    if (!runId) return;
    const list = document.getElementById("evidence-list");
    list.replaceChildren();
    // Precheck distinguishes 401/403/404 from the live stream itself.
    try {
      await api(`/api/v1/runs/${encodeURIComponent(runId)}`);
    } catch (err) {
      list.replaceChildren(Object.assign(document.createElement("li"), { textContent: `${err.code}: ${err.message}` }));
      return;
    }
    // append must be declared BEFORE any use (temporal dead zone fix):
    const append = (text) => {
      const item = document.createElement("li");
      item.textContent = text;
      list.appendChild(item);  // append, never replaceChildren
    };
    // R15 three-pane: claims -> anchors -> checks/decisions. Fetch the
    // claim graph once, then stream events for live updates.
    let claimsPane = null;
    try {
      const claims = await api(`/api/v1/runs/${encodeURIComponent(runId)}/claims`);
      claimsPane = document.createElement("ul");
      claimsPane.className = "claims-pane";
      for (const claim of claims.claims || []) {
          const row = document.createElement("li");
          row.textContent = `${claim.claim_id || "?"} | ${(claim.anchor_refs || []).join(",")} | checks=${(claim.checks || []).length}`;
          claimsPane.appendChild(row);
        }
      list.appendChild(claimsPane);
    } catch (err) {
      append(`claims unavailable: ${err.code || err.message}`);
    }
    // SSE stream sends NAMED events (public_state / telemetry) — plain
    // onmessage never fires; listeners must match the event names.
    const source = new EventSource(`/api/v1/runs/${encodeURIComponent(runId)}/events`);
    source.addEventListener("public_state", (message) => {
      const event = JSON.parse(message.data);
      append(`${event.seq} | ${event.kind} | slot=${event.slot ?? "-"}`);
    });
    source.addEventListener("telemetry", (message) => {
      append(`telemetry | ${JSON.stringify(message.data).slice(0, 120)}`);
    });
    source.onerror = () => {
      // Do NOT close: the browser auto-reconnects with Last-Event-ID,
      // resuming from the last received seq (network blips recover).
      append("event stream interrupted — reconnecting (Last-Event-ID resume)");
    };
  });
}

async function renderDelivery(app) {
  app.appendChild(clone("delivery-template"));
  const body = document.getElementById("delivery-body");
  document.querySelector("#delivery-load")?.addEventListener("click", async () => {
    const runId = document.querySelector('[name="run_id"]').value.trim();
    if (!runId) return;
    try {
      const verdict = await api(`/api/v1/runs/${encodeURIComponent(runId)}/verdict`);
      if (verdict.pending) {
        body.textContent = "run 未冻结 — 尚无裁决/记分卡（CLI: arena freeze 后可读）";
        return;
      }
      const lines = [];
      lines.push(`verdict: ${(verdict.verdict_markdown || "(empty)").split("\n").slice(0, 8).join("\n")}`);
      lines.push(`scorecard: ${verdict.scorecard ? JSON.stringify(verdict.scorecard) : "(none)"}`);
      // Read-only delivery preview via the frozen POST /deliver mode=preview
      // (decided claims; execute/export/apply stay CLI-only — design question
      // reported to the operator, D43).
      try {
        const preview = await api(`/api/v1/runs/${encodeURIComponent(runId)}/deliver`, {
          method: "POST",
          body: JSON.stringify({ mode: "preview", delivery_strategy: "winner" }),
        });
        const claims = (preview.claims_preview || []).map((c) => `- ${(c.claim || c.text || JSON.stringify(c)).slice(0, 160)}`);
        lines.push(`delivery preview (${preview.delivery_strategy}):`);
        lines.push(claims.length ? claims.join("\n") : "(no decided claims yet)");
      } catch (err) {
        lines.push(`delivery preview unavailable: ${err.code}`);
      }
      lines.push("deliver execute / export(word,excel,pdf) / build apply 见 CLI: arena deliver --help");
      body.textContent = lines.join("\n");
    } catch (err) {
      body.textContent = `${err.code}: ${err.message}`;
    }
  });
}

async function renderAgents(app) {
  app.appendChild(clone("agents-template"));
  const table = document.querySelector("#agents-table tbody");
  try {
    const data = await api("/api/v1/agents");
    for (const agent of data.agents || []) {
      const row = document.createElement("tr");
      for (const cell of [agent.agent_id, String(agent.enabled), agent.model || "-", JSON.stringify(agent.restrictions)]) {
        const td = document.createElement("td");
        td.textContent = cell;
        row.appendChild(td);
      }
      table.appendChild(row);
    }
  } catch (err) {
    const row = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 4;
    td.textContent = `${err.code}: ${err.message}`;
    row.appendChild(td);
    table.appendChild(row);
  }
}

async function renderPacks(app) {
  app.appendChild(clone("packs-template"));
  const tbody = document.querySelector("#packs-table tbody");
  try {
    const data = await api("/api/v1/packs");
    for (const pack of data.packs || []) {
      const row = document.createElement("tr");
      for (const cell of [pack.pack_id, pack.version || "-", pack.pack_hash || "-"]) {
        const td = document.createElement("td");
        td.textContent = cell;
        row.appendChild(td);
      }
      tbody.appendChild(row);
    }
    if (!tbody.children.length) {
      const row = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 3;
      td.textContent = "no packs registered";
      row.appendChild(td);
      tbody.appendChild(row);
    }
  } catch (err) {
    const row = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 3;
    td.textContent = `${err.code}: ${err.message}`;
    row.appendChild(td);
    tbody.appendChild(row);
  }
}
