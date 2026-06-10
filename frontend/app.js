const API_BASE = "/api/v1";

const appState = {
  loading: true,
  error: null,
  data: {
    accounts: [],
    agents: [],
    integrations: [],
    runtime_controls: [],
    outcome_trend: [],
    metrics: {},
    capabilities: {},
  },
};

let activeAccount = 0;
let activeMessageId = null;
let toastTimer = null;

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => {
    const map = {
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    };
    return map[char];
  });
}

function setText(selector, value) {
  const element = $(selector);
  if (element) element.textContent = value;
}

function setHtml(selector, value) {
  const element = $(selector);
  if (element) element.innerHTML = value;
}

function emptyState(message) {
  return `<div class="empty-state">${escapeHtml(message)}</div>`;
}

function account() {
  return appState.data.accounts[activeAccount] || null;
}

function formatDate(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString([], {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatStrength(value) {
  if (!value || value === "none") return "-";
  return value.charAt(0).toUpperCase() + value.slice(1);
}

function formatChannel(value) {
  if (!value) return "No channel";
  return value.charAt(0).toUpperCase() + value.slice(1);
}

function formatStatus(value) {
  if (!value) return "No status";
  return value.replaceAll("_", " ");
}

function formatDuration(ms) {
  if (ms === null || ms === undefined) return "-";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

function formatPercent(value) {
  if (value === null || value === undefined) return "-";
  return `${(value * 100).toFixed(1)}%`;
}

function statusClass(value) {
  return value || "approval";
}

function setView(name) {
  $$(".nav-button").forEach((button) => {
    button.classList.toggle("is-active", button.dataset.view === name);
  });

  $$(".view").forEach((view) => {
    view.classList.toggle("is-active", view.id === `view-${name}`);
  });

  const view = $(`#view-${name}`);
  if (!view) return;
  setText("#pageTitle", view.dataset.title);
  setText("#pageEyebrow", view.dataset.eyebrow);
  setText("#pageSubtitle", view.dataset.subtitle);
}

function setButtonState(id, enabled, title) {
  const button = $(id);
  if (!button) return;
  button.disabled = !enabled;
  button.title = enabled ? "" : title;
}

async function fetchJson(path) {
  const response = await fetch(`${API_BASE}${path}`, { cache: "no-store" });
  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`);
  }
  return response.json();
}

async function loadConsoleState() {
  appState.loading = true;
  appState.error = null;
  renderAll();

  try {
    appState.data = await fetchJson("/console/state");
    activeAccount = Math.min(activeAccount, Math.max(appState.data.accounts.length - 1, 0));
    const messages = account()?.messages || [];
    activeMessageId = messages[0]?.id || null;
    appState.loading = false;
  } catch (error) {
    appState.loading = false;
    appState.error = error.message || "Unable to load console state";
  }

  renderAll();
}

function renderMetrics() {
  const metrics = appState.data.metrics || {};
  setText("#metricIntent", metrics.high_intent ?? 0);
  setText("#metricDraft", formatDuration(metrics.signal_to_draft_ms));
  setText("#metricApproval", metrics.approval_queue ?? 0);
  setText("#metricReply", formatPercent(metrics.reply_rate));
}

function renderDashboard() {
  renderMetrics();
  const item = account();

  if (appState.loading) {
    setText("#dashCompany", "Loading real data");
    setText("#dashScore", "-");
    setText("#dashSignal", "Reading the live API and database.");
    setHtml("#dashDetails", emptyState("Loading records from Postgres."));
    setHtml("#operatorQueue", emptyState("Loading queue."));
    renderTrack("#dashTrack");
    return;
  }

  if (appState.error) {
    setText("#dashCompany", "API unavailable");
    setText("#dashScore", "-");
    setText("#dashSignal", appState.error);
    setHtml("#dashDetails", emptyState("Start FastAPI and confirm /api/v1/console/state is reachable."));
    setHtml("#operatorQueue", emptyState("No real queue can be shown while the API is unavailable."));
    renderTrack("#dashTrack");
    return;
  }

  if (!item) {
    setText("#dashCompany", "No leads or signals yet");
    setText("#dashScore", "-");
    setText("#dashSignal", "Neon has no lead or signal records to display.");
    setHtml("#dashDetails", emptyState("Sync integrations or insert records into leads/signals to populate this workspace."));
    setHtml("#operatorQueue", emptyState("No operator actions are backed by data yet."));
    renderTrack("#dashTrack");
    return;
  }

  setText("#dashCompany", item.company || "Unnamed company");
  setText("#dashScore", formatStrength(item.strength));
  setText("#dashSignal", item.signal || "No buying signal recorded.");
  setHtml(
    "#dashDetails",
    item.details?.length
      ? item.details
          .map(
            (detail) => `
              <div class="detail-item">
                <span>
                  <strong>${escapeHtml(detail.value)}</strong>
                  <small>${escapeHtml(detail.label)}</small>
                </span>
                <span class="tag">stored</span>
              </div>
            `,
          )
          .join("")
      : emptyState("No additional company or profile details are stored for this record."),
  );

  const actionable = appState.data.accounts.filter((lead) =>
    ["approval", "drafting", "running"].includes(lead.status_class),
  );
  setHtml(
    "#operatorQueue",
    actionable.length
      ? actionable
          .map(
            (lead) => `
              <button class="action-item" type="button" data-account-id="${escapeHtml(lead.id)}">
                <span>
                  <strong>${escapeHtml(lead.company || "Unnamed company")}</strong>
                  <small>${escapeHtml(formatStatus(lead.status))}</small>
                </span>
                <span class="status-chip ${escapeHtml(statusClass(lead.status_class))}">
                  ${escapeHtml(formatStrength(lead.strength))}
                </span>
              </button>
            `,
          )
          .join("")
      : emptyState("No lead, message, or sequence currently needs operator attention."),
  );

  $$("#operatorQueue .action-item").forEach((button) => {
    button.addEventListener("click", () => selectAccountById(button.dataset.accountId));
  });

  renderTrack("#dashTrack");
}

function latestRunForAgent(item, agentName) {
  return (item?.agent_runs || []).find((run) => run.agent_name === agentName) || null;
}

function renderTrack(target) {
  const agents = appState.data.agents || [];
  const item = account();
  if (!agents.length) {
    setHtml(target, emptyState("No pipeline steps are exposed by the backend."));
    return;
  }

  setHtml(
    target,
    agents
      .slice(0, 10)
      .map((agent) => {
        const run = latestRunForAgent(item, agent.name);
        const state = run?.status === "completed" ? "is-done" : run?.status === "running" ? "is-active" : "";
        return `
          <div class="track-node ${state}">
            <strong>${escapeHtml(agent.label)}</strong>
            <span>${escapeHtml(run?.status || "Not run")}</span>
          </div>
        `;
      })
      .join(""),
  );
}

function renderSignals() {
  const query = ($("#globalSearch")?.value || "").trim().toLowerCase();
  const filter = $("#signalFilter")?.value || "all";
  const visible = (appState.data.accounts || []).filter((lead) => {
    const searchText = [
      lead.company,
      lead.person,
      lead.role,
      lead.email,
      lead.signal,
      lead.source,
      lead.domain,
    ]
      .join(" ")
      .toLowerCase();
    const matchQuery = searchText.includes(query);
    const matchFilter =
      filter === "all" ||
      (filter === "high" && lead.strength === "high") ||
      (filter === "review" && lead.status_class === "approval") ||
      (filter === "whatsapp" && lead.channel === "whatsapp");
    return matchQuery && matchFilter;
  });

  if (appState.loading) {
    setHtml("#signalList", emptyState("Loading signals from the API."));
    return;
  }

  if (appState.error) {
    setHtml("#signalList", emptyState("Signals cannot load until the API is reachable."));
    return;
  }

  setHtml(
    "#signalList",
    visible.length
      ? visible
          .map((lead) => {
            const index = appState.data.accounts.indexOf(lead);
            return `
              <button class="signal-card ${index === activeAccount ? "is-active" : ""}" type="button" data-index="${index}">
                <div class="signal-card-top">
                  <strong>${escapeHtml(lead.company || "Unnamed company")}</strong>
                  <span class="score-badge">${escapeHtml(formatStrength(lead.strength))}</span>
                </div>
                <p>${escapeHtml(lead.signal || "No signal summary stored.")}</p>
                <div class="signal-card-bottom">
                  <span class="tag">${escapeHtml(lead.source || lead.kind || "record")}</span>
                  <span class="status-chip ${escapeHtml(statusClass(lead.status_class))}">
                    ${escapeHtml(formatStatus(lead.status))}
                  </span>
                </div>
              </button>
            `;
          })
          .join("")
      : emptyState("No matching real records found."),
  );

  $$(".signal-card").forEach((button) => {
    button.addEventListener("click", () => {
      activeAccount = Number(button.dataset.index);
      activeMessageId = account()?.messages?.[0]?.id || null;
      renderAll();
      showToast(`${account()?.company || "Record"} selected`);
    });
  });
}

function renderSignalDetail() {
  const item = account();
  if (!item) {
    setText("#signalCompany", "No signal selected");
    setText("#signalScore", "-");
    setText("#signalSummary", "No lead or signal records exist in the database.");
    setHtml("#evidenceGrid", emptyState("Evidence will appear when Signal rows are present."));
    return;
  }

  setText("#signalCompany", item.company || "Unnamed company");
  setText("#signalScore", formatStrength(item.strength));
  setText("#signalSummary", item.signal || "No signal summary stored.");
  setHtml(
    "#evidenceGrid",
    item.evidence?.length
      ? item.evidence
          .map(
            (evidence) => `
              <div class="evidence-card">
                <span>
                  <strong>${escapeHtml(evidence.label)}</strong>
                  <small>${escapeHtml(evidence.value)}</small>
                </span>
              </div>
            `,
          )
          .join("")
      : emptyState("No evidence fields are stored for this record."),
  );
}

function renderAgents() {
  const item = account();
  setText("#traceId", item?.trace || "No agent run selected");

  const agents = appState.data.agents || [];
  if (!agents.length) {
    setHtml("#agentBoard", emptyState("No agent pipeline metadata is available."));
  } else {
    setHtml(
      "#agentBoard",
      agents
        .map((agent) => {
          const run = latestRunForAgent(item, agent.name);
          const state = run?.status === "completed" ? "is-done" : run?.status === "running" ? "is-active" : "";
          const detail = run?.error || run?.status || "No run recorded";
          return `
            <div class="agent-card ${state}">
              <strong>${escapeHtml(agent.label)}</strong>
              <span>${escapeHtml(detail)}</span>
            </div>
          `;
        })
        .join(""),
    );
  }

  const runs = item?.agent_runs?.length ? item.agent_runs : appState.data.recent_agent_runs || [];
  setHtml(
    "#runLog",
    runs.length
      ? runs
          .map(
            (run) => `
              <div class="log-line">
                <span>${escapeHtml(formatDate(run.created_at))}</span>
                ${escapeHtml(run.agent_name)} - ${escapeHtml(run.status)}
              </div>
            `,
          )
          .join("")
      : emptyState("No AgentRun rows are stored yet."),
  );
}

function activeMessage(item) {
  const messages = item?.messages || [];
  if (!messages.length) return null;
  return messages.find((message) => message.id === activeMessageId) || messages[0];
}

function renderOutreach() {
  const item = account();
  const messages = item?.messages || [];
  const message = activeMessage(item);

  setText(
    "#outreachPerson",
    item
      ? [item.person, item.role].filter(Boolean).join(", ") || item.company || "No contact stored"
      : "No message selected",
  );

  if (!messages.length) {
    setHtml("#variantTabs", "");
    $("#subjectInput").value = "";
    $("#messageInput").value = "";
    $("#subjectInput").readOnly = true;
    $("#messageInput").readOnly = true;
    setText("#qualityScore", "-");
    $("#qualityFill").style.width = "0%";
    setButtonState("#rewriteDraft", false, "No real message draft is stored for this account.");
    setButtonState("#approveDraft", false, "Message approval needs a real send/approval backend endpoint.");
    renderSequence();
    return;
  }

  if (!activeMessageId) activeMessageId = messages[0].id;
  setHtml(
    "#variantTabs",
    messages
      .map((itemMessage, index) => {
        const label = itemMessage.variant || itemMessage.status || `Message ${index + 1}`;
        return `
          <button class="${itemMessage.id === message.id ? "is-active" : ""}" type="button" data-message-id="${escapeHtml(itemMessage.id)}">
            ${escapeHtml(label)}
          </button>
        `;
      })
      .join(""),
  );
  $$("#variantTabs button").forEach((button) => {
    button.addEventListener("click", () => {
      activeMessageId = button.dataset.messageId;
      renderOutreach();
    });
  });

  $("#subjectInput").value = message.subject || "";
  $("#messageInput").value = message.body || "";
  $("#subjectInput").readOnly = true;
  $("#messageInput").readOnly = true;
  setText("#qualityScore", "-");
  $("#qualityFill").style.width = "0%";
  setButtonState("#rewriteDraft", false, "Draft rewriting is not connected to a real backend action yet.");
  setButtonState("#approveDraft", false, "Approval is disabled until a real send/approval backend action exists.");
  renderSequence();
}

function renderSequence() {
  const item = account();
  const sequences = item?.sequences || [];
  setHtml(
    "#sequenceList",
    sequences.length
      ? sequences
          .map(
            (sequence) => `
              <div class="sequence-item">
                <span>
                  <strong>Step ${escapeHtml(sequence.current_step)}</strong>
                  <small>${escapeHtml(sequence.next_action_at ? formatDate(sequence.next_action_at) : "No next action scheduled")}</small>
                </span>
                <span class="status-chip ${escapeHtml(statusClass(sequence.status))}">
                  ${escapeHtml(formatStatus(sequence.status))}
                </span>
              </div>
            `,
          )
          .join("")
      : emptyState("No OutreachSequence rows are stored for this account."),
  );

  setButtonState(
    "#addStep",
    Boolean(appState.data.capabilities?.sequence_editing),
    "Sequence editing is not connected to a real backend action yet.",
  );
}

function renderMemory() {
  const item = account();
  setText("#memoryCompany", item?.company || "No profile selected");
  setHtml(
    "#memoryList",
    item?.memory?.length
      ? item.memory
          .map(
            (memory) => `
              <div class="memory-item">
                <span>
                  <strong>${escapeHtml(memory.label)}</strong>
                  <small>${escapeHtml(memory.value)}</small>
                </span>
              </div>
            `,
          )
          .join("")
      : emptyState("No LeadProfile memory, tech stack, persona, or pain-signal data is stored yet."),
  );

  const trend = appState.data.outcome_trend || [];
  const maxValue = Math.max(0, ...trend.map((point) => point.sent || point.replied || 0));
  setHtml(
    "#outcomeChart",
    trend.length && maxValue
      ? trend
          .map((point) => {
            const height = Math.max(8, Math.round(((point.replied || point.sent) / maxValue) * 100));
            return `
              <span
                class="chart-bar"
                style="--height:${height}%"
                title="${escapeHtml(point.date)}: ${escapeHtml(point.replied)} replies / ${escapeHtml(point.sent)} sent"
              ></span>
            `;
          })
          .join("")
      : emptyState("No sent or replied messages exist for the outcome trend."),
  );
}

function renderSettings() {
  const integrations = appState.data.integrations || [];
  setHtml(
    "#integrationList",
    integrations.length
      ? integrations
          .map(
            (integration) => `
              <label class="switch-row">
                <span>
                  <strong>${escapeHtml(integration.name)}</strong>
                  <small>${escapeHtml(integration.description)}</small>
                </span>
                <span class="status-chip ${integration.connected ? "sent" : "drafting"}">
                  ${integration.connected ? "configured" : "missing env"}
                </span>
              </label>
            `,
          )
          .join("")
      : emptyState("No integration configuration is exposed by the backend."),
  );

  const controls = appState.data.runtime_controls || [];
  const settingsPanels = $$(".settings-list");
  const runtimeList = settingsPanels[1];
  if (!runtimeList) return;
  runtimeList.innerHTML = controls.length
    ? controls
        .map((control) => {
          const configuredValue = control.value !== null && control.value !== undefined;
          return `
            <label class="switch-row">
              <span>
                <strong>${escapeHtml(control.name)}</strong>
                <small>${escapeHtml(configuredValue ? control.description : `${control.env} is not set`)}</small>
              </span>
              <input type="checkbox" disabled ${control.value ? "checked" : ""} />
            </label>
          `;
        })
        .join("")
    : emptyState("No runtime controls are configured.");
}

function selectAccountById(id) {
  const index = appState.data.accounts.findIndex((lead) => lead.id === id);
  if (index >= 0) {
    activeAccount = index;
    activeMessageId = account()?.messages?.[0]?.id || null;
    renderAll();
    setView("signals");
  }
}

function showToast(message) {
  const toast = $("#toast");
  if (!toast) return;
  window.clearTimeout(toastTimer);
  toast.textContent = message;
  toast.classList.add("is-visible");
  toastTimer = window.setTimeout(() => toast.classList.remove("is-visible"), 2200);
}

async function checkApi() {
  const endpoints = ["/health", "/healthz"];
  for (const endpoint of endpoints) {
    try {
      const response = await fetch(endpoint, { cache: "no-store" });
      if (!response.ok) continue;
      $(".sidebar-status")?.classList.add("is-live");
      setText("#apiStatus", "API live");
      return;
    } catch {
      // Try the next health endpoint.
    }
  }

  $(".sidebar-status")?.classList.remove("is-live");
  setText("#apiStatus", "API offline");
}

function wireEvents() {
  $$(".nav-button").forEach((button) => {
    button.addEventListener("click", () => setView(button.dataset.view));
  });

  $("#globalSearch")?.addEventListener("input", renderSignals);
  $("#signalFilter")?.addEventListener("change", renderSignals);

  $("#runPipeline")?.addEventListener("click", () => {
    showToast("Pipeline actions are not connected to a real backend runner yet.");
  });
  $("#pauseRun")?.addEventListener("click", () => {
    showToast("Pause is unavailable because no real pipeline run is active.");
  });
  $("#stepAgent")?.addEventListener("click", () => {
    showToast("Step is unavailable because no real agent-run endpoint is connected.");
  });
  $("#resetAgents")?.addEventListener("click", () => {
    showToast("Reset is unavailable because agent runs are database records.");
  });
  $("#sendToAgents")?.addEventListener("click", () => {
    showToast("Sending to agents needs a real pipeline endpoint before it can run.");
  });
  $("#markReview")?.addEventListener("click", () => {
    showToast("Review status changes need a real persistence endpoint before they can save.");
  });
  $("#rewriteDraft")?.addEventListener("click", () => {
    showToast("Rewrite needs a real message-writing endpoint before it can save.");
  });
  $("#approveDraft")?.addEventListener("click", () => {
    showToast("Approval needs a real send/approval endpoint before it can save.");
  });
  $("#addStep")?.addEventListener("click", () => {
    showToast("Sequence editing needs a real persistence endpoint before it can save.");
  });
}

function updateActionAvailability() {
  const pipelineActions = Boolean(appState.data.capabilities?.pipeline_actions);
  setButtonState("#runPipeline", pipelineActions, "Pipeline actions are not connected to a real backend runner yet.");
  setButtonState("#pauseRun", pipelineActions, "No real pipeline run is active.");
  setButtonState("#stepAgent", pipelineActions, "Agent stepping is not connected to a real backend endpoint yet.");
  setButtonState("#resetAgents", pipelineActions, "Agent reset is not connected to a real backend endpoint yet.");
  setButtonState("#sendToAgents", pipelineActions, "Sending to agents needs a real pipeline endpoint.");
  setButtonState("#markReview", false, "Review status changes need a real persistence endpoint.");
}

function renderAll() {
  renderDashboard();
  renderSignals();
  renderSignalDetail();
  renderAgents();
  renderOutreach();
  renderMemory();
  renderSettings();
  updateActionAvailability();
}

wireEvents();
checkApi();
loadConsoleState();
