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
        // A pack whose registered hash no longer matches is not selectable.
        if (pack.verified === false) continue;
        const option = el("option", `${pack.pack_id}@${pack.version} (${pack.workspace_type})`);
        option.value = `${pack.pack_id}@${pack.version}`;
        packSelect.appendChild(option);
      }
      if (!packSelect.options.length) {
        error.textContent = "没有可用任务包，将以无包方式启动。";
      }
      // S20: the Pack page hands the chosen pack over to this real form.
      const pending = sessionStorage.getItem("arena.pending_pack");
      if (pending) {
        sessionStorage.removeItem("arena.pending_pack");
        if ([...packSelect.options].some((option) => option.value === pending)) {
          packSelect.value = pending;
        }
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
    document.getElementById("history-metrics").hidden = false;
    try {
      const metrics = await api("/api/v1/history/metrics");
      renderMetrics(metrics);
    } catch (err) {
      document.getElementById("metrics-panel").textContent = `${err.code}: ${err.message}`;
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

// S17: the history page renders the REAL aggregation output — cohort numbers
// with their denominators, per-agent profiles whose samples can be expanded, the
// formal leaderboard (including the reason a row was NOT ranked) and week
// buckets. The raw JSON stays available for audit, but it is no longer the UI.
function metricValue(value, digits = 3) {
  if (value === null || value === undefined) return "N/A";
  if (typeof value === "number") {
    return Number.isInteger(value) ? String(value) : value.toFixed(digits);
  }
  return String(value);
}

function comparisonLabel(comparison, unknownDimensions = []) {
  if (!comparison) return "unknown";
  const order = [
    ["config_fingerprint", "cfg"],
    ["task_family", "family"],
    ["race_type", "race"],
    ["rule_version", "rule"],
    ["track_version", "track"],
    ["workspace_type", "workspace"],
    ["strategy", "strategy"],
  ];
  return order.map(([key, label]) => {
    const value = comparison[key];
    return value ? `${label}: ${String(value).slice(0, 18)}` : `${label}: unknown`;
  }).join(" · ");
}

function metricCell(text) {
  return el("td", text);
}

function renderMetrics(metrics) {
  const cards = document.getElementById("cohort-cards");
  cards.replaceChildren();
  for (const cohort of metrics.cohorts || []) {
    const card = el("div", undefined, { class: "cohort-card" });
    const quality = cohort.quality || {};
    const counts = cohort.counts || {};
    const coverage = quality.coverage || {};
    card.appendChild(el("h4", `${cohort.cohort}（metric ${cohort.metric_definition_version}）`));
    const list = el("ul");
    const lines = [
      `TP ${metricValue(quality.tp)} / FP ${metricValue(quality.fp)} / FN ${metricValue(quality.fn)}`,
      `Precision ${metricValue(quality.precision)} · Recall ${metricValue(quality.recall)}（仅完整评测给 FN/Recall）`,
      `评测单位 ${metricValue(counts.evaluations)}，其中完整 ${metricValue(counts.completed_evaluations)}`,
      `Run ${metricValue(counts.runs)}（完成 ${metricValue(counts.runs_complete)} / 失败 ${metricValue(counts.failed)} / 未知 ${metricValue(counts.unknown)}）· 尝试 ${metricValue(counts.attempts)}`,
      (counts.evaluations || 0) > 0
        ? `覆盖：oracle ${metricValue(coverage.oracle_points)} 点，已裁定 ${metricValue(coverage.adjudicated_points)}，待核对 ${metricValue(coverage.pending_points)}，已失效 ${metricValue(coverage.invalidated_points)}`
        : "覆盖：本 cohort 尚无评测单位（不借用另一 cohort 的样本）",
      `状态：${cohort.status}${metrics.scoped ? "（本会话仅授权 Run，已按 scope 过滤）" : ""}`,
    ];
    for (const line of lines) list.appendChild(el("li", line));
    card.appendChild(list);
    cards.appendChild(card);
  }

  const profilesBody = document.getElementById("profiles-body");
  profilesBody.replaceChildren();
  let profileCount = 0;
  for (const cohort of metrics.cohorts || []) {
    for (const profile of cohort.profiles || []) {
      profileCount += 1;
      const row = el("tr");
      row.appendChild(metricCell(profile.agent));
      row.appendChild(metricCell(comparisonLabel(profile.comparison)));
      row.appendChild(metricCell(`${profile.evaluations_total}/${profile.evaluable_samples}`));
      row.appendChild(metricCell(metricValue(profile.tp)));
      row.appendChild(metricCell(metricValue(profile.fp)));
      row.appendChild(metricCell(metricValue(profile.fn)));
      row.appendChild(metricCell(metricValue(profile.precision)));
      row.appendChild(metricCell(metricValue(profile.recall)));
      const unique = profile.unique_contribution || {};
      row.appendChild(metricCell(`${metricValue(unique.unique_points)}/${metricValue(unique.denominator)}`));
      const runtime = profile.runtime || {};
      row.appendChild(metricCell(`${metricValue(runtime.attempts)}(${metricValue(runtime.attempts_failed)})`));
      row.appendChild(metricCell(`${metricValue(runtime.duration_seconds)}s / ${metricValue(runtime.tokens)} tok`));
      const cost = runtime.run_cost || {};
      row.appendChild(metricCell(cost.status === "actual"
        ? `${metricValue(cost.usd)} USD（run 级）`
        : `${cost.status || "unknown"}（${metricValue(cost.unknown_runs)} run 未知）`));
      const formal = profile.formal || {};
      const formalReason = (formal.reason || []).join("/") || formal.status || "no_race";
      row.appendChild(metricCell(formal.win_rate === null || formal.win_rate === undefined
        ? `N/A（${formalReason}）`
        : `${metricValue(formal.win_rate)}（${formal.wins}/${formal.decided}）`));
      const samples = profile.samples || [];
      const toggle = el("button", `样本 ${samples.length}`, { type: "button" });
      const toggleCell = el("td");
      toggleCell.appendChild(toggle);
      row.appendChild(toggleCell);
      profilesBody.appendChild(row);

      const detailRow = el("tr");
      detailRow.hidden = true;
      const detailCell = el("td");
      detailCell.colSpan = 14;
      const table = el("table");
      const head = el("tr");
      for (const label of ["Run", "Trial/Attempt", "Case", "状态", "完整", "TP", "FP", "FN", "待核对", "周", "真实性"]) {
        head.appendChild(el("th", label));
      }
      table.appendChild(head);
      const detailBody = el("tbody");
      for (const sample of samples) {
        const sampleRow = el("tr");
        sampleRow.appendChild(metricCell(sample.run_id || "unknown"));
        sampleRow.appendChild(metricCell([sample.trial, sample.attempt_id].filter(Boolean).join(" / ") || "-"));
        sampleRow.appendChild(metricCell(sample.case_id || "unknown"));
        sampleRow.appendChild(metricCell(`${sample.status}（run ${sample.run_state || "unknown"}）`));
        sampleRow.appendChild(metricCell(sample.complete ? "是" : "否"));
        sampleRow.appendChild(metricCell(metricValue(sample.tp)));
        sampleRow.appendChild(metricCell(metricValue(sample.fp)));
        sampleRow.appendChild(metricCell(metricValue(sample.fn)));
        sampleRow.appendChild(metricCell(metricValue(sample.pending_points)));
        sampleRow.appendChild(metricCell(sample.week || "unknown"));
        sampleRow.appendChild(metricCell(sample.synthetic ? "synthetic（测试）" : "真实"));
        detailBody.appendChild(sampleRow);
      }
      if (!samples.length) {
        const empty = el("tr");
        const cell = el("td", "该画像尚无评测样本（只有启动，不算样本）。");
        cell.colSpan = 11;
        empty.appendChild(cell);
        detailBody.appendChild(empty);
      }
      table.appendChild(detailBody);
      detailCell.appendChild(table);
      detailRow.appendChild(detailCell);
      profilesBody.appendChild(detailRow);
      toggle.addEventListener("click", () => { detailRow.hidden = !detailRow.hidden; });
    }
  }
  if (!profileCount) {
    const row = el("tr");
    const cell = el("td", "暂无 Agent 画像：没有任何评测样本。");
    cell.colSpan = 14;
    row.appendChild(cell);
    profilesBody.appendChild(row);
  }

  const leaderboardBody = document.getElementById("leaderboard-body");
  leaderboardBody.replaceChildren();
  let leaderboardCount = 0;
  for (const cohort of metrics.cohorts || []) {
    for (const entry of cohort.leaderboard || []) {
      leaderboardCount += 1;
      const row = el("tr");
      row.appendChild(metricCell(entry.rank === null ? "-" : `#${entry.rank}`));
      row.appendChild(metricCell(entry.agent));
      row.appendChild(metricCell(comparisonLabel(entry.comparison, entry.missing_dimensions)));
      row.appendChild(metricCell(metricValue(entry.precision)));
      row.appendChild(metricCell(metricValue(entry.evaluable_samples)));
      row.appendChild(metricCell(entry.reason || "—"));
      leaderboardBody.appendChild(row);
    }
  }
  if (!leaderboardCount) {
    const row = el("tr");
    const cell = el("td", "暂无可排名样本：没有可比较分组。");
    cell.colSpan = 6;
    row.appendChild(cell);
    leaderboardBody.appendChild(row);
  }

  const trendsBody = document.getElementById("trends-body");
  trendsBody.replaceChildren();
  let trendCount = 0;
  for (const cohort of metrics.cohorts || []) {
    for (const bucket of cohort.trends || []) {
      trendCount += 1;
      const row = el("tr");
      row.appendChild(metricCell(bucket.week));
      row.appendChild(metricCell(comparisonLabel(bucket.comparison, bucket.unknown_dimensions)));
      row.appendChild(metricCell(`${bucket.sample_size}/${bucket.evaluable_samples}`));
      row.appendChild(metricCell(metricValue(bucket.tp)));
      row.appendChild(metricCell(metricValue(bucket.fp)));
      row.appendChild(metricCell(metricValue(bucket.fn)));
      const runtime = bucket.runtime || {};
      row.appendChild(metricCell(`${metricValue(runtime.duration_seconds)}s / ${metricValue(runtime.tokens)} tok`));
      row.appendChild(metricCell(runtime.cost_status === "actual"
        ? "actual"
        : `${runtime.cost_status}（${metricValue(runtime.unknown_cost_runs)} run 未知）`));
      row.appendChild(metricCell((bucket.notes || []).join("；") || "—"));
      trendsBody.appendChild(row);
    }
  }
  if (!trendCount) {
    const row = el("tr");
    const cell = el("td", "暂无趋势桶：需要完整比较键 + 周。");
    cell.colSpan = 9;
    row.appendChild(cell);
    trendsBody.appendChild(row);
  }

  const limitations = document.getElementById("limitations-list");
  limitations.replaceChildren();
  for (const cohort of metrics.cohorts || []) {
    for (const line of cohort.limitations || []) {
      limitations.appendChild(el("li", `[${cohort.cohort}] ${line}`));
    }
  }
  if (!limitations.children.length) limitations.appendChild(el("li", "无额外限制记录。"));

  document.getElementById("metrics-panel").textContent = JSON.stringify(metrics, null, 2);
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

function bytesToBase64(bytes) {
  let binary = "";
  const chunk = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += chunk) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + chunk));
  }
  return btoa(binary);
}

function verificationLabel(pack) {
  if (pack.registration === "builtin") return "内建";
  if (pack.verified === true) return "已校验";
  if (pack.verified === false) return "校验失败";
  return pack.registration === "unregistered" ? "未注册" : "未校验";
}

async function renderPacks(app) {
  app.appendChild(clone("packs-template"));
  const tbody = document.querySelector("#packs-table tbody");
  const status = document.getElementById("pack-import-status");
  const panel = document.getElementById("pack-preview-panel");
  const fileInput = document.getElementById("pack-file");
  const previewButton = document.getElementById("pack-preview");
  const confirmButton = document.getElementById("pack-confirm");
  let pending = null;

  const fail = (err) => {
    status.textContent = `${err.code || "ERROR"}: ${err.message}`;
    status.className = "error";
  };

  async function loadPacks() {
    tbody.replaceChildren();
    try {
      const data = await api("/api/v1/packs");
      for (const pack of data.packs || []) {
        const row = document.createElement("tr");
        for (const cell of [pack.pack_id, pack.version || "-", pack.source || "-",
                            verificationLabel(pack), pack.pack_hash || "-"]) {
          const td = document.createElement("td");
          td.textContent = cell;
          if (cell === "校验失败" && pack.issue) td.title = pack.issue;
          row.appendChild(td);
        }
        const action = document.createElement("td");
        if (pack.verified !== false) {
          const use = el("button", "创建任务");
          use.addEventListener("click", () => {
            sessionStorage.setItem("arena.pending_pack", `${pack.pack_id}@${pack.version}`);
            location.hash = "#/task";
          });
          action.appendChild(use);
        } else {
          action.textContent = pack.issue || "不可用";
        }
        row.appendChild(action);
        tbody.appendChild(row);
      }
      if (!tbody.children.length) {
        const row = document.createElement("tr");
        const td = document.createElement("td");
        td.colSpan = 6;
        td.textContent = "no packs registered";
        row.appendChild(td);
        tbody.appendChild(row);
      }
    } catch (err) {
      const row = document.createElement("tr");
      const td = document.createElement("td");
      td.colSpan = 6;
      td.textContent = `${err.code}: ${err.message}`;
      row.appendChild(td);
      tbody.appendChild(row);
    }
  }

  function renderPreview(preview) {
    document.getElementById("pack-preview-hash").textContent = preview.pack_hash;
    const manifestBody = document.querySelector("#pack-manifest-table tbody");
    manifestBody.replaceChildren();
    for (const entry of preview.manifest || []) {
      const row = document.createElement("tr");
      for (const cell of [entry.path, String(entry.bytes), (entry.sha256 || "").slice(0, 16) + "…"]) {
        const td = document.createElement("td");
        td.textContent = cell;
        row.appendChild(td);
      }
      manifestBody.appendChild(row);
    }
    const permissions = document.getElementById("pack-permissions");
    permissions.replaceChildren();
    const requested = Object.entries(preview.permissions || {});
    if (!requested.length) permissions.appendChild(el("li", "无（network/shell 均未授予）"));
    for (const [key, value] of requested) {
      permissions.appendChild(el("li", `${key}: ${value ? "允许" : "拒绝"}`));
    }
    const warnings = document.getElementById("pack-warnings");
    warnings.replaceChildren();
    if (!(preview.warnings || []).length) warnings.appendChild(el("li", "无"));
    for (const warning of preview.warnings || []) warnings.appendChild(el("li", warning));
    panel.hidden = false;
  }

  fileInput.addEventListener("change", () => {
    pending = null;
    confirmButton.disabled = true;
    panel.hidden = true;
    previewButton.disabled = !fileInput.files.length;
    status.textContent = "";
    status.className = "";
  });

  previewButton.addEventListener("click", async () => {
    const file = fileInput.files[0];
    if (!file) return;
    status.textContent = "预览中…";
    status.className = "";
    try {
      const encoded = bytesToBase64(new Uint8Array(await file.arrayBuffer()));
      const preview = await api("/api/v1/packs", {
        method: "POST",
        body: JSON.stringify({
          mode: "preview",
          pack_bytes_base64: encoded,
          source_ref: String(document.getElementById("pack-source").value || "") || "web-local-file",
          authorization_ref: String(document.getElementById("pack-auth").value || "") || "operator-web-confirm",
        }),
      });
      pending = { encoded, preview };
      renderPreview(preview);
      confirmButton.disabled = false;
      status.textContent = `预览通过：${preview.files} 个文件，${preview.bytes} 字节。确认后才写入。`;
    } catch (err) {
      pending = null;
      panel.hidden = true;
      confirmButton.disabled = true;
      fail(err);
    }
  });

  confirmButton.addEventListener("click", async () => {
    if (!pending) return;
    confirmButton.disabled = true;
    status.textContent = "导入中…";
    status.className = "";
    try {
      const result = await api("/api/v1/packs", {
        method: "POST",
        body: JSON.stringify({
          mode: "confirm",
          confirm_token: pending.preview.confirm_token,
          pack_bytes_base64: pending.encoded,
          idempotency_key: (crypto.randomUUID ? crypto.randomUUID() : String(Date.now())),
        }),
      });
      status.textContent = `已导入 ${result.pack_id}@${result.version}，pack_hash ${result.pack_hash.slice(0, 16)}…`;
      status.className = "success";
      pending = null;
      panel.hidden = true;
      fileInput.value = "";
      previewButton.disabled = true;
      await loadPacks();
    } catch (err) {
      fail(err);
      confirmButton.disabled = true;
      pending = null;
    }
  });

  document.getElementById("packs-load").addEventListener("click", loadPacks);
  await loadPacks();
}
