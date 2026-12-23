const SECTION_STORAGE_KEY = "proscout_section";
const INTEGRATIONS_STORAGE_KEY = "proscout_integrations";
const DEFAULT_INTEGRATIONS = {
  gmail: false,
  hubspot: false,
  notion: false,
  slack: false,
  whatsapp: false,
  apollo: false,
};
const API_BASE = "/api/v1";

const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));
let toastTimer = null;

function capitalize(value) {
  if (!value) return "";
  return value.charAt(0).toUpperCase() + value.slice(1);
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => {
    const replacements = {
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    };
    return replacements[char];
  });
}

function availableSections() {
  return $$(".section").map((section) => section.id.replace("section-", ""));
}

function setSection(name) {
  const sections = availableSections();
  const sectionName = sections.includes(name) ? name : "dashboard";
  const title = capitalize(sectionName);

  $$(".section").forEach((section) => {
    section.classList.toggle("is-active", section.id === `section-${sectionName}`);
  });

  $$("[data-section]").forEach((link) => {
    link.classList.toggle("is-active", link.dataset.section === sectionName);
  });

  const pageTitle = $("#pageTitle");
  const breadcrumb = $("#breadcrumb");
  if (pageTitle) pageTitle.textContent = title;
  if (breadcrumb) breadcrumb.textContent = `Proscout / ${title}`;

  localStorage.setItem(SECTION_STORAGE_KEY, sectionName);

  if (sectionName === "campaigns") {
    Campaigns.init();
  }
  if (sectionName === "leads") {
    Leads.init();
  }
  if (sectionName === "guide" && typeof GuidePage !== "undefined") {
    GuidePage.load();
  }
  if (sectionName === "agents") {
    AgentsDashboard.start();
    PipelineRuns.start();
  } else {
    AgentsDashboard.stop();
    PipelineRuns.stop();
  }
  if (sectionName === "dashboard") {
    Dashboard.load();
  }
  if (sectionName === "analytics") {
    Analytics.load();
  }
  if (sectionName === "messages") {
    MessagesPage.load();
  }
  if (sectionName === "signals") {
    Signals.load();
  }
  if (sectionName === "insights") {
    Insights.load();
  }
  if (sectionName === "evaluation") {
    EvalUI.load();
  } else if (typeof EvalUI !== "undefined") {
    EvalUI.stopPolling();
  }
  if (sectionName === "settings") {
    EmailState.load();
  }
}

function setApiStatus(state, text) {
  const apiStatus = $("#apiStatus");
  if (!apiStatus) return;
  apiStatus.innerHTML = `<span class="status-dot ${state}"></span>${text}`;
}

async function checkApiHealth() {
  const controller = new AbortController();
  const timeout = window.setTimeout(() => controller.abort(), 4000);

  try {
    const response = await fetch("/healthz", {
      cache: "no-store",
      signal: controller.signal,
    });
    if (!response.ok) throw new Error("API health check failed");
    setApiStatus("connected", "API Connected");
  } catch {
    setApiStatus("offline", "API Offline");
  } finally {
    window.clearTimeout(timeout);
  }
}

function showToast(message, action = null, opts = {}) {
  const toast = $("#toast");
  if (!toast) return;
  window.clearTimeout(toastTimer);
  toast.innerHTML = "";
  toast.classList.toggle("is-error", Boolean(opts.error));
  const text = document.createElement("span");
  text.textContent = message;
  toast.appendChild(text);

  const duration = action ? 6000 : 2800;
  if (action && typeof action.onClick === "function") {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "toast-action";
    button.textContent = action.label;
    button.addEventListener("click", () => {
      toast.classList.remove("is-visible");
      action.onClick();
    });
    toast.appendChild(button);
  }

  toast.classList.add("is-visible");
  toastTimer = window.setTimeout(() => toast.classList.remove("is-visible"), duration);
}

function wait(ms) {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

async function getClerkContext() {
  const startedAt = Date.now();
  while (!window.Clerk && Date.now() - startedAt < 6000) {
    await wait(100);
  }
  await window.Clerk?.load?.();
  const user = window.Clerk?.user;
  return {
    id: user?.id || "",
    email: user?.primaryEmailAddress?.emailAddress || user?.emailAddresses?.[0]?.emailAddress || "",
    name: user?.fullName || [user?.firstName, user?.lastName].filter(Boolean).join(" "),
  };
}

async function apiFetch(path, options = {}) {
  const clerk = await getClerkContext();
  const headers = {
    "Content-Type": "application/json",
    "clerk-id": clerk.id,
    "clerk-email": clerk.email,
    "clerk-name": clerk.name,
    ...(options.headers || {}),
  };

  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  });

  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const error = await response.json();
      detail = error.detail || detail;
    } catch {
      // Keep the HTTP status fallback.
    }
    throw new Error(detail);
  }

  if (response.status === 204) return null;
  return response.json();
}

function readIntegrationState() {
  try {
    const stored = JSON.parse(localStorage.getItem(INTEGRATIONS_STORAGE_KEY) || "{}");
    return { ...DEFAULT_INTEGRATIONS, ...stored };
  } catch {
    return { ...DEFAULT_INTEGRATIONS };
  }
}

function writeIntegrationState(state) {
  localStorage.setItem(INTEGRATIONS_STORAGE_KEY, JSON.stringify(state));
}

function updateChecklist() {
  const state = readIntegrationState();
  const names = Object.keys(DEFAULT_INTEGRATIONS);
  const connected = names.filter((name) => state[name]).length;
  const progress = names.length ? (connected / names.length) * 100 : 0;

  names.forEach((name) => {
    const item = document.querySelector(`[data-integration="${name}"]`);
    if (!item) return;
    const badge = item.querySelector("em");
    item.classList.toggle("is-connected", Boolean(state[name]));
    if (badge) badge.textContent = state[name] ? "Connected" : "Not connected";
  });

  const text = $("#integrationProgressText");
  const fill = $("#integrationProgressFill");
  if (text) text.textContent = `${connected} / ${names.length} connected`;
  if (fill) fill.style.width = `${progress}%`;
}

window.markIntegrationConnected = function markIntegrationConnected(name) {
  const state = readIntegrationState();
  if (!(name in DEFAULT_INTEGRATIONS)) return;
  state[name] = true;
  writeIntegrationState(state);
  updateChecklist();
};

// Set a checklist item from the server's truth (connected or not); markIntegrationConnected only ever turns one on.
window.setIntegrationConnected = function setIntegrationConnected(name, connected) {
  const state = readIntegrationState();
  if (!(name in DEFAULT_INTEGRATIONS)) return;
  state[name] = Boolean(connected);
  writeIntegrationState(state);
  updateChecklist();
};

function setSettingsPanel(name) {
  $$(".settings-link").forEach((link) => {
    link.classList.toggle("is-active", link.dataset.settingsPanel === name);
  });

  $$(".settings-panel").forEach((panel) => {
    panel.classList.toggle("is-active", panel.id === `settings-${name}`);
  });
}

function truncate(value, length = 60) {
  if (!value) return "";
  return value.length > length ? `${value.slice(0, length - 1)}...` : value;
}

function formatDate(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

function iconSvg(name) {
  const icons = {
    eye: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2.5 12s3.5-6 9.5-6 9.5 6 9.5 6-3.5 6-9.5 6-9.5-6-9.5-6z" /><path d="M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z" /></svg>',
    edit: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h4l10.5-10.5a2.1 2.1 0 0 0-3-3L5 17zM14 8l2 2" /></svg>',
    delete:
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 7h14M10 11v6M14 11v6M8 7l1-3h6l1 3M7 7l1 13h8l1-13" /></svg>',
    external:
      '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 8h8v8M11 5h8v8M5 11v8h8" /></svg>',
  };
  return icons[name] || "";
}

function normalizeCampaignStatus(status) {
  if (status === "new_setting_up") return "draft";
  return status || "draft";
}

function statusPill(status) {
  const normalized = normalizeCampaignStatus(status);
  const labels = {
    draft: "Setting Up",
    ready: "Ready",
    active: "Active",
    paused: "Paused",
    completed: "Completed",
  };
  const className = String(normalized).toLowerCase().replace(/[^a-z0-9_-]/g, "-");
  return `<span class="campaign-status ${className}">${escapeHtml(labels[normalized] || normalized)}</span>`;
}

function statusHint(status) {
  const normalized = normalizeCampaignStatus(status);
  const hints = {
    draft: "Add leads to get started →",
    ready: "Ready to research and write outreach →",
    active: "Outreach sequences running",
    paused: "Resume to continue sending",
    completed: "Campaign finished",
  };
  const hint = hints[normalized] || "";
  if (!hint) return "";
  if (["draft", "ready"].includes(normalized)) {
    return `<button class="campaign-status-hint is-clickable" type="button" data-status-target="leads">${escapeHtml(hint)}</button>`;
  }
  return `<span class="campaign-status-hint">${escapeHtml(hint)}</span>`;
}

function campaignStatusHint(status) {
  const normalized = normalizeCampaignStatus(status);
  const hints = {
    draft: "Add leads to get started \u2192",
    ready: "Ready to research and write outreach \u2192",
    active: "Outreach sequences running",
    paused: "Resume to continue sending",
    completed: "Campaign finished",
  };
  const hint = hints[normalized] || "";
  if (!hint) return "";
  if (["draft", "ready"].includes(normalized)) {
    const openAdd = normalized === "draft" ? ' data-open-add="true"' : "";
    return `<button class="campaign-status-hint is-clickable" type="button" data-status-target="leads"${openAdd}>${escapeHtml(hint)}</button>`;
  }
  return `<span class="campaign-status-hint">${escapeHtml(hint)}</span>`;
}

function statusBlock(campaign) {
  const status = campaign.display_status || campaign.status;
  return `
    <div class="campaign-status-cell">
      ${statusPill(status)}
      ${campaignStatusHint(status)}
    </div>
  `;
}

// Agents page cards (Feature 20): Idle/Running badge, last run and 24h stats, polled while the page is open.
const AgentsDashboard = {
  timer: null,
  POLL_MS: 10000,

  start() {
    this.stop();
    this.refresh();
    this.timer = window.setInterval(() => this.refresh(), this.POLL_MS);
  },

  stop() {
    if (this.timer) window.clearInterval(this.timer);
    this.timer = null;
  },

  async refresh() {
    let data;
    try {
      data = await apiFetch("/analytics/agent-status", { method: "GET" });
    } catch {
      return;
    }
    Object.values(data.agents || {}).forEach((agent) => {
      const card = document.querySelector(`[data-agent-card="${agent.agent}"]`);
      if (!card) return;
      const badge = card.querySelector("[data-agent-badge]");
      if (badge) {
        badge.textContent = agent.running ? "Running" : "Idle";
        badge.classList.toggle("is-running", agent.running);
      }
      const last = card.querySelector("[data-agent-last-run]");
      if (last) last.innerHTML = `<b>Last run:</b> ${agent.last_run ? escapeHtml(Leads.timeAgo(agent.last_run)) : "Never"}`;
      const stats = card.querySelector("[data-agent-stats]");
      if (stats) {
        const ok = agent.success_24h.rate == null ? "" : `, ${Math.round(agent.success_24h.rate * 100)}% ok`;
        stats.textContent = `24h: ${plural(agent.runs_24h, "run")}${ok}`;
      }
    });
  },
};

const Campaigns = {
  items: [],
  editing: null,
  pendingDeleteId: null,
  initialized: false,
  loaded: false,

  async load() {
    this.showSkeleton();
    try {
      this.items = await apiFetch("/campaigns", { method: "GET" });
      this.loaded = true;
      this.render();
    } catch (error) {
      this.items = [];
      this.loaded = false;
      this.render();
      showToast(`Failed to load campaigns: ${error.message}`);
    }
  },

  showSkeleton() {
    $("#campaignSkeleton")?.removeAttribute("hidden");
    $("#campaignEmpty")?.setAttribute("hidden", "");
    $("#campaignTableWrap")?.setAttribute("hidden", "");
  },

  render() {
    $("#campaignSkeleton")?.setAttribute("hidden", "");
    const empty = $("#campaignEmpty");
    const table = $("#campaignTableWrap");
    const body = $("#campaignTableBody");

    if (!this.items.length) {
      empty?.removeAttribute("hidden");
      table?.setAttribute("hidden", "");
      if (body) body.innerHTML = "";
      return;
    }

    empty?.setAttribute("hidden", "");
    table?.removeAttribute("hidden");
    if (!body) return;

    body.innerHTML = this.items
      .map(
        (campaign) => `
          <tr>
            <td>
              <strong>${escapeHtml(campaign.name)}</strong>
              <small>${escapeHtml(truncate(campaign.description || ""))}</small>
            </td>
            <td>${statusBlock(campaign)}</td>
            <td><b>${escapeHtml(campaign.lead_count)}</b><small>${campaign.lead_count === 1 ? "lead" : "leads"}</small></td>
            <td><b>${escapeHtml(campaign.message_count)}</b><small>${campaign.message_count === 1 ? "message" : "messages"}</small></td>
            <td><time datetime="${escapeHtml(campaign.created_at)}">${escapeHtml(formatDate(campaign.created_at))}</time></td>
            <td>
              <div class="campaign-actions">
                <button class="icon-button" type="button" data-action="edit" data-id="${escapeHtml(campaign.id)}" aria-label="Edit ${escapeHtml(campaign.name)}">${iconSvg("edit")}</button>
                <button class="icon-button delete" type="button" data-action="delete" data-id="${escapeHtml(campaign.id)}" aria-label="Delete ${escapeHtml(campaign.name)}">${iconSvg("delete")}</button>
              </div>
            </td>
          </tr>
        `,
      )
      .join("");

    body.querySelectorAll("[data-action='edit']").forEach((button) => {
      button.addEventListener("click", () => {
        const campaign = this.items.find((item) => item.id === button.dataset.id);
        if (campaign) this.openEditModal(campaign);
      });
    });

    body.querySelectorAll("[data-action='delete']").forEach((button) => {
      button.addEventListener("click", () => this.openDeleteModal(button.dataset.id));
    });

    body.querySelectorAll("[data-status-target='leads']").forEach((button) => {
      button.addEventListener("click", () => {
        setSection("leads");
        if (button.dataset.openAdd === "true") {
          window.setTimeout(() => Leads.openAddModal(), 0);
        }
      });
    });
  },

  clearErrors() {
    $("#campaignNameError").textContent = "";
    $("#campaignIcpError").textContent = "";
  },

  openNewModal() {
    this.editing = null;
    $("#campaignModalTitle").textContent = "New Campaign";
    $("#campaignForm")?.setAttribute("hidden", "");
    $("#campaignWizard")?.removeAttribute("hidden");
    this.resetWizard();
    this.showModal("#campaignModal");
    $("#wizName")?.focus();
  },

  openEditModal(campaign) {
    this.editing = campaign;
    this.clearErrors();
    $("#campaignWizard")?.setAttribute("hidden", "");
    $("#campaignForm")?.removeAttribute("hidden");
    $("#campaignModalTitle").textContent = "Edit Campaign";
    $("#campaignName").value = campaign.name || "";
    $("#campaignDesc").value = campaign.description || "";
    $("#campaignIcp").value = campaign.icp_description || "";
    $("#campaignStatus").value = campaign.status || "draft";
    $("#campaignStatusField").removeAttribute("hidden");
    CampaignPlaybookField.open(campaign);
    this.setSaveLoading(false);
    this.showModal("#campaignModal");
    $("#campaignName").focus();
  },

  // --- 3-step ICP wizard (create mode) ---

  wizard: {
    step: 1,
    path: null,
    domains: [],
    options: [],
    selectedOption: null,
    cycleTimer: null,
  },

  resetWizard() {
    this.stopCycling();
    this.wizard = { step: 1, path: null, domains: [], options: [], selectedOption: null, cycleTimer: null };
    $("#wizName").value = "";
    $("#wizDesc").value = "";
    $("#wizNameError").textContent = "";
    $("#domainInput").value = "";
    $("#domainError").textContent = "";
    $("#guidedIndustry").value = "";
    $("#guidedSize").value = "";
    $("#guidedRegion").value = "";
    $("#guidedJobTitle").value = "";
    $("#guidedProblem").value = "";
    $("#guidedError").textContent = "";
    $("#productDescription").value = "";
    $("#aiError").textContent = "";
    $("#generatedIcp").value = "";
    $("#selectedIcp").value = "";
    $("#icpOptionCards").innerHTML = "";
    $("#icpOptionEditWrap").setAttribute("hidden", "");
    $$("#icpOptionGrid .icp-option-card").forEach((card) => {
      card.classList.remove("is-selected");
      card.setAttribute("aria-checked", "false");
    });
    this.renderDomainPills();
    this.updateNext1();
    this.goToStep(1);
  },

  selectPath(path) {
    this.wizard.path = path;
    $$("#icpOptionGrid .icp-option-card").forEach((card) => {
      const selected = card.dataset.path === path;
      card.classList.toggle("is-selected", selected);
      card.setAttribute("aria-checked", selected ? "true" : "false");
    });
    this.updateNext1();
  },

  updateNext1() {
    const ready = Boolean($("#wizName").value.trim()) && Boolean(this.wizard.path);
    const next = $("#wizNext1");
    if (next) next.disabled = !ready;
  },

  goToStep(step) {
    this.wizard.step = step;
    [1, 2, 3].forEach((n) => {
      const el = $(`#wizardStep${n}`);
      if (!el) return;
      el.toggleAttribute("hidden", n !== step);
      el.classList.toggle("is-active", n === step);
    });

    const progress = $("#wizardProgress");
    if (progress) progress.toggleAttribute("hidden", step === 1);
    $$(".wizard-dot").forEach((dot) => {
      dot.classList.toggle("is-active", Number(dot.dataset.dot) === step);
    });
    const label = $("#wizardStepLabel");
    if (label) label.textContent = `Step ${step} of 3`;
  },

  enterStep2() {
    const path = this.wizard.path;
    $("#wizPathSamples").toggleAttribute("hidden", path !== "samples");
    $("#wizPathGuided").toggleAttribute("hidden", path !== "guided");
    $("#wizPathAi").toggleAttribute("hidden", path !== "ai");
    $("#wizardLoading").setAttribute("hidden", "");

    const generate = $("#wizGenerate");
    const labels = {
      samples: "Analyze These Companies →",
      guided: "Generate ICP →",
      ai: "Suggest My ICP →",
    };
    if (generate) {
      generate.disabled = false;
      generate.textContent = labels[path] || "Continue →";
    }
    this.goToStep(2);
    if (path === "samples") $("#domainInput")?.focus();
    if (path === "ai") $("#productDescription")?.focus();
  },

  // domain tag input (path A)
  addDomain(raw) {
    const value = String(raw || "").trim().toLowerCase()
      .replace(/^https?:\/\//, "")
      .replace(/^www\./, "")
      .replace(/\/.*$/, "")
      .replace(/,$/, "");
    const error = $("#domainError");
    if (error) error.textContent = "";
    if (!value) return;
    if (!/^[^\s]+\.[^\s]+$/.test(value)) {
      if (error) error.textContent = `"${value}" is not a valid domain.`;
      return;
    }
    if (this.wizard.domains.includes(value)) return;
    this.wizard.domains.push(value);
    this.renderDomainPills();
  },

  removeDomain(value) {
    this.wizard.domains = this.wizard.domains.filter((domain) => domain !== value);
    this.renderDomainPills();
  },

  renderDomainPills() {
    const container = $("#domainPills");
    if (!container) return;
    container.innerHTML = this.wizard.domains
      .map(
        (domain) =>
          `<span class="tag-pill">${escapeHtml(domain)}<button type="button" data-domain="${escapeHtml(domain)}" aria-label="Remove ${escapeHtml(domain)}">&times;</button></span>`,
      )
      .join("");
    container.querySelectorAll("button[data-domain]").forEach((button) => {
      button.addEventListener("click", () => this.removeDomain(button.dataset.domain));
    });
  },

  startCycling(messages) {
    this.stopCycling();
    let index = 0;
    const msg = $("#wizardLoadingMsg");
    if (msg) msg.textContent = messages[0] || "Working...";
    this.wizard.cycleTimer = window.setInterval(() => {
      index = (index + 1) % messages.length;
      if (msg) msg.textContent = messages[index];
    }, 1500);
  },

  stopCycling() {
    if (this.wizard?.cycleTimer) {
      window.clearInterval(this.wizard.cycleTimer);
      this.wizard.cycleTimer = null;
    }
  },

  setStep2Loading(isLoading, messages) {
    const generate = $("#wizGenerate");
    const back = $("#wizBack2");
    const loading = $("#wizardLoading");
    $("#wizPathSamples").toggleAttribute("hidden", isLoading || this.wizard.path !== "samples");
    $("#wizPathGuided").toggleAttribute("hidden", isLoading || this.wizard.path !== "guided");
    $("#wizPathAi").toggleAttribute("hidden", isLoading || this.wizard.path !== "ai");
    if (loading) loading.toggleAttribute("hidden", !isLoading);
    if (generate) generate.disabled = isLoading;
    if (back) back.disabled = isLoading;
    if (isLoading) {
      this.startCycling(messages);
    } else {
      this.stopCycling();
    }
  },

  async runStep2() {
    const path = this.wizard.path;
    if (path === "samples") return this.runAnalyzeSamples();
    if (path === "guided") return this.runGenerateIcp();
    if (path === "ai") return this.runSuggestIcp();
  },

  async runAnalyzeSamples() {
    const error = $("#domainError");
    if (error) error.textContent = "";
    const pending = $("#domainInput").value.trim();
    if (pending) this.addDomain(pending);
    $("#domainInput").value = "";
    if (this.wizard.domains.length < 2) {
      if (error) error.textContent = "Add at least 2 domains to continue.";
      return;
    }

    const messages = [
      ...this.wizard.domains.slice(0, 6).map((domain) => `Researching ${domain}...`),
      "Finding common patterns...",
      "Generating your ICP...",
    ];
    this.setStep2Loading(true, messages);
    try {
      const data = await apiFetch("/campaigns/analyze-samples", {
        method: "POST",
        body: JSON.stringify({ domains: this.wizard.domains }),
      });
      this.showSingleReview(data.icp_description);
      if (data.suggested_campaign_name && !$("#wizName").value.trim()) {
        $("#wizName").value = data.suggested_campaign_name;
      }
      this.goToStep(3);
    } catch (err) {
      showToast(err.message);
    } finally {
      this.setStep2Loading(false);
    }
  },

  async runGenerateIcp() {
    const error = $("#guidedError");
    if (error) error.textContent = "";
    const body = {
      industry: $("#guidedIndustry").value,
      company_size: $("#guidedSize").value,
      region: $("#guidedRegion").value,
      job_title: $("#guidedJobTitle").value.trim(),
      problem_description: $("#guidedProblem").value.trim(),
    };
    if (!body.industry || !body.company_size || !body.region || !body.job_title || !body.problem_description) {
      if (error) error.textContent = "Please fill in all required fields.";
      return;
    }

    this.setStep2Loading(true, ["Generating your ICP...", "Profiling your ideal buyer...", "Writing the campaign target definition..."]);
    try {
      const data = await apiFetch("/campaigns/generate-icp", {
        method: "POST",
        body: JSON.stringify(body),
      });
      this.showSingleReview(data.icp_description);
      this.goToStep(3);
    } catch (err) {
      showToast(err.message);
    } finally {
      this.setStep2Loading(false);
    }
  },

  async runSuggestIcp() {
    const error = $("#aiError");
    if (error) error.textContent = "";
    const product = $("#productDescription").value.trim();
    if (product.length < 50) {
      if (error) error.textContent = "Please write at least 50 characters describing your product.";
      return;
    }

    this.setStep2Loading(true, [
      "Thinking about your ideal customer...",
      "Exploring customer segments...",
      "Ranking by likelihood to convert...",
      "Drafting your options...",
    ]);
    try {
      const data = await apiFetch("/campaigns/suggest-icp", {
        method: "POST",
        body: JSON.stringify({ product_description: product }),
      });
      this.showOptionsReview(data.options || []);
      this.goToStep(3);
    } catch (err) {
      showToast(err.message);
    } finally {
      this.setStep2Loading(false);
    }
  },

  showSingleReview(icp) {
    $("#wizReviewSingle").removeAttribute("hidden");
    $("#wizReviewOptions").setAttribute("hidden", "");
    $("#generatedIcp").value = icp || "";
  },

  showOptionsReview(options) {
    this.wizard.options = options;
    this.wizard.selectedOption = null;
    $("#wizReviewSingle").setAttribute("hidden", "");
    $("#wizReviewOptions").removeAttribute("hidden");
    $("#icpOptionEditWrap").setAttribute("hidden", "");
    $("#selectedIcp").value = "";

    const container = $("#icpOptionCards");
    if (!container) return;
    if (!options.length) {
      container.innerHTML = '<p class="wizard-sub">No suggestions returned. Go back and try again.</p>';
      return;
    }
    container.innerHTML = options
      .map(
        (option, index) => `
          <button type="button" class="icp-suggestion-card" data-option="${index}">
            <span class="icp-option-label">Option ${index + 1}</span>
            <strong>${escapeHtml(option.title || "")}</strong>
            <span class="icp-option-desc">${escapeHtml(option.icp_description || "")}</span>
            ${option.best_for ? `<span class="icp-option-bestfor">Best for: ${escapeHtml(option.best_for)}</span>` : ""}
          </button>
        `,
      )
      .join("");
    container.querySelectorAll("[data-option]").forEach((card) => {
      card.addEventListener("click", () => this.selectOption(Number(card.dataset.option)));
    });
  },

  selectOption(index) {
    this.wizard.selectedOption = index;
    const option = this.wizard.options[index];
    $$("#icpOptionCards .icp-suggestion-card").forEach((card) => {
      card.classList.toggle("is-selected", Number(card.dataset.option) === index);
    });
    $("#icpOptionEditWrap").removeAttribute("hidden");
    $("#selectedIcp").value = option?.icp_description || "";
    $("#selectedIcp").focus();
  },

  backToStep2() {
    this.goToStep(2);
  },

  wizardIcpValue() {
    if (this.wizard.path === "ai") return $("#selectedIcp").value.trim();
    return $("#generatedIcp").value.trim();
  },

  async createFromWizard() {
    const name = $("#wizName").value.trim();
    if (!name) {
      this.goToStep(1);
      $("#wizNameError").textContent = "Campaign name is required.";
      $("#wizName").focus();
      return;
    }
    const icp = this.wizardIcpValue();
    if (!icp) {
      showToast("Select or generate an ICP before creating the campaign.");
      return;
    }

    const button = $("#wizCreate");
    if (button) {
      button.disabled = true;
      button.innerHTML = '<span class="btn-spinner"></span>Creating';
    }
    try {
      await apiFetch("/campaigns", {
        method: "POST",
        body: JSON.stringify({
          name,
          description: $("#wizDesc").value.trim() || null,
          icp_description: icp,
        }),
      });
      this.closeModal("#campaignModal");
      await this.load();
      showToast("Campaign created");
    } catch (err) {
      showToast(err.message);
    } finally {
      if (button) {
        button.disabled = false;
        button.innerHTML = "Create Campaign →";
      }
    }
  },

  showModal(selector) {
    $(selector)?.removeAttribute("hidden");
  },

  closeModal(selector) {
    if (selector === "#campaignModal") this.stopCycling();
    $(selector)?.setAttribute("hidden", "");
  },

  setSaveLoading(isLoading) {
    const button = $("#btnSaveCampaign");
    if (!button) return;
    button.disabled = isLoading;
    button.innerHTML = isLoading
      ? '<span class="btn-spinner"></span>Saving'
      : "Save Campaign";
  },

  validate() {
    this.clearErrors();
    let valid = true;
    if (!$("#campaignName").value.trim()) {
      $("#campaignNameError").textContent = "Campaign name is required.";
      valid = false;
    }
    if (!$("#campaignIcp").value.trim()) {
      $("#campaignIcpError").textContent = "Ideal Customer Profile is required.";
      valid = false;
    }
    return valid;
  },

  payload() {
    const payload = {
      name: $("#campaignName").value.trim(),
      description: $("#campaignDesc").value.trim() || null,
      icp_description: $("#campaignIcp").value.trim(),
    };
    if (this.editing) payload.status = $("#campaignStatus").value;
    return payload;
  },

  async save() {
    if (!this.validate()) return;
    this.setSaveLoading(true);
    const isEdit = Boolean(this.editing);
    const path = isEdit ? `/campaigns/${this.editing.id}` : "/campaigns";
    const method = isEdit ? "PATCH" : "POST";

    try {
      await apiFetch(path, {
        method,
        body: JSON.stringify(this.payload()),
      });
      if (isEdit) await CampaignPlaybookField.save(this.editing.id);
      this.closeModal("#campaignModal");
      await this.load();
      showToast(isEdit ? "Campaign updated" : "Campaign created");
    } catch (error) {
      showToast(error.message);
      this.setSaveLoading(false);
    }
  },

  openDeleteModal(id) {
    this.pendingDeleteId = id;
    this.showModal("#deleteCampaignModal");
  },

  async delete(id) {
    if (!id) return;
    const button = $("#btnConfirmDeleteCampaign");
    if (button) {
      button.disabled = true;
      button.innerHTML = '<span class="btn-spinner"></span>Deleting';
    }
    try {
      await apiFetch(`/campaigns/${id}`, { method: "DELETE" });
      this.closeModal("#deleteCampaignModal");
      this.pendingDeleteId = null;
      await this.load();
      showToast("Campaign deleted");
    } catch (error) {
      showToast(error.message);
    } finally {
      if (button) {
        button.disabled = false;
        button.textContent = "Delete";
      }
    }
  },

  init() {
    if (!this.initialized) {
      $("#btnNewCampaign")?.addEventListener("click", () => this.openNewModal());
      $("#btnFirstCampaign")?.addEventListener("click", () => this.openNewModal());
      $("#btnCloseCampaignModal")?.addEventListener("click", () => this.closeModal("#campaignModal"));
      $("#btnCancelCampaign")?.addEventListener("click", () => this.closeModal("#campaignModal"));
      $("#campaignForm")?.addEventListener("submit", (event) => {
        event.preventDefault();
        this.save();
      });

      // Wizard wiring
      $("#btnCancelWizard")?.addEventListener("click", () => this.closeModal("#campaignModal"));
      $("#wizName")?.addEventListener("input", () => this.updateNext1());
      $$("#icpOptionGrid .icp-option-card").forEach((card) => {
        card.addEventListener("click", () => this.selectPath(card.dataset.path));
      });
      $("#wizNext1")?.addEventListener("click", () => this.enterStep2());
      $("#wizBack2")?.addEventListener("click", () => this.goToStep(1));
      $("#wizGenerate")?.addEventListener("click", () => this.runStep2());
      $("#wizBack3")?.addEventListener("click", () => this.backToStep2());
      $("#wizCreate")?.addEventListener("click", () => this.createFromWizard());
      $("#domainInput")?.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === ",") {
          event.preventDefault();
          this.addDomain(event.target.value);
          event.target.value = "";
        }
      });
      $("#domainInput")?.addEventListener("blur", (event) => {
        if (event.target.value.trim()) {
          this.addDomain(event.target.value);
          event.target.value = "";
        }
      });

      $("#btnCancelDeleteCampaign")?.addEventListener("click", () =>
        this.closeModal("#deleteCampaignModal"),
      );
      $("#btnConfirmDeleteCampaign")?.addEventListener("click", () =>
        this.delete(this.pendingDeleteId),
      );

      ["#campaignModal", "#deleteCampaignModal"].forEach((selector) => {
        $(selector)?.addEventListener("click", (event) => {
          if (event.target === event.currentTarget) this.closeModal(selector);
        });
      });

      document.addEventListener("keydown", (event) => {
        if (event.key === "Escape") {
          this.closeModal("#campaignModal");
          this.closeModal("#deleteCampaignModal");
        }
      });

      this.initialized = true;
    }

    if (!this.loaded) {
      this.load();
    }
  },
};

function debounce(callback, delay) {
  let timer = null;
  return (...args) => {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => callback(...args), delay);
  };
}

function blankToNull(value) {
  const trimmed = String(value ?? "").trim();
  return trimmed || null;
}

function safeExternalUrl(value) {
  const trimmed = String(value ?? "").trim();
  if (!trimmed) return "";
  return /^https?:\/\//i.test(trimmed) ? trimmed : `https://${trimmed}`;
}

const CSV_FIELD_OPTIONS = [
  ["company_domain", "Domain"],
  ["campaign", "Campaign"],
  ["skip", "Skip this column"],
];

const CSV_TEMPLATE = "domain,campaign\nstripe.com,SaaS Founders Q3\nnotion.so,\nlinear.app,SaaS Founders Q3\n";

const Leads = {
  items: [],
  campaigns: [],
  total: 0,
  offset: 0,
  limit: 50,
  filters: {
    search: "",
    campaign_id: "",
    status: "",
    signal_strength: "",
  },
  selectedLead: null,
  selectedProfile: null,
  selectedAgentRuns: [],
  editing: null,
  pendingDeleteId: null,
  initialized: false,
  loaded: false,
  profiles: {},
  personas: {},
  agentRuns: {},
  researching: {},
  personaBuilding: {},
  progressMessages: [
    "Checking Apollo.io for company data...",
    "Finding decision maker contacts...",
    "Searching recent news and hiring signals...",
    "Running AI analysis...",
    "Building enriched profile...",
    "Saving to pipeline...",
  ],
  csv: {
    headers: [],
    rows: [],
    mappings: {},
  },

  async load() {
    const params = new URLSearchParams({
      limit: String(this.limit),
      offset: String(this.offset),
    });
    Object.entries(this.filters).forEach(([key, value]) => {
      if (value) params.set(key, value);
    });

    try {
      const data = await apiFetch(`/leads?${params.toString()}`, { method: "GET" });
      this.items = data.items || [];
      this.total = data.total || 0;
      this.loaded = true;
      this.render();
    } catch (error) {
      this.items = [];
      this.total = 0;
      this.loaded = false;
      this.render();
      showToast(`Failed to load leads: ${error.message}`);
    }
  },

  async loadCampaignsForFilter() {
    try {
      this.campaigns = await apiFetch("/campaigns", { method: "GET" });
      this.populateCampaignSelects();
    } catch (error) {
      this.campaigns = [];
      this.populateCampaignSelects();
      showToast(`Failed to load campaigns: ${error.message}`);
    }
  },

  populateCampaignSelects() {
    this.populateCampaignSelect("#leadCampaignFilter", "All Campaigns", this.filters.campaign_id);
    this.populateCampaignSelect("#leadCampaign", "No campaign", $("#leadCampaign")?.value || "");
  },

  populateCampaignSelect(selector, placeholder, selectedValue) {
    const select = $(selector);
    if (!select) return;
    select.innerHTML = [
      `<option value="">${escapeHtml(placeholder)}</option>`,
      ...this.campaigns.map(
        (campaign) =>
          `<option value="${escapeHtml(campaign.id)}">${escapeHtml(campaign.name)}</option>`,
      ),
    ].join("");
    select.value = selectedValue || "";
  },

  hasFilters() {
    return Object.values(this.filters).some(Boolean);
  },

  render() {
    const badge = $("#leadCountBadge");
    if (badge) badge.textContent = `${this.total} ${this.total === 1 ? "lead" : "leads"}`;

    const showing = $("#leadShowingText");
    if (showing) {
      showing.textContent = `Showing ${this.items.length} of ${this.total} leads`;
    }

    this.renderClearFilters();
    this.renderPagination();

    const empty = $("#leadEmpty");
    const table = $("#leadTableWrap");
    const body = $("#leadTableBody");
    const emptyMessage = $("#leadEmptyMessage");
    const firstLeadButton = $("#btnFirstLead");

    if (!this.items.length) {
      table?.setAttribute("hidden", "");
      empty?.removeAttribute("hidden");
      if (body) body.innerHTML = "";
      if (emptyMessage) {
        emptyMessage.textContent = this.hasFilters()
          ? "No leads match your filters."
          : "No leads yet. Add leads manually or import a CSV.";
      }
      if (firstLeadButton) firstLeadButton.hidden = this.hasFilters();
      return;
    }

    empty?.setAttribute("hidden", "");
    table?.removeAttribute("hidden");
    if (!body) return;

    body.innerHTML = this.items.map((lead) => this.rowTemplate(lead)).join("");
    body.querySelectorAll("[data-lead-action]").forEach((button) => {
      button.addEventListener("click", () => {
        const lead = this.items.find((item) => item.id === button.dataset.id);
        if (!lead) return;
        if (button.dataset.leadAction === "view") this.openPanel(lead);
        if (button.dataset.leadAction === "research") this.researchLead(lead);
        if (button.dataset.leadAction === "delete") this.deleteLead(lead.id);
      });
    });
    body.querySelectorAll("tr.is-viewable").forEach((row) => {
      row.addEventListener("click", (event) => {
        if (event.target.closest("button, a")) return;
        const lead = this.items.find((item) => item.id === row.dataset.leadId);
        if (lead) this.openPanel(lead);
      });
    });
  },

  isQueued(status) {
    return !status || status === "new" || status === "queued";
  },

  rowTemplate(lead) {
    const domain = lead.company_domain || lead.company_name || "Unknown";
    const isResearching = Boolean(this.researching[lead.id]) || lead.status === "researching";
    const status = isResearching ? "researching" : lead.status;
    const strongFit =
      Number(lead.persona_overall_fit || 0) >= 8
        ? '<span class="strong-fit-badge">Strong Fit</span>'
        : "";
    const contactLine = lead.contact_name
      ? `<small class="lead-contact-line">${escapeHtml(lead.contact_name)}${
          lead.contact_title ? ` <span>${escapeHtml(lead.contact_title)}</span>` : ""
        }${strongFit}</small>`
      : "";
    let companyCell;
    if (lead.has_profile) {
      companyCell = `
        <span class="lead-company-main">
          <strong>${escapeHtml(lead.company_name || domain)}</strong>
          <span class="lead-dot teal" title="Enriched"></span>
        </span>
        <small>${escapeHtml(lead.company_domain || "")}</small>
        ${contactLine}`;
    } else {
      companyCell = `
        <strong>${escapeHtml(domain)}</strong>
        <span class="lead-not-researched">Not researched</span>`;
    }

    const campaign = lead.campaign_name
      ? `<span class="lead-campaign-name">${escapeHtml(lead.campaign_name)}</span>`
      : '<span class="lead-empty-dash">&mdash;</span>';

    const progress = this.researching[lead.id];
    const isViewable = !isResearching && !this.isQueued(lead.status);
    const actionButton = isResearching
      ? `<button class="btn-outline btn-research" type="button" disabled><span class="btn-spinner"></span>Researching...</button>`
      : this.isQueued(lead.status)
      ? `<button class="btn-outline btn-research" type="button" data-lead-action="research" data-id="${escapeHtml(lead.id)}">Research &rarr;</button>`
      : `<button class="btn-outline btn-view" type="button" data-lead-action="view" data-id="${escapeHtml(lead.id)}" aria-label="View ${escapeHtml(domain)}">${iconSvg("eye")}View</button>`;

    return `
      <tr data-lead-id="${escapeHtml(lead.id)}"${isViewable ? ' class="is-viewable"' : ""}>
        <td>
          <div class="lead-company-cell">
            <div>${companyCell}</div>
          </div>
        </td>
        <td>${campaign}</td>
        <td>${this.statusPill(status)}</td>
        <td><time datetime="${escapeHtml(lead.created_at)}">${escapeHtml(this.timeAgo(lead.created_at))}</time></td>
        <td>
          <div class="campaign-actions lead-actions">
            ${actionButton}
            <button class="icon-button delete" type="button" data-lead-action="delete" data-id="${escapeHtml(lead.id)}" aria-label="Delete ${escapeHtml(domain)}">${iconSvg("delete")}</button>
          </div>
        </td>
      </tr>
      ${
        isResearching
          ? `<tr class="lead-progress-row"><td colspan="5"><div class="lead-research-progress" data-research-progress="${escapeHtml(lead.id)}">${escapeHtml(progress?.message || this.progressMessages[0])}</div></td></tr>`
          : ""
      }
    `;
  },

  updateLeadInList(updatedLead) {
    const index = this.items.findIndex((item) => item.id === updatedLead.id);
    if (index >= 0) {
      this.items[index] = { ...this.items[index], ...updatedLead };
    }
  },

  startResearchProgress(leadId) {
    this.stopResearchProgress(leadId);
    this.researching[leadId] = {
      index: 0,
      message: this.progressMessages[0],
      timer: null,
    };
    this.researching[leadId].timer = window.setInterval(() => {
      const state = this.researching[leadId];
      if (!state) return;
      state.index = (state.index + 1) % this.progressMessages.length;
      state.message = this.progressMessages[state.index];
      const progress = document.querySelector(`[data-research-progress="${leadId}"]`);
      if (progress) progress.textContent = state.message;
    }, 2000);
  },

  stopResearchProgress(leadId) {
    const state = this.researching[leadId];
    if (state?.timer) window.clearInterval(state.timer);
    delete this.researching[leadId];
  },

  hydratePersonaFromProfile(leadId, profile) {
    if (profile?.persona_profile) {
      this.personas[leadId] = {
        persona: profile.persona_profile,
        built_at: profile.persona_profile.built_at || profile.cached_at,
        contact_name: profile.lead?.contact_name,
        contact_title: profile.lead?.contact_title,
      };
    }
  },

  async fetchLeadProfile(leadId) {
    const profile = await apiFetch(`/leads/${leadId}/profile`, { method: "GET" });
    this.profiles[leadId] = profile;
    this.hydratePersonaFromProfile(leadId, profile);
    return profile;
  },

  async fetchLeadPersona(leadId) {
    const persona = await apiFetch(`/leads/${leadId}/persona`, { method: "GET" });
    this.personas[leadId] = persona;
    return persona;
  },

  async fetchAgentRuns(leadId) {
    try {
      const runs = await apiFetch(`/leads/${leadId}/agent-runs`, { method: "GET" });
      this.agentRuns[leadId] = runs || [];
      return this.agentRuns[leadId];
    } catch {
      this.agentRuns[leadId] = [];
      return [];
    }
  },

  personaProgressMessages(contactName) {
    const name = contactName || "this buyer";
    return [
      `Searching for ${name} online...`,
      "Analyzing communication style...",
      "Identifying pain points and priorities...",
      "Scoring persona fit...",
    ];
  },

  startPersonaProgress(leadId, contactName) {
    this.stopPersonaProgress(leadId);
    const messages = this.personaProgressMessages(contactName);
    this.personaBuilding[leadId] = {
      index: 0,
      message: messages[0],
      messages,
      timer: null,
    };
    this.personaBuilding[leadId].timer = window.setInterval(() => {
      const state = this.personaBuilding[leadId];
      if (!state) return;
      state.index = (state.index + 1) % state.messages.length;
      state.message = state.messages[state.index];
      const progress = document.querySelector(`[data-persona-progress="${leadId}"]`);
      if (progress) progress.textContent = state.message;
    }, 2000);
  },

  stopPersonaProgress(leadId) {
    const state = this.personaBuilding[leadId];
    if (state?.timer) window.clearInterval(state.timer);
    delete this.personaBuilding[leadId];
  },

  personaFitScore(persona) {
    const value = persona?.persona_score?.overall_fit;
    const number = Number(value);
    return Number.isFinite(number) ? number : null;
  },

  async buildPersona(lead, options = {}) {
    if (this.personaBuilding[lead.id]) return;
    const force = Boolean(options.force);
    const contactName = lead.contact_name || this.selectedLead?.contact_name || "this buyer";
    if (!lead.has_profile && !this.selectedProfile) {
      showToast("Research this lead first before building a persona", null, { error: true });
      return;
    }

    try {
      if (!force) {
        try {
          const existing = await this.fetchLeadPersona(lead.id);
          if (this.selectedProfile) this.selectedProfile.persona_profile = existing.persona;
          const fitScore = this.personaFitScore(existing.persona);
          const updatedLead = { ...lead, has_persona: true, persona_overall_fit: fitScore };
          this.updateLeadInList(updatedLead);
          if (this.selectedLead?.id === lead.id) this.selectedLead = { ...this.selectedLead, ...updatedLead };
          this.render();
          this.renderPanel();
          return;
        } catch (error) {
          if (!String(error.message || "").toLowerCase().includes("persona not found")) {
            throw error;
          }
        }
      } else {
        await apiFetch(`/leads/${lead.id}/persona/cache`, { method: "DELETE" });
      }

      this.startPersonaProgress(lead.id, contactName);
      this.renderPanel();
      const result = await apiFetch(`/leads/${lead.id}/persona`, { method: "POST" });
      this.personas[lead.id] = {
        persona: result.persona,
        built_at: result.persona?.built_at,
        contact_name: lead.contact_name,
        contact_title: lead.contact_title,
      };
      if (this.selectedProfile) this.selectedProfile.persona_profile = result.persona;
      const fitScore = this.personaFitScore(result.persona);
      const updatedLead = {
        ...lead,
        has_persona: true,
        persona_overall_fit: fitScore,
        status: "ready",
      };
      this.updateLeadInList(updatedLead);
      if (this.selectedLead?.id === lead.id) this.selectedLead = { ...this.selectedLead, ...updatedLead };
      await this.fetchAgentRuns(lead.id);
      this.selectedAgentRuns = this.agentRuns[lead.id] || [];
      AgentsDashboard.initialized = false;
      showToast(`\u2713 Persona built for ${contactName}`);
    } catch (error) {
      showToast(error.message || "Persona build failed", null, { error: true });
    } finally {
      this.stopPersonaProgress(lead.id);
      this.render();
      if (this.selectedLead?.id === lead.id) this.renderPanel();
    }
  },

  async researchLead(lead) {
    if (this.researching[lead.id]) return;
    const originalLead = { ...lead };
    this.startResearchProgress(lead.id);
    this.updateLeadInList({ ...lead, status: "researching" });
    this.render();

    try {
      const result = await apiFetch(`/leads/${lead.id}/research`, { method: "POST" });
      let profileResponse = null;
      try {
        profileResponse = await this.fetchLeadProfile(lead.id);
      } catch {
        const profile = result.profile || {};
        profileResponse = {
          raw_enrichment: profile,
          cached_at: profile.enriched_at || null,
          lead: {
            ...originalLead,
            company_name: profile.company_name || originalLead.company_name,
            company_size: profile.company_size || originalLead.company_size,
            industry: profile.industry || originalLead.industry,
            country: profile.country || originalLead.country,
            contact_name: profile.primary_contact?.name || originalLead.contact_name,
            contact_title: profile.primary_contact?.title || originalLead.contact_title,
            contact_email: profile.primary_contact?.email || originalLead.contact_email,
            contact_linkedin: profile.primary_contact?.linkedin || originalLead.contact_linkedin,
            status: "ready",
            has_profile: true,
          },
        };
        this.profiles[lead.id] = profileResponse;
      }
      await this.fetchAgentRuns(lead.id);
      const updatedLead = { ...profileResponse.lead, has_profile: true, status: "ready" };
      this.stopResearchProgress(lead.id);
      this.updateLeadInList(updatedLead);
      this.render();
      const responseProfile = result.profile || profileResponse.raw_enrichment || {};
      const creditsUsed = Number(responseProfile.apollo_credits_used || 0);
      const prospeoCreditsUsed = Number(responseProfile.prospeo_credits_used || 0);
      const creditParts = [];
      if (creditsUsed > 0) creditParts.push(`${creditsUsed} Apollo credit${creditsUsed === 1 ? "" : "s"}`);
      if (prospeoCreditsUsed > 0) {
        creditParts.push(`${prospeoCreditsUsed} Prospeo credit${prospeoCreditsUsed === 1 ? "" : "s"}`);
      }
      const creditText = creditParts.length ? ` \u00B7 ${creditParts.join(" \u00B7 ")} used` : "";
      showToast(`\u2713 ${updatedLead.company_name || "Lead"} enriched successfully${creditText}`, {
        label: "View profile",
        onClick: () => this.openPanel(updatedLead),
      });
    } catch (error) {
      this.stopResearchProgress(lead.id);
      this.updateLeadInList({ ...originalLead, status: "new" });
      this.render();
      showToast(error.message || "Lead research failed", null, { error: true });
    }
  },

  statusLabel(status) {
    const labels = {
      new: "Queued",
      queued: "Queued",
      researching: "Researching",
      ready: "Ready",
      outreach_sent: "Contacted",
      replied: "Replied",
      meeting_booked: "Meeting Booked",
      lost: "Lost",
    };
    return labels[status] || capitalize(String(status || "new").replace(/_/g, " "));
  },

  statusPill(status) {
    const normalized = status || "new";
    const className = String(normalized).toLowerCase().replace(/[^a-z0-9_-]/g, "-");
    const pulse = normalized === "researching" ? '<span class="lead-pulse-dot"></span>' : "";
    return `<span class="lead-status ${className}">${pulse}${escapeHtml(this.statusLabel(normalized))}</span>`;
  },

  signalPill(lead) {
    const strength = lead.signal_strength;
    if (!strength) return '<span class="lead-signal manual">Manual</span>';
    const label = capitalize(strength);
    return `<span class="lead-signal ${escapeHtml(strength)}"><span aria-hidden="true">&#9889;</span>${escapeHtml(label)}</span>`;
  },

  renderClearFilters() {
    const clear = $("#leadClearFilters");
    if (!clear) return;
    clear.hidden = !this.hasFilters();
  },

  renderPagination() {
    const pagination = $("#leadPagination");
    const prev = $("#leadPrevPage");
    const next = $("#leadNextPage");
    const text = $("#leadPageText");
    const pages = Math.max(1, Math.ceil(this.total / this.limit));
    const page = Math.floor(this.offset / this.limit) + 1;

    if (!pagination || pages <= 1) {
      pagination?.setAttribute("hidden", "");
      return;
    }

    pagination.removeAttribute("hidden");
    if (text) text.textContent = `Page ${page} of ${pages}`;
    if (prev) prev.disabled = page <= 1;
    if (next) next.disabled = page >= pages;
  },

  setFilter(key, value) {
    this.filters[key] = value;
    this.offset = 0;
    this.load();
  },

  clearFilters() {
    this.filters = {
      search: "",
      campaign_id: "",
      status: "",
      signal_strength: "",
    };
    this.offset = 0;
    if ($("#leadSearch")) $("#leadSearch").value = "";
    if ($("#leadCampaignFilter")) $("#leadCampaignFilter").value = "";
    if ($("#leadStatusFilter")) $("#leadStatusFilter").value = "";
    this.load();
  },

  nextPage() {
    if (this.offset + this.limit >= this.total) return;
    this.offset += this.limit;
    this.load();
  },

  prevPage() {
    if (this.offset === 0) return;
    this.offset = Math.max(0, this.offset - this.limit);
    this.load();
  },

  openAddModal() {
    this.editing = null;
    this.resetForm();
    this.populateCampaignSelects();
    $("#leadModalTitle").textContent = "Add Target Company";
    this.setSaveLoading(false);
    this.showModal("#leadModal");
    $("#leadDomain")?.focus();
  },

  resetForm() {
    ["#leadDomain", "#leadNotes"].forEach((selector) => {
      const field = $(selector);
      if (field) field.value = "";
    });
    if ($("#leadCampaign")) $("#leadCampaign").value = "";
    if ($("#leadDomainError")) $("#leadDomainError").textContent = "";
    if ($("#leadCompanyWarning")) $("#leadCompanyWarning").textContent = "";
    $("#leadNoteWrap")?.setAttribute("hidden", "");
    const toggle = $("#leadNoteToggle");
    if (toggle) {
      toggle.textContent = "+ Add a note";
      toggle.removeAttribute("hidden");
    }
  },

  toggleNoteField() {
    const wrap = $("#leadNoteWrap");
    const toggle = $("#leadNoteToggle");
    if (!wrap) return;
    wrap.removeAttribute("hidden");
    toggle?.setAttribute("hidden", "");
    $("#leadNotes")?.focus();
  },

  normalizeDomainInput(value) {
    return String(value || "")
      .trim()
      .toLowerCase()
      .replace(/^https?:\/\//, "")
      .replace(/^www\./, "")
      .replace(/\/.*$/, "")
      .replace(/\/+$/, "");
  },

  payload() {
    const raw = $("#leadDomain").value.trim();
    const looksLikeDomain = raw.includes(".") && !raw.includes(" ");
    const payload = {
      campaign_id: blankToNull($("#leadCampaign").value),
      notes: blankToNull($("#leadNotes").value),
    };
    if (looksLikeDomain) {
      payload.company_domain = this.normalizeDomainInput(raw);
      payload.company_name = null;
    } else {
      payload.company_name = raw;
      payload.company_domain = null;
    }
    return payload;
  },

  validate() {
    const error = $("#leadDomainError");
    if (error) error.textContent = "";
    if (!$("#leadDomain").value.trim()) {
      if (error) error.textContent = "Enter a company domain or name.";
      return false;
    }
    return true;
  },

  async save() {
    if (!this.validate()) return;
    this.setSaveLoading(true);
    const payload = this.payload();
    const displayName = payload.company_domain || payload.company_name;

    try {
      const saved = await apiFetch("/leads", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      this.closeModal("#leadModal");
      await this.load();
      showToast(`${displayName} added to pipeline`, {
        label: "Research now",
        onClick: () => this.researchLead(saved),
      });
    } catch (error) {
      showToast(error.message, null, { error: true });
    } finally {
      this.setSaveLoading(false);
    }
  },

  setSaveLoading(isLoading) {
    const button = $("#btnSaveLead");
    if (!button) return;
    button.disabled = isLoading;
    button.innerHTML = isLoading ? '<span class="btn-spinner"></span>Adding' : "Add to Pipeline \u2192";
  },

  async checkCompanyExists() {
    const warning = $("#leadCompanyWarning");
    if (warning) warning.textContent = "";
    const query = $("#leadDomain")?.value.trim();
    if (!query) return;

    try {
      const data = await apiFetch("/leads/search-company", {
        method: "POST",
        body: JSON.stringify({ query }),
      });
      const existing = data.existing;
      if (!existing) return;
      if (warning) {
        warning.textContent = `\u26A0 ${existing.company_domain || existing.company_name} is already in your pipeline (${this.statusLabel(existing.status)})`;
      }
    } catch (error) {
      showToast(error.message);
    }
  },

  deleteLead(id) {
    this.pendingDeleteId = id;
    $("#leadDeleteBar")?.removeAttribute("hidden");
  },

  hideDeleteBar() {
    this.pendingDeleteId = null;
    $("#leadDeleteBar")?.setAttribute("hidden", "");
  },

  async confirmDelete() {
    if (!this.pendingDeleteId) return;
    const button = $("#btnConfirmLeadDelete");
    if (button) {
      button.disabled = true;
      button.innerHTML = '<span class="btn-spinner"></span>Deleting';
    }

    try {
      await apiFetch(`/leads/${this.pendingDeleteId}`, { method: "DELETE" });
      if (this.selectedLead?.id === this.pendingDeleteId) this.closePanel();
      this.hideDeleteBar();
      await this.load();
      showToast("Lead deleted");
    } catch (error) {
      showToast(error.message);
    } finally {
      if (button) {
        button.disabled = false;
        button.textContent = "Yes, delete";
      }
    }
  },

  async openPanel(lead) {
    this.selectedProfile = null;
    this.selectedAgentRuns = [];
    try {
      if (lead.has_profile || lead.status === "ready") {
        this.selectedProfile = await this.fetchLeadProfile(lead.id);
        this.selectedLead = this.selectedProfile.lead;
      } else {
        this.selectedLead = await apiFetch(`/leads/${lead.id}`, { method: "GET" });
      }
    } catch (error) {
      this.selectedLead = lead;
      showToast(error.message);
    }
    this.selectedAgentRuns = await this.fetchAgentRuns(lead.id);
    this.renderPanel();
    this.setPanelTab("overview");
    LeadMessages.open(this.selectedLead);
    LeadHubspot.open(this.selectedLead);
    LeadPipeline.open(this.selectedLead);
    LeadMemory.open(this.selectedLead);
    LeadLoss.open(this.selectedLead);
    if (typeof LeadWhatsAppTab !== "undefined") LeadWhatsAppTab.open(this.selectedLead);

    const overlay = $("#leadPanelOverlay");
    const panel = $("#leadDetailPanel");
    overlay?.removeAttribute("hidden");
    window.requestAnimationFrame(() => {
      overlay?.classList.add("is-visible");
      panel?.classList.add("is-open");
      panel?.setAttribute("aria-hidden", "false");
    });
  },

  renderPanel() {
    const lead = this.selectedLead;
    if (!lead) return;
    const profile = this.selectedProfile?.raw_enrichment || null;
    $("#leadPanelCompany").textContent = profile?.company_name || lead.company_name || "Lead";
    $("#leadPanelDomain").textContent = lead.company_domain || "No domain";
    $("#leadPanelStatus").innerHTML = this.statusPill(lead.status);
    $("#leadPanelSignal").innerHTML = this.signalPill(lead);

    if (profile) {
      this.renderEnrichedPanel(lead, profile);
    } else {
      this.renderBasicPanel(lead);
    }
    this.renderAgentRuns();
    LeadHubspot.mount();
    LeadPipeline.mount();
    LeadLoss.mount();
  },

  renderBasicPanel(lead) {
    const email = lead.contact_email
      ? `<a href="mailto:${escapeHtml(lead.contact_email)}">${escapeHtml(lead.contact_email)}</a>`
      : "No email";
    const linkedinUrl = safeExternalUrl(lead.contact_linkedin);
    const linkedin = linkedinUrl
      ? `<a href="${escapeHtml(linkedinUrl)}" target="_blank" rel="noopener">${escapeHtml(lead.contact_linkedin)}</a>`
      : "No LinkedIn URL";

    const overview = $("#leadTabOverview");
    if (!overview) return;
    overview.innerHTML = `
      <section class="panel-section">
        <h3>Company</h3>
        <div class="panel-field-grid">
          ${this.panelField("Domain", lead.company_domain || "Not available")}
          ${this.panelField("Size", lead.company_size || "Not available")}
          ${this.panelField("Industry", lead.industry || "Not available")}
          ${this.panelField("Country", lead.country || "Not available")}
        </div>
      </section>
      <section class="panel-section">
        <h3>Contact</h3>
        <div class="panel-field-grid">
          ${this.panelField("Name", lead.contact_name || "No contact")}
          ${this.panelField("Title", lead.contact_title || "No title")}
          ${this.panelField("Email", email, true)}
          ${this.panelField("LinkedIn", linkedin, true)}
        </div>
      </section>
      <section class="panel-section">
        <h3>Campaign</h3>
        ${this.panelField("Assigned Campaign", lead.campaign_name || "Not assigned")}
      </section>
      <section class="panel-section">
        <h3>Notes</h3>
        ${this.panelField("Notes", lead.notes || "No notes")}
      </section>
      <div class="lead-panel-actions">
        <button class="btn-filled" type="button" data-panel-action="research">Research Lead</button>
        <button class="btn-outline" type="button" data-panel-action="persona">Build Persona</button>
        <button class="btn-outline" type="button" data-panel-action="message">Write Message</button>
      </div>
    `;

    overview.querySelectorAll("[data-panel-action]").forEach((button) => {
      button.addEventListener("click", () => {
        if (button.dataset.panelAction === "research") {
          this.researchLead(lead);
        } else if (button.dataset.panelAction === "persona") {
          this.buildPersona(lead);
        } else {
          showToast("Coming soon");
        }
      });
    });
  },

  renderEnrichedPanel(lead, profile) {
    const overview = $("#leadTabOverview");
    if (!overview) return;

    const techStack = this.asArray(profile.tech_stack);
    const painSignals = this.asArray(profile.pain_signals);
    const buyingTriggers = this.asArray(profile.buying_triggers);
    const sources = this.formatSources(this.asArray(profile.data_sources));
    const cachedAt = this.selectedProfile?.cached_at || profile.enriched_at;
    const enrichedAt = profile.enriched_at || cachedAt;
    const location = [profile.country || lead.country, profile.city].filter(Boolean).join(" / ");
    const apolloCredits = Number(profile.apollo_credits_used || 0);
    const prospeoCredits = Number(profile.prospeo_credits_used || 0);
    const tavilyCredits = Number(profile.tavily_credits_used || 0);
    const cacheDays = Number(profile.cache_ttl_days || 30);
    const personaState = this.personas[lead.id] || (this.selectedProfile?.persona_profile
      ? {
          persona: this.selectedProfile.persona_profile,
          built_at: this.selectedProfile.persona_profile.built_at || this.selectedProfile.cached_at,
          contact_name: lead.contact_name,
          contact_title: lead.contact_title,
        }
      : null);
    const persona = personaState?.persona || null;
    const personaProgress = this.personaBuilding[lead.id];
    const personaButton = persona
      ? ""
      : personaProgress
      ? `<button class="btn-filled" type="button" disabled><span class="btn-spinner"></span>Building Persona...</button>`
      : `<button class="btn-filled" type="button" data-panel-action="persona">Build Persona &rarr;</button>`;

    overview.innerHTML = `
      <section class="panel-section profile-company-section">
        <h3>Company</h3>
        <strong class="profile-company-title">${escapeHtml(profile.company_name || lead.company_name || "Unknown company")}</strong>
        ${
          profile.description
            ? `<p class="profile-description">${escapeHtml(profile.description)}</p>`
            : ""
        }
        <div class="profile-grid">
          ${this.profileMetric("Industry", profile.industry || lead.industry)}
          ${this.profileMetric("Growth Stage", profile.growth_stage)}
          ${this.profileMetric("Company Size", profile.company_size || lead.company_size)}
          ${this.profileMetric("Funding Stage", profile.funding_stage)}
          ${this.profileMetric("Country / City", location)}
          ${this.profileMetric("Estimated Revenue", profile.estimated_revenue)}
          ${this.profileMetric("Business Model", profile.business_model)}
          ${this.profileMetric("Founded Year", profile.founded_year)}
        </div>
        ${
          techStack.length
            ? `<div class="profile-tech-wrap">
                <span class="profile-tech-label">Tech Stack</span>
                <div class="profile-tech-stack">${techStack
                  .map((item) => `<span>${escapeHtml(item)}</span>`)
                  .join("")}</div>
              </div>`
            : ""
        }
      </section>

      ${this.outreachAngleSection(profile.ideal_outreach_angle)}
      ${this.recentSignalsSection(profile)}
      ${this.insightSection("Pain Signals", painSignals, "pain")}
      ${this.insightSection("Buying Triggers", buyingTriggers, "trigger")}
      ${this.contactSection(profile.primary_contact)}
      ${this.personaSection(lead, persona)}

      <section class="panel-section">
        <h3>Data Sources</h3>
        <p class="profile-source-line">
          Enriched via: ${escapeHtml(sources || "AI Analysis")}
        </p>
        <p class="profile-source-line">
          Cached for ${escapeHtml(cacheDays)} days \u00B7 ${escapeHtml(apolloCredits)} Apollo credit${apolloCredits === 1 ? "" : "s"} used \u00B7 ${escapeHtml(prospeoCredits)} Prospeo credit${prospeoCredits === 1 ? "" : "s"} used \u00B7 ${escapeHtml(tavilyCredits)} Tavily credit${tavilyCredits === 1 ? "" : "s"} used
          ${enrichedAt ? ` \u00B7 Enriched ${escapeHtml(this.timeAgo(enrichedAt))}` : ""}
        </p>
      </section>

      <div class="lead-panel-actions">
        ${personaButton}
        <button class="btn-outline" type="button" data-panel-action="message">Write Message &rarr;</button>
      </div>
      ${
        personaProgress
          ? `<div class="persona-progress-line" data-persona-progress="${escapeHtml(lead.id)}">${escapeHtml(personaProgress.message)}</div>`
          : ""
      }
    `;

    overview.querySelectorAll("[data-panel-action]").forEach((button) => {
      button.addEventListener("click", () => {
        if (button.dataset.panelAction === "persona") {
          this.buildPersona(lead);
        } else {
          showToast("Message Writer coming in Feature 7");
        }
      });
    });
    overview.querySelectorAll("[data-persona-action]").forEach((button) => {
      button.addEventListener("click", () => {
        if (button.dataset.personaAction === "rebuild") this.buildPersona(lead, { force: true });
        if (button.dataset.personaAction === "eval-case") EvalUI.saveLeadCase(lead.id, button);
      });
    });
  },

  asArray(value) {
    if (Array.isArray(value)) return value.filter((item) => item !== null && item !== undefined && String(item).trim());
    if (typeof value === "string" && value.trim()) return [value.trim()];
    if (value && typeof value === "object") {
      return Object.values(value).filter((item) => item !== null && item !== undefined && String(item).trim());
    }
    return [];
  },

  profileMetric(label, value, isHtml = false) {
    const safeValue = value || "&mdash;";
    return `
      <div class="profile-metric">
        <span>${isHtml ? label : escapeHtml(label)}</span>
        <strong>${isHtml ? safeValue : escapeHtml(safeValue)}</strong>
      </div>
    `;
  },

  insightSection(title, items, tone) {
    if (!items.length) return "";
    return `
      <section class="panel-section">
        <h3>${escapeHtml(title)}</h3>
        <div class="insight-list">
          ${items
            .map((item) => `<div class="insight-item ${escapeHtml(tone)}">${escapeHtml(item)}</div>`)
            .join("")}
        </div>
      </section>
    `;
  },

  outreachAngleSection(angle) {
    if (!angle) return "";
    return `
      <section class="panel-section plain">
        <div class="outreach-angle-card">
          <span>Best Outreach Angle</span>
          <p>${escapeHtml(angle)}</p>
        </div>
      </section>
    `;
  },

  recentSignalsSection(profile) {
    const summary = profile.recent_signal_summary;
    const hiring = this.asArray(profile.hiring_signals).filter((item) => String(item).toLowerCase() !== "unknown");
    const financial = this.asArray(profile.financial_signals).filter((item) => String(item).toLowerCase() !== "unknown");
    const products = this.asArray(profile.product_launches).filter((item) => String(item).toLowerCase() !== "unknown");
    const leadership = this.asArray(profile.leadership_changes).filter((item) => String(item).toLowerCase() !== "unknown");
    const events = Array.isArray(profile.recent_news) ? profile.recent_news.slice(0, 4) : [];
    if (!summary && !hiring.length && !financial.length && !products.length && !leadership.length && !events.length) {
      return "";
    }

    const sourceRows = events
      .map((event) => {
        const href = safeExternalUrl(event.url);
        const title = event.title || event.summary || "Recent signal";
        return `
          <article class="recent-source-item">
            ${
              href
                ? `<a href="${escapeHtml(href)}" target="_blank" rel="noopener">${escapeHtml(title)} ${iconSvg("external")}</a>`
                : `<strong>${escapeHtml(title)}</strong>`
            }
            ${event.summary ? `<p>${escapeHtml(event.summary)}</p>` : ""}
          </article>
        `;
      })
      .join("");

    return `
      <section class="panel-section">
        <h3>Recent Signals</h3>
        <div class="recent-signals-card">
          ${summary ? `<p class="recent-signal-summary">${escapeHtml(summary)}</p>` : ""}
          <div class="recent-signal-grid">
            ${this.signalMiniList("Hiring", hiring)}
            ${this.signalMiniList("Financial", financial)}
            ${this.signalMiniList("Product", products)}
            ${this.signalMiniList("Leadership", leadership)}
          </div>
          ${sourceRows ? `<div class="recent-source-list">${sourceRows}</div>` : ""}
        </div>
      </section>
    `;
  },

  signalMiniList(label, items) {
    if (!items.length) return "";
    return `
      <div class="recent-signal-mini">
        <span>${escapeHtml(label)}</span>
        ${items.slice(0, 2).map((item) => `<p>${escapeHtml(item)}</p>`).join("")}
      </div>
    `;
  },

  contactSection(contact) {
    if (!contact) {
      return `
        <section class="panel-section">
          <h3>Contact</h3>
          <div class="contact-empty">
            <strong>No contact found via Prospeo</strong>
          </div>
        </section>
      `;
    }

    const linkedinUrl = safeExternalUrl(contact.linkedin || contact.linkedin_url);
    return `
      <section class="panel-section">
        <h3>Contact</h3>
        <div class="contact-card">
          <strong>${escapeHtml(contact.name || "Unnamed contact")}</strong>
          <span>${escapeHtml(contact.title || "No title available")}</span>
          ${
            contact.email
              ? `<a href="mailto:${escapeHtml(contact.email)}">${escapeHtml(contact.email)}</a>`
              : '<em>No verified email</em>'
          }
          ${
            linkedinUrl
              ? `<a href="${escapeHtml(linkedinUrl)}" target="_blank" rel="noopener">${iconSvg("external")} View Profile</a>`
              : ""
          }
          ${contact.verification_status ? `<span class="contact-verification">${escapeHtml(contact.verification_status)}</span>` : ""}
        </div>
      </section>
    `;
  },

  personaSection(lead, persona) {
    if (!persona) return "";

    const style = persona.communication_style || {};
    const score = persona.persona_score || {};
    const channel = this.personaDisplayValue(persona.recommended_channel);
    const isBuilding = Boolean(this.personaBuilding[lead.id]);

    return `
      <section class="panel-section persona-section">
        <div class="persona-heading">
          <span>Buyer Persona</span>
          <strong>${escapeHtml(lead.contact_name || "Buyer")} &middot; ${escapeHtml(lead.contact_title || "Decision maker")}</strong>
        </div>

        ${
          persona.persona_summary
            ? `<div class="persona-summary-card">${escapeHtml(persona.persona_summary)}</div>`
            : ""
        }

        <div class="persona-score-row">
          ${this.personaScoreItem("Decision Authority", score.decision_authority)}
          ${this.personaScoreItem("Pain Intensity", score.pain_intensity)}
          ${this.personaScoreItem("Budget", score.budget_likelihood)}
          ${this.personaScoreItem("Response", score.response_likelihood)}
          ${this.personaScoreItem("Overall Fit", score.overall_fit)}
        </div>

        <div class="persona-card">
          <div class="persona-comm-grid">
            ${this.personaMiniField("Tone", style.tone)}
            ${this.personaMiniField("Preferred Format", style.preferred_format)}
            ${this.personaMiniField("Message Length", style.message_length)}
            ${this.personaMiniField("Best Send Time", persona.ideal_send_time)}
          </div>
          ${style.best_approach ? `<p class="persona-best-approach">${escapeHtml(style.best_approach)}</p>` : ""}
        </div>

        ${channel ? `<div class="persona-channel-badge">Recommended: ${escapeHtml(channel)}</div>` : ""}

        ${this.personaListSection("Their Priorities", persona.priorities, "teal")}
        ${this.personaListSection("Pain Points", persona.pain_points, "coral")}
        ${this.personaListSection("Likely Objections", persona.likely_objections, "amber")}

        ${
          this.asArray(persona.email_dos).length || this.asArray(persona.email_donts).length
            ? `<div class="persona-email-grid">
                <div class="persona-email-card do">
                  <h4>&#10003; Do</h4>
                  ${this.personaEmailItems(persona.email_dos, "do")}
                </div>
                <div class="persona-email-card dont">
                  <h4>&times; Don't</h4>
                  ${this.personaEmailItems(persona.email_donts, "dont")}
                </div>
              </div>`
            : ""
        }

        ${
          persona.outreach_angle
            ? `<div class="persona-outreach-box">
                <span>Recommended Outreach Angle</span>
                <p>${escapeHtml(persona.outreach_angle)}</p>
              </div>`
            : ""
        }

        ${
          persona.best_subject_line_style
            ? `<div class="persona-subject-style">
                <span>Subject Line Style</span>
                <p>${escapeHtml(persona.best_subject_line_style)}</p>
              </div>`
            : ""
        }

        ${persona.confidence_note ? `<p class="persona-confidence">${escapeHtml(persona.confidence_note)}</p>` : ""}
        <button class="btn-outline persona-rebuild-btn" type="button" data-persona-action="rebuild" ${isBuilding ? "disabled" : ""}>
          ${isBuilding ? '<span class="btn-spinner"></span>Rebuilding Persona...' : '&#8635; Rebuild Persona'}
        </button>
        <button class="link-button eval-save-link" type="button" data-persona-action="eval-case" title="Snapshot this lead as a fictional-safe writer test case">Save as evaluation case</button>
      </section>
    `;
  },

  personaDisplayValue(value) {
    if (!value) return "";
    return String(value)
      .split(/[\s_-]+/)
      .filter(Boolean)
      .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
      .join(" ");
  },

  personaScoreTone(value) {
    const number = Number(value);
    if (!Number.isFinite(number)) return "muted";
    if (number <= 4) return "coral";
    if (number <= 7) return "amber";
    return "teal";
  },

  personaScoreItem(label, value) {
    const number = Number(value);
    const display = Number.isFinite(number) ? Math.round(number) : "-";
    return `
      <div class="persona-score ${this.personaScoreTone(value)}">
        <span>${escapeHtml(label)}</span>
        <strong>${escapeHtml(display)}</strong>
      </div>
    `;
  },

  personaMiniField(label, value) {
    return `
      <div class="persona-mini-field">
        <span>${escapeHtml(label)}</span>
        <strong>${escapeHtml(this.personaDisplayValue(value) || "Unknown")}</strong>
      </div>
    `;
  },

  personaListSection(label, items, tone) {
    const list = this.asArray(items);
    if (!list.length) return "";
    return `
      <div class="persona-list-wrap">
        <h4>${escapeHtml(label)}</h4>
        <div class="persona-list">
          ${list
            .slice(0, 4)
            .map(
              (item, index) => `
                <div class="persona-list-item ${escapeHtml(tone)}">
                  <span>${escapeHtml(index + 1)}</span>
                  <p>${escapeHtml(item)}</p>
                </div>
              `,
            )
            .join("")}
        </div>
      </div>
    `;
  },

  personaEmailItems(items, tone) {
    const list = this.asArray(items);
    if (!list.length) return '<p class="persona-email-empty">No guidance available</p>';
    const symbol = tone === "do" ? "&#10003;" : "&times;";
    return list
      .slice(0, 4)
      .map(
        (item) => `
          <p class="persona-email-item ${escapeHtml(tone)}">
            <span>${symbol}</span>
            ${escapeHtml(item)}
          </p>
        `,
      )
      .join("");
  },

  formatSources(sources) {
    const labels = {
      apollo: "Apollo.io",
      prospeo: "Prospeo",
      clearbit: "Clearbit",
      tavily: "Tavily",
      ai: "AI Analysis",
      ai_only: "AI Only",
    };
    return sources.map((source) => labels[String(source).toLowerCase()] || source).join(" \u00B7 ");
  },

  formatContactSource(source) {
    const labels = {
      apollo: "Apollo.io",
      prospeo: "Prospeo",
      public_web: "Public Web",
    };
    return labels[String(source).toLowerCase()] || source;
  },

  formatTimestamp(value) {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value || "";
    return date.toLocaleString("en-US", {
      month: "short",
      day: "numeric",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  },

  renderAgentRuns() {
    const panel = $("#leadTabAgentRuns");
    if (!panel) return;
    const runs = this.selectedAgentRuns || [];
    if (!runs.length) {
      panel.innerHTML = '<div class="panel-empty">No agent runs yet</div>';
      return;
    }

    panel.innerHTML = `
      <div class="agent-run-list">
        ${runs
          .map((run) => {
            const duration = run.duration_ms === null || run.duration_ms === undefined
              ? "&mdash;"
              : `${(Number(run.duration_ms) / 1000).toFixed(1)}s`;
            const tokens = run.tokens_used === null || run.tokens_used === undefined
              ? "&mdash;"
              : `~${escapeHtml(run.tokens_used)} tokens`;
            const output = run.output || {};
            const credits = Number(output.apollo_credits_used || 0);
            const prospeoCredits = Number(output.prospeo_credits_used || 0);
            const tavilyCredits = Number(output.tavily_credits_used || 0);
            const isPersonaRun = run.agent_name === "persona_builder";
            const metaBadges = isPersonaRun
              ? `
                  ${output.cache_hit ? '<span class="agent-meta-badge cache">Cache Hit &#9889;</span>' : ""}
                  ${
                    output.overall_fit_score
                      ? `<span class="agent-meta-badge">Fit ${escapeHtml(output.overall_fit_score)}/10</span>`
                      : ""
                  }
                  ${
                    output.recommended_channel
                      ? `<span class="agent-meta-badge">${escapeHtml(this.personaDisplayValue(output.recommended_channel))}</span>`
                      : ""
                  }
                  ${
                    output.tavily_result_count
                      ? `<span class="agent-meta-badge">${escapeHtml(output.tavily_result_count)} person results</span>`
                      : ""
                  }
                `
              : `
                  ${output.cache_hit ? '<span class="agent-meta-badge cache">Cache Hit &#9889;</span>' : ""}
                  <span class="agent-meta-badge">${escapeHtml(credits)} Apollo credit${credits === 1 ? "" : "s"} used</span>
                  <span class="agent-meta-badge">${escapeHtml(prospeoCredits)} Prospeo credit${prospeoCredits === 1 ? "" : "s"} used</span>
                  <span class="agent-meta-badge">${escapeHtml(tavilyCredits)} Tavily credit${tavilyCredits === 1 ? "" : "s"} used</span>
                  ${output.recent_events_found ? `<span class="agent-meta-badge">${escapeHtml(output.recent_events_found)} recent events</span>` : ""}
                `;
            return `
              <article class="agent-run-card">
                <div>
                  <span class="agent-name-pill">${escapeHtml(run.agent_name)}</span>
                  <span class="agent-run-status ${escapeHtml(run.status)}">${escapeHtml(this.statusLabel(run.status))}</span>
                </div>
                <p>${duration} &middot; ${tokens} &middot; ${escapeHtml(this.timeAgo(run.created_at))}</p>
                <div class="agent-run-meta">
                  ${metaBadges}
                </div>
                ${run.error ? `<strong>${escapeHtml(run.error)}</strong>` : ""}
              </article>
            `;
          })
          .join("")}
      </div>
    `;
  },

  panelField(label, value, isHtml = false) {
    return `
      <div class="panel-field">
        <span>${escapeHtml(label)}</span>
        <strong>${isHtml ? value : escapeHtml(value)}</strong>
      </div>
    `;
  },

  setPanelTab(name) {
    $$(".lead-tab").forEach((tab) => {
      tab.classList.toggle("is-active", tab.dataset.leadTab === name);
    });
    const panels = {
      overview: "#leadTabOverview",
      messages: "#leadTabMessages",
      memory: "#leadTabMemory",
      whatsapp: "#leadTabWhatsApp",
      "agent-runs": "#leadTabAgentRuns",
    };
    Object.entries(panels).forEach(([key, selector]) => {
      $(selector)?.classList.toggle("is-active", key === name);
    });
    if (typeof LeadWhatsAppTab !== "undefined") LeadWhatsAppTab.tabChanged(name === "whatsapp");
  },

  closePanel() {
    if (typeof LeadWhatsAppTab !== "undefined") LeadWhatsAppTab.stop();
    const overlay = $("#leadPanelOverlay");
    const panel = $("#leadDetailPanel");
    overlay?.classList.remove("is-visible");
    panel?.classList.remove("is-open");
    panel?.setAttribute("aria-hidden", "true");
    window.setTimeout(() => {
      if (!overlay?.classList.contains("is-visible")) overlay?.setAttribute("hidden", "");
    }, 250);
    this.selectedLead = null;
    this.selectedProfile = null;
    this.selectedAgentRuns = [];
    LeadPipeline.close();
    LeadMemory.close();
    LeadLoss.close();
  },

  showModal(selector) {
    $(selector)?.removeAttribute("hidden");
  },

  closeModal(selector) {
    $(selector)?.setAttribute("hidden", "");
  },

  openCSVModal() {
    this.resetCSV();
    this.showModal("#csvModal");
  },

  resetCSV() {
    this.csv = { headers: [], rows: [], mappings: {} };
    if ($("#csvFileInput")) $("#csvFileInput").value = "";
    if ($("#csvFileName")) $("#csvFileName").textContent = "";
    if ($("#csvPreview")) {
      $("#csvPreview").innerHTML = "";
      $("#csvPreview").setAttribute("hidden", "");
    }
    if ($("#csvMapping")) {
      $("#csvMapping").innerHTML = "";
      $("#csvMapping").setAttribute("hidden", "");
    }
    if ($("#csvResult")) {
      $("#csvResult").innerHTML = "";
      $("#csvResult").setAttribute("hidden", "");
    }
    const button = $("#btnImportCsvNow");
    if (button) {
      button.disabled = true;
      button.textContent = "Import 0 leads";
    }
  },

  async handleCSVUpload(file) {
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".csv")) {
      showToast("Please choose a CSV file");
      return;
    }

    const text = await file.text();
    const lines = text.split(/\r?\n/).filter((line) => line.trim());
    if (lines.length < 2) {
      showToast("CSV needs a header row and at least one lead");
      return;
    }

    const headers = this.parseCSVLine(lines[0]);
    const rows = lines.slice(1).map((line) => this.parseCSVLine(line));
    this.csv = {
      headers,
      rows,
      mappings: Object.fromEntries(headers.map((header, index) => [index, this.detectCSVField(header)])),
    };

    $("#csvFileName").textContent = `${file.name} - ${rows.length} ${rows.length === 1 ? "row" : "rows"}`;
    this.renderCSVPreview();
    this.renderCSVMapping();
  },

  parseCSVLine(line) {
    return line.split(",").map((cell) => cell.trim().replace(/^"|"$/g, ""));
  },

  detectCSVField(header) {
    const value = header.toLowerCase().trim();
    if (value.includes("domain") || value.includes("website") || value.includes("url")) return "company_domain";
    if (value.includes("campaign")) return "campaign";
    return "skip";
  },

  renderCSVPreview() {
    const preview = $("#csvPreview");
    if (!preview) return;
    const rows = this.csv.rows.slice(0, 3);
    preview.innerHTML = `
      <h3>Preview</h3>
      <div class="csv-preview-table-wrap">
        <table>
          <thead><tr>${this.csv.headers.map((header) => `<th>${escapeHtml(header)}</th>`).join("")}</tr></thead>
          <tbody>
            ${rows
              .map(
                (row) =>
                  `<tr>${this.csv.headers
                    .map((_, index) => `<td>${escapeHtml(row[index] || "")}</td>`)
                    .join("")}</tr>`,
              )
              .join("")}
          </tbody>
        </table>
      </div>
    `;
    preview.removeAttribute("hidden");
  },

  renderCSVMapping() {
    const mapping = $("#csvMapping");
    if (!mapping) return;
    mapping.innerHTML = `
      <h3>Map columns</h3>
      <div class="csv-mapping-list">
        ${this.csv.headers
          .map(
            (header, index) => `
              <label>
                <span>${escapeHtml(header)}</span>
                <select data-csv-index="${index}">
                  ${CSV_FIELD_OPTIONS.map(
                    ([value, label]) =>
                      `<option value="${escapeHtml(value)}"${this.csv.mappings[index] === value ? " selected" : ""}>${escapeHtml(label)}</option>`,
                  ).join("")}
                </select>
              </label>
            `,
          )
          .join("")}
      </div>
    `;
    mapping.removeAttribute("hidden");
    mapping.querySelectorAll("select[data-csv-index]").forEach((select) => {
      select.addEventListener("change", () => {
        this.csv.mappings[select.dataset.csvIndex] = select.value;
        this.updateCSVImportButton();
      });
    });
    this.updateCSVImportButton();
  },

  updateCSVImportButton() {
    const count = this.mappedCSVLeads().length;
    const button = $("#btnImportCsvNow");
    if (!button) return;
    button.disabled = count === 0;
    button.textContent = `Import ${count} ${count === 1 ? "company" : "companies"}`;
  },

  downloadTemplate() {
    const blob = new Blob([CSV_TEMPLATE], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "proscout-leads-template.csv";
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  },

  campaignIdByName(name) {
    if (!name) return null;
    const target = String(name).trim().toLowerCase();
    const match = this.campaigns.find((campaign) => campaign.name.toLowerCase() === target);
    return match ? match.id : null;
  },

  mappedCSVLeads() {
    return this.csv.rows
      .map((row) => {
        let domain = null;
        let campaignName = null;
        Object.entries(this.csv.mappings).forEach(([index, field]) => {
          const value = blankToNull(row[Number(index)]);
          if (!value) return;
          if (field === "company_domain") domain = this.normalizeDomainInput(value);
          if (field === "campaign") campaignName = value;
        });
        if (!domain) return null;
        const lead = { company_domain: domain };
        const campaignId = this.campaignIdByName(campaignName);
        if (campaignId) lead.campaign_id = campaignId;
        return lead;
      })
      .filter(Boolean);
  },

  async importCSV() {
    const leads = this.mappedCSVLeads();
    if (!leads.length) {
      showToast("Map a Domain column before importing");
      return;
    }

    const button = $("#btnImportCsvNow");
    if (button) {
      button.disabled = true;
      button.textContent = `Importing... 0 / ${leads.length}`;
    }

    try {
      const result = await apiFetch("/leads/bulk", {
        method: "POST",
        body: JSON.stringify({ leads }),
      });
      if (button) button.textContent = `Importing... ${leads.length} / ${leads.length}`;
      const resultBox = $("#csvResult");
      if (resultBox) {
        resultBox.innerHTML = `<strong>&check; ${escapeHtml(result.imported)} imported, ${escapeHtml(result.skipped)} skipped (duplicates)</strong>`;
        if (result.errors?.length) {
          resultBox.innerHTML += `<small>${escapeHtml(result.errors.slice(0, 3).join("; "))}</small>`;
        }
        resultBox.removeAttribute("hidden");
      }
      await this.load();
      showToast(`${result.imported} ${result.imported === 1 ? "company" : "companies"} added to pipeline`);
    } catch (error) {
      showToast(error.message);
      const resultBox = $("#csvResult");
      if (resultBox) {
        resultBox.textContent = error.message;
        resultBox.removeAttribute("hidden");
      }
    } finally {
      this.updateCSVImportButton();
    }
  },

  timeAgo(dateString) {
    const date = new Date(dateString);
    if (Number.isNaN(date.getTime())) return "";
    const seconds = Math.max(0, Math.floor((Date.now() - date.getTime()) / 1000));
    if (seconds < 60) return "just now";
    const minutes = Math.floor(seconds / 60);
    if (minutes < 60) return `${minutes} ${minutes === 1 ? "minute" : "minutes"} ago`;
    const hours = Math.floor(minutes / 60);
    if (hours < 24) return `${hours} ${hours === 1 ? "hour" : "hours"} ago`;
    const days = Math.floor(hours / 24);
    if (days < 7) return `${days} ${days === 1 ? "day" : "days"} ago`;
    return date.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
  },

  init() {
    if (!this.initialized) {
      const debouncedSearch = debounce((value) => this.setFilter("search", value.trim()), 300);
      $("#btnAddLead")?.addEventListener("click", () => this.openAddModal());
      $("#btnFirstLead")?.addEventListener("click", () => this.openAddModal());
      $("#btnImportCsv")?.addEventListener("click", () => this.openCSVModal());
      $("#leadSearch")?.addEventListener("input", (event) => debouncedSearch(event.target.value));
      $("#leadCampaignFilter")?.addEventListener("change", (event) =>
        this.setFilter("campaign_id", event.target.value),
      );
      $("#leadStatusFilter")?.addEventListener("change", (event) =>
        this.setFilter("status", event.target.value),
      );
      $("#leadClearFilters")?.addEventListener("click", () => this.clearFilters());
      $("#leadPrevPage")?.addEventListener("click", () => this.prevPage());
      $("#leadNextPage")?.addEventListener("click", () => this.nextPage());
      $("#btnCloseLeadModal")?.addEventListener("click", () => this.closeModal("#leadModal"));
      $("#btnCancelLead")?.addEventListener("click", () => this.closeModal("#leadModal"));
      $("#leadForm")?.addEventListener("submit", (event) => {
        event.preventDefault();
        this.save();
      });
      $("#leadNoteToggle")?.addEventListener("click", () => this.toggleNoteField());
      $("#btnDownloadTemplate")?.addEventListener("click", () => this.downloadTemplate());
      $("#leadDomain")?.addEventListener("blur", () => this.checkCompanyExists());
      $("#leadPanelOverlay")?.addEventListener("click", () => this.closePanel());
      $("#btnCloseLeadPanel")?.addEventListener("click", () => this.closePanel());
      $$(".lead-tab").forEach((tab) => {
        tab.addEventListener("click", () => this.setPanelTab(tab.dataset.leadTab));
      });
      $("#btnCancelLeadDelete")?.addEventListener("click", () => this.hideDeleteBar());
      $("#btnConfirmLeadDelete")?.addEventListener("click", () => this.confirmDelete());
      $("#btnCloseCsvModal")?.addEventListener("click", () => this.closeModal("#csvModal"));
      $("#btnCancelCsv")?.addEventListener("click", () => this.closeModal("#csvModal"));
      $("#btnImportCsvNow")?.addEventListener("click", () => this.importCSV());

      ["#leadModal", "#csvModal"].forEach((selector) => {
        $(selector)?.addEventListener("click", (event) => {
          if (event.target === event.currentTarget) this.closeModal(selector);
        });
      });

      const dropZone = $("#csvDropZone");
      const fileInput = $("#csvFileInput");
      dropZone?.addEventListener("click", () => fileInput?.click());
      fileInput?.addEventListener("change", (event) => this.handleCSVUpload(event.target.files?.[0]));
      ["dragenter", "dragover"].forEach((eventName) => {
        dropZone?.addEventListener(eventName, (event) => {
          event.preventDefault();
          dropZone.classList.add("is-dragging");
        });
      });
      ["dragleave", "drop"].forEach((eventName) => {
        dropZone?.addEventListener(eventName, (event) => {
          event.preventDefault();
          dropZone.classList.remove("is-dragging");
        });
      });
      dropZone?.addEventListener("drop", (event) => this.handleCSVUpload(event.dataTransfer.files?.[0]));

      document.addEventListener("keydown", (event) => {
        if (event.key !== "Escape") return;
        this.closePanel();
        this.closeModal("#leadModal");
        this.closeModal("#csvModal");
        this.hideDeleteBar();
      });

      this.initialized = true;
    }

    this.loadCampaignsForFilter().finally(() => this.load());
  },
};

// ---------------------------------------------------------------- Email sending

const SENT_MESSAGE_STATUSES = ["sent", "delivered", "opened", "clicked", "replied", "bounced", "complained", "failed"];

function isSentMessage(message) {
  return SENT_MESSAGE_STATUSES.includes(message?.status);
}

const MESSAGE_TRACKING_PILLS = {
  sent: ["sent", "Sent"],
  delivered: ["delivered", "Delivered"],
  opened: ["opened", "Opened"],
  clicked: ["clicked", "Clicked"],
  replied: ["clicked", "Replied"],
  bounced: ["problem", "Bounced"],
  complained: ["problem", "Spam complaint"],
  failed: ["problem", "Failed"],
};

function messageStatusPill(message) {
  if (isSentMessage(message)) {
    const [cls, label] = MESSAGE_TRACKING_PILLS[message.status] || MESSAGE_TRACKING_PILLS.sent;
    return `<span class="msg-status ${cls}">${label}</span>`;
  }
  if (message?.status === "cancelled") return '<span class="msg-status cancelled">Cancelled</span>';
  if (message?.status === "approved") {
    return `<span class="msg-status approved">${Number(message.step || 0) >= 1 ? "Approved" : "Selected"}</span>`;
  }
  return '<span class="msg-status draft">Draft</span>';
}

const OPENS_TOOLTIP = "Opens can be triggered by email apps and security scanners; treat them as a rough signal.";

function trackingTime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const time = date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const sameDay = date.toDateString() === new Date().toDateString();
  return sameDay ? time : `${date.toLocaleDateString([], { month: "short", day: "numeric" })} ${time}`;
}

function deliveryLine(message) {
  const parts = [];
  if (message.sent_at) parts.push(`<span>Sent ${escapeHtml(trackingTime(message.sent_at))}</span>`);
  if (message.delivered_at) parts.push(`<span>Delivered ${escapeHtml(trackingTime(message.delivered_at))}</span>`);
  if (message.opened_at) {
    const count = Number(message.open_count || 0);
    parts.push(
      `<span class="msg-track-opened" title="${escapeHtml(OPENS_TOOLTIP)}">Opened ${escapeHtml(trackingTime(message.opened_at))}${count > 1 ? ` (${count}x)` : ""}</span>`
    );
  }
  if (message.clicked_at) {
    const count = Number(message.click_count || 0);
    parts.push(`<span>Clicked ${escapeHtml(trackingTime(message.clicked_at))}${count > 1 ? ` (${count}x)` : ""}</span>`);
  }
  return parts.length ? `<p class="msg-track-line">${parts.join('<span class="msg-track-sep"> - </span>')}</p>` : "";
}

function deliveryProblem(message) {
  if (message.status === "bounced") {
    const kind = message.bounce_type === "hard" ? " (hard)" : "";
    return `<p class="msg-track-problem">Bounced${kind}${message.bounce_message ? `: ${escapeHtml(message.bounce_message)}` : ""}</p>`;
  }
  if (message.status === "complained") return '<p class="msg-track-problem">Marked as spam</p>';
  if (message.status === "failed") {
    const reason = message.bounce_message || message.send_error || "Resend could not deliver this email";
    return `<p class="msg-track-problem">Failed: ${escapeHtml(reason)}</p>`;
  }
  if (message.bounce_type && message.bounce_type !== "hard" && isSentMessage(message)) {
    return `<p class="msg-track-soft">Soft bounce (${escapeHtml(message.bounce_type)})${message.bounce_message ? `: ${escapeHtml(message.bounce_message)}` : ""}. Resend may retry.</p>`;
  }
  return "";
}

function engagementText(message) {
  if (!isSentMessage(message)) return "";
  const opens = Number(message.open_count || 0);
  const clicks = Number(message.click_count || 0);
  const bits = [];
  if (opens) bits.push(`${opens} open${opens === 1 ? "" : "s"}`);
  if (clicks) bits.push(`${clicks} click${clicks === 1 ? "" : "s"}`);
  return bits.join(", ");
}

const SIMULATED_EVENTS = [
  ["delivered", "Delivered"],
  ["opened", "Opened"],
  ["clicked", "Clicked"],
  ["bounced_hard", "Hard bounce"],
  ["bounced_soft", "Soft bounce"],
  ["complained", "Spam complaint"],
];

function simulateControls(message) {
  if (!SequenceConfig.value?.dev_mode || !message.provider_message_id) return "";
  const id = escapeHtml(message.id);
  return `
    <div class="msg-sim" data-sim-for="${id}">
      <select class="msg-sim-event" aria-label="Simulate event">
        ${SIMULATED_EVENTS.map(([value, label]) => `<option value="${value}">${label}</option>`).join("")}
      </select>
      <label class="msg-sim-live"><input type="checkbox" class="msg-sim-treat-live" /> Treat as live</label>
      <button class="seq-dev-link" type="button" data-msg-action="simulate" data-id="${id}">Simulate event</button>
    </div>
  `;
}

function messageStepLabel(message) {
  const step = Number(message?.step || 0);
  return step >= 1 ? `Follow-up ${step}` : "Initial";
}

const EmailState = {
  status: null,
  webhook: null,
  stats: null,

  async load() {
    const [status, webhook, stats] = await Promise.all([
      apiFetch("/email/status", { method: "GET" }).catch(() => null),
      apiFetch("/email/webhook-status", { method: "GET" }).catch(() => null),
      apiFetch("/email/stats?days=30&mode=all", { method: "GET" }).catch(() => null),
    ]);
    this.status = status;
    this.webhook = webhook;
    this.stats = stats;
    if (this.status?.configured) {
      window.markIntegrationConnected("gmail");
      const label = document.querySelector('[data-integration="gmail"] strong');
      if (label) label.textContent = "Email";
    }
    EmailSettings.render();
    return this.status;
  },
};

const EmailSettings = {
  render() {
    const card = $("#emailSettingsCard");
    if (!card) return;
    const status = EmailState.status;
    if (!status) {
      card.innerHTML = '<p class="email-settings-muted">Email status unavailable. Is the API running?</p>';
      return;
    }
    const isLive = status.mode === "live";
    const used = Number(status.sent_today || 0);
    const limit = Number(status.daily_limit || 0);
    const percent = limit ? Math.min(100, (used / limit) * 100) : 100;
    const blockers = status.live_blockers || [];
    card.innerHTML = `
      <div class="email-settings-head">
        <strong>Email</strong>
        <span class="email-mode-badge ${isLive ? "live" : "test"}">${isLive ? "LIVE" : "TEST"}</span>
        <small>via Resend</small>
      </div>
      ${
        status.configured
          ? ""
          : '<p class="email-settings-warn">Not configured: add RESEND_API_KEY to .env</p>'
      }
      <div class="email-settings-row"><span>From</span><strong>${escapeHtml(status.from || "Not set")}</strong></div>
      <div class="email-settings-usage">
        <div class="email-settings-row"><span>Sent today</span><strong>${escapeHtml(used)} / ${escapeHtml(limit)}</strong></div>
        <div class="progress-bar" aria-hidden="true"><span style="width:${percent}%"></span></div>
      </div>
      ${
        isLive
          ? ""
          : `<p class="email-settings-line">Test mode: all emails go to ${escapeHtml(status.test_recipient || "TEST_EMAIL_RECIPIENT (not set)")}</p>`
      }
      ${
        blockers.length
          ? `<div class="email-settings-blockers"><span>Live mode blockers</span><ul>${blockers
              .map((item) => `<li>${escapeHtml(item)}</li>`)
              .join("")}</ul></div>`
          : ""
      }
      <small class="email-settings-muted">Read-only. Change these in .env and restart the server.</small>
      ${this.trackingBlock()}
    `;
    this.wire(card);
  },

  wire(card) {
    if (card.dataset.wired) return;
    card.dataset.wired = "1";
    card.addEventListener("click", async (event) => {
      const button = event.target.closest("[data-copy-webhook-url]");
      if (!button) return;
      try {
        await navigator.clipboard.writeText(button.dataset.copyWebhookUrl);
        showToast("Endpoint URL copied");
      } catch {
        showToast("Could not copy. Select the URL and copy it manually.", null, { error: true });
      }
    });
  },

  percent(value) {
    return value === null || value === undefined ? "-" : `${Math.round(Number(value) * 1000) / 10}%`;
  },

  trackingBlock() {
    const webhook = EmailState.webhook;
    const stats = EmailState.stats;
    let statusLine = '<p class="email-track-status is-off">Tracking status unavailable</p>';
    if (webhook) {
      if (!webhook.configured) {
        statusLine = '<p class="email-track-status is-off">Secret not set</p>';
      } else if (webhook.last_event_at) {
        statusLine = `<p class="email-track-status is-on">Receiving events, last ${escapeHtml(Leads.timeAgo(webhook.last_event_at))}</p>`;
      } else {
        statusLine = '<p class="email-track-status is-waiting">No events received yet</p>';
      }
    }
    const errorLine = webhook?.last_error
      ? `<p class="email-track-error">${escapeHtml(webhook.last_error)}</p>`
      : "";
    const url = webhook?.endpoint_url || "";
    const isLocal = /\/\/(localhost|127\.0\.0\.1|0\.0\.0\.0)(:|\/)/.test(url);
    const urlRow = url
      ? `<div class="email-track-url"><code>${escapeHtml(url)}</code><button class="btn-ghost" type="button" data-copy-webhook-url="${escapeHtml(url)}">Copy</button></div>
         ${isLocal ? '<p class="email-track-local">Resend cannot reach localhost. Start a tunnel and set APP_BASE_URL in .env to its public URL.</p>' : ""}`
      : "";
    const statCells = stats
      ? [
          ["Sent", stats.sent],
          ["Delivered", stats.delivered],
          ["Opened", stats.opened],
          ["Bounced", stats.bounced],
          ["Complained", stats.complained],
        ]
          .map(([label, value]) => `<div class="email-track-stat"><strong>${escapeHtml(value ?? 0)}</strong><span>${label}</span></div>`)
          .join("")
      : "";
    const rates = stats
      ? `<p class="email-track-rates">Last 30 days: delivery ${this.percent(stats.rates?.delivery)}, <span title="${escapeHtml(OPENS_TOOLTIP)}">open ${this.percent(stats.rates?.open)}</span>, bounce ${this.percent(stats.rates?.bounce)}</p>`
      : "";
    return `
      <div class="email-track">
        <div class="email-track-head"><strong>Delivery tracking</strong></div>
        ${statusLine}
        ${errorLine}
        ${urlRow}
        <ol class="email-track-steps">
          <li>Expose the app on a public URL (for example a tunnel such as ngrok).</li>
          <li>In Resend, open Webhooks and click Add endpoint, using the URL above.</li>
          <li>Select the email events (delivered, opened, clicked, bounced, complained, failed, suppressed).</li>
          <li>Copy the signing secret into RESEND_WEBHOOK_SECRET in .env and restart.</li>
        </ol>
        ${statCells ? `<div class="email-track-stats">${statCells}</div>` : ""}
        ${rates}
        <small class="email-settings-muted">In live mode, hard bounces and spam complaints are suppressed automatically.</small>
      </div>
    `;
  },
};

const SLACK_EVENT_LABELS = {
  email_sent: "Email sent",
  followup_ready: "Follow-up ready for approval",
  outcome: "Reply, meeting booked or lead lost",
  unsubscribed: "Contact unsubscribed",
  send_problem: "Email could not be sent",
};

/* One-click Connect (OAuth sign-in) for Slack, HubSpot and Notion. When the server has the
   provider's client id and secret, the card shows "Connect with X"; pasting a token stays
   available under a "Use ... instead" link. */
const OAUTH_NOTES = {
  slack: "You'll sign in to Slack and pick the channel for alerts. Nothing to copy or paste.",
  hubspot: "You'll sign in to HubSpot and approve access. Proscout renews the connection automatically.",
  notion: "You'll sign in to Notion and choose which pages Proscout can read.",
};

const OAuthConnect = {
  providers: null,
  starting: null,
  manualOpen: {},

  async load() {
    try {
      this.providers = await apiFetch("/oauth/providers");
    } catch {
      this.providers = {};
    }
    SlackSettings.render();
    HubSpotSettings.render();
    NotionSettings.render();
  },

  block(provider, manualSummary, manualHtml) {
    const info = this.providers?.[provider];
    if (!info) return manualHtml; // still loading, or the server is older
    if (info.ready) {
      const busy = this.starting === provider;
      return `
        <div class="oauth-connect">
          <button class="btn-filled oauth-btn" type="button" data-oauth-connect="${provider}" ${busy ? "disabled" : ""}>
            ${busy ? '<span class="btn-spinner"></span>Opening ' + escapeHtml(info.label) + "..." : "Connect with " + escapeHtml(info.label)}
          </button>
          <p class="oauth-note">${escapeHtml(OAUTH_NOTES[provider] || "")}</p>
        </div>
        <details class="oauth-manual" data-oauth-manual="${provider}" ${this.manualOpen[provider] ? "open" : ""}><summary>${escapeHtml(manualSummary)}</summary>${manualHtml}</details>`;
    }
    return `${manualHtml}
      <details class="oauth-setup">
        <summary>Turn on one-click Connect with ${escapeHtml(info.label)}</summary>
        <p>${escapeHtml(info.problem || "")}</p>
        <p>${escapeHtml(info.setup_help)} <a href="${escapeHtml(info.setup_url)}" target="_blank" rel="noopener noreferrer">Open ${escapeHtml(info.label)} developer settings</a></p>
        <div class="oauth-redirect"><code>${escapeHtml(info.redirect_uri)}</code>
          <button class="btn-ghost" type="button" data-oauth-copy="${escapeHtml(info.redirect_uri)}">Copy</button></div>
      </details>`;
  },

  async start(provider) {
    this.starting = provider;
    this.rerender(provider);
    try {
      const { url } = await apiFetch(`/oauth/${provider}/start`, { method: "POST" });
      window.location.assign(url);
    } catch (error) {
      this.starting = null;
      this.rerender(provider);
      showToast(error.message, null, { error: true });
    }
  },

  rerender(provider) {
    ({ slack: SlackSettings, hubspot: HubSpotSettings, notion: NotionSettings })[provider]?.render();
  },

  /* The provider sends the browser back to console.html?connected=slack (or ?oauth_error=...). */
  handleReturn() {
    const q = new URLSearchParams(window.location.search);
    const connected = q.get("connected");
    const error = q.get("oauth_error");
    if (!connected && !error) return;
    const label = { slack: "Slack", hubspot: "HubSpot", notion: "Notion" }[connected || q.get("provider")] || "The integration";
    if (connected) showToast(`${label} connected`);
    else showToast(`${label}: ${error}`, null, { error: true });
    window.history.replaceState(null, "", window.location.pathname);
    setSection("settings");
    setSettingsPanel("integrations");
  },
};

// Keep "Use a token instead" open across re-renders (toggle doesn't bubble, so capture it).
document.addEventListener("toggle", (event) => {
  const key = event.target?.dataset?.oauthManual;
  if (key) OAuthConnect.manualOpen[key] = event.target.open;
}, true);

document.addEventListener("click", (event) => {
  const connect = event.target.closest("[data-oauth-connect]");
  if (connect) OAuthConnect.start(connect.dataset.oauthConnect);
  const copy = event.target.closest("[data-oauth-copy]");
  if (copy) {
    navigator.clipboard?.writeText(copy.dataset.oauthCopy).then(() => showToast("Copied"), () => {});
  }
});

const SlackSettings = {
  status: null,
  loadFailed: false,
  draftUrl: "",
  connectError: "",
  connecting: false,
  testing: false,
  confirmingDisconnect: false,
  initialized: false,

  async load() {
    this.init();
    try {
      this.status = await apiFetch("/integrations/slack", { method: "GET" });
      this.loadFailed = false;
      window.setIntegrationConnected("slack", this.status.connected);
    } catch {
      this.status = null;
      this.loadFailed = true;
    }
    this.render();
  },

  init() {
    if (this.initialized) return;
    const card = $("#slackSettingsCard");
    if (!card) return;
    this.initialized = true;

    card.addEventListener("input", (event) => {
      if (event.target.id === "slackWebhookInput") this.draftUrl = event.target.value;
    });
    card.addEventListener("keydown", (event) => {
      if (event.target.id === "slackWebhookInput" && event.key === "Enter") {
        event.preventDefault();
        this.connect();
      }
    });
    card.addEventListener("change", (event) => {
      const name = event.target.dataset.slackEvent;
      if (name) this.saveEvent(name, event.target.checked, event.target);
    });
    card.addEventListener("click", (event) => {
      const action = event.target.closest("[data-slack-action]")?.dataset.slackAction;
      if (action === "connect") this.connect();
      if (action === "test") this.sendTest();
      if (action === "ask-disconnect") { this.confirmingDisconnect = true; this.render(); }
      if (action === "cancel-disconnect") { this.confirmingDisconnect = false; this.render(); }
      if (action === "disconnect") this.disconnect();
    });
  },

  async connect() {
    const url = this.draftUrl.trim();
    if (!url) {
      this.connectError = "Paste your Slack webhook URL first.";
      this.render();
      return;
    }
    this.connecting = true;
    this.connectError = "";
    this.render();
    try {
      this.status = await apiFetch("/integrations/slack", {
        method: "PUT",
        body: JSON.stringify({ webhook_url: url }),
      });
      this.draftUrl = "";
      window.setIntegrationConnected("slack", this.status.connected);
      showToast("Slack connected");
    } catch (error) {
      this.connectError = error.message;
    } finally {
      this.connecting = false;
      this.render();
    }
  },

  async saveEvent(name, checked, input) {
    input.disabled = true;
    try {
      this.status = await apiFetch("/integrations/slack", {
        method: "PUT",
        body: JSON.stringify({ events: { [name]: checked } }),
      });
    } catch (error) {
      input.checked = !checked;
      showToast(`Could not save: ${error.message}`, null, { error: true });
    } finally {
      input.disabled = false;
    }
  },

  async sendTest() {
    this.testing = true;
    this.render();
    try {
      const result = await apiFetch("/integrations/slack/test", { method: "POST" });
      if (result.ok) showToast("Check your Slack channel");
      else showToast(result.error || "Slack did not accept the test message", null, { error: true });
    } catch (error) {
      showToast(error.message, null, { error: true });
    } finally {
      this.testing = false;
      this.render();
    }
  },

  async disconnect() {
    try {
      await apiFetch("/integrations/slack", { method: "DELETE" });
      this.status = { connected: false, webhook_masked: null, events: {} };
      window.setIntegrationConnected("slack", false);
      showToast("Slack disconnected");
    } catch (error) {
      showToast(error.message, null, { error: true });
    } finally {
      this.confirmingDisconnect = false;
      this.render();
    }
  },

  render() {
    const card = $("#slackSettingsCard");
    if (!card) return;
    if (this.loadFailed) {
      card.innerHTML = '<p class="email-settings-muted">Slack status unavailable. Is the API running?</p>';
      return;
    }
    if (!this.status) return;

    if (!this.status.connected) {
      card.innerHTML = `
        <div class="email-settings-head"><strong>Slack</strong><small>Pipeline alerts in your channel</small></div>
        ${OAuthConnect.block("slack", "Use a webhook URL instead", `
        <ol class="slack-steps">
          <li>Create a Slack app from scratch at <a href="https://api.slack.com/apps?new_app=1" target="_blank" rel="noopener noreferrer">api.slack.com/apps</a>.</li>
          <li>Turn on <strong>Incoming Webhooks</strong>, then add a webhook to your channel.</li>
          <li>Copy the webhook URL and paste it below.</li>
        </ol>
        <div class="slack-connect">
          <label for="slackWebhookInput">Webhook URL</label>
          <div class="slack-connect-row">
            <input id="slackWebhookInput" type="url" autocomplete="off" spellcheck="false"
              placeholder="https://hooks.slack.com/services/..." value="${escapeHtml(this.draftUrl)}"
              ${this.connecting ? "disabled" : ""} aria-describedby="slackConnectError" />
            <button class="btn-filled" type="button" data-slack-action="connect" ${this.connecting ? "disabled" : ""}>
              ${this.connecting ? '<span class="btn-spinner"></span>Connecting' : "Connect"}
            </button>
          </div>
          <p class="field-error" id="slackConnectError" role="alert">${escapeHtml(this.connectError)}</p>
        </div>
        `)}
      `;
      return;
    }

    const events = this.status.events || {};
    card.innerHTML = `
      <div class="email-settings-head">
        <strong>Slack</strong>
        <span class="email-mode-badge connected">Connected</span>
      </div>
      ${this.status.via_oauth
        ? `<div class="email-settings-row"><span>Channel</span><strong>${escapeHtml(this.status.channel || "Your channel")}${this.status.team_name ? ` in ${escapeHtml(this.status.team_name)}` : ""}</strong></div>
           <div class="email-settings-row"><span>Connected with</span><strong>Slack sign-in</strong></div>`
        : `<div class="email-settings-row"><span>Webhook</span><strong>${escapeHtml(this.status.webhook_masked || "")}</strong></div>`}
      <fieldset class="slack-events">
        <legend>Send an alert when</legend>
        ${Object.entries(SLACK_EVENT_LABELS)
          .map(
            ([name, label]) => `
          <label><input type="checkbox" data-slack-event="${name}" ${events[name] !== false ? "checked" : ""} />${escapeHtml(label)}</label>`
          )
          .join("")}
      </fieldset>
      ${
        this.confirmingDisconnect
          ? `<div class="slack-confirm" role="group" aria-label="Confirm disconnect">
              <span>Disconnect Slack? Alerts will stop.</span>
              <button class="btn-danger" type="button" data-slack-action="disconnect">Disconnect</button>
              <button class="btn-ghost" type="button" data-slack-action="cancel-disconnect">Cancel</button>
            </div>`
          : `<div class="slack-actions">
              <button class="btn-outline" type="button" data-slack-action="test" ${this.testing ? "disabled" : ""}>
                ${this.testing ? '<span class="btn-spinner"></span>Sending' : "Send test message"}
              </button>
              <button class="btn-ghost" type="button" data-slack-action="ask-disconnect">Disconnect</button>
            </div>`
      }
    `;
  },
};

const HUBSPOT_SCOPES = [
  "crm.objects.contacts.read",
  "crm.objects.contacts.write",
  "crm.objects.companies.read",
  "crm.objects.companies.write",
  "crm.objects.deals.read",
  "crm.objects.deals.write",
  "crm.schemas.contacts.read",
  "crm.schemas.companies.read",
  "crm.schemas.deals.read",
];

const HubSpotSettings = {
  status: null,
  loadFailed: false,
  draftToken: "",
  connectError: "",
  connecting: false,
  testing: false,
  confirmingDisconnect: false,
  initialized: false,

  get connected() {
    return Boolean(this.status?.connected);
  },

  async load() {
    this.init();
    try {
      this.status = await apiFetch("/integrations/hubspot", { method: "GET" });
      this.loadFailed = false;
      window.setIntegrationConnected("hubspot", this.status.connected);
    } catch {
      this.status = null;
      this.loadFailed = true;
    }
    this.render();
    LeadHubspot.refresh();
  },

  init() {
    if (this.initialized) return;
    const card = $("#hubspotSettingsCard");
    if (!card) return;
    this.initialized = true;

    card.addEventListener("input", (event) => {
      if (event.target.id === "hubspotTokenInput") this.draftToken = event.target.value;
    });
    card.addEventListener("keydown", (event) => {
      if (event.target.id === "hubspotTokenInput" && event.key === "Enter") {
        event.preventDefault();
        this.connect();
      }
    });
    card.addEventListener("change", (event) => {
      const option = event.target.dataset.hubspotOption;
      if (option) this.saveOption(option, event.target.checked, event.target);
    });
    card.addEventListener("click", (event) => {
      const action = event.target.closest("[data-hubspot-action]")?.dataset.hubspotAction;
      if (action === "connect") this.connect();
      if (action === "copy-scopes") this.copyScopes();
      if (action === "test") this.testConnection();
      if (action === "ask-disconnect") { this.confirmingDisconnect = true; this.render(); }
      if (action === "cancel-disconnect") { this.confirmingDisconnect = false; this.render(); }
      if (action === "disconnect") this.disconnect();
    });
  },

  async connect() {
    const token = this.draftToken.trim();
    if (!token) {
      this.connectError = "Paste your HubSpot access token first.";
      this.render();
      return;
    }
    this.connecting = true;
    this.connectError = "";
    this.render();
    try {
      this.status = await apiFetch("/integrations/hubspot", {
        method: "PUT",
        body: JSON.stringify({ access_token: token }),
      });
      this.draftToken = "";
      window.setIntegrationConnected("hubspot", this.status.connected);
      showToast("HubSpot connected");
      LeadHubspot.refresh();
    } catch (error) {
      this.connectError = error.message;
    } finally {
      this.connecting = false;
      this.render();
    }
  },

  async copyScopes() {
    try {
      await navigator.clipboard.writeText(HUBSPOT_SCOPES.join("\n"));
      showToast("Scopes copied");
    } catch {
      showToast("Select the scopes and copy them by hand", null, { error: true });
    }
  },

  async saveOption(name, checked, input) {
    input.disabled = true;
    try {
      this.status = await apiFetch("/integrations/hubspot", {
        method: "PATCH",
        body: JSON.stringify({ [name]: checked }),
      });
    } catch (error) {
      input.checked = !checked;
      showToast(`Could not save: ${error.message}`, null, { error: true });
    } finally {
      input.disabled = false;
    }
  },

  async testConnection() {
    this.testing = true;
    this.render();
    try {
      this.status = await apiFetch("/integrations/hubspot/test", { method: "POST" });
      const missing = this.status.missing_scopes || [];
      if (missing.length) showToast(`Connected, but ${missing.length} scope${missing.length === 1 ? " is" : "s are"} missing`, null, { error: true });
      else showToast("HubSpot connection works");
    } catch (error) {
      showToast(error.message, null, { error: true });
    } finally {
      this.testing = false;
      this.render();
    }
  },

  async disconnect() {
    try {
      await apiFetch("/integrations/hubspot", { method: "DELETE" });
      this.status = { connected: false };
      window.setIntegrationConnected("hubspot", false);
      showToast("HubSpot disconnected");
      LeadHubspot.refresh();
    } catch (error) {
      showToast(error.message, null, { error: true });
    } finally {
      this.confirmingDisconnect = false;
      this.render();
    }
  },

  scopesLine() {
    const s = this.status;
    if (!s.scopes_checked) {
      return '<p class="hubspot-scopes muted">HubSpot does not report a service key\'s scopes. Make sure all 9 scopes were added to the key.</p>';
    }
    const missing = s.missing_scopes || [];
    if (!missing.length) return '<p class="hubspot-scopes ok">All 9 scopes present</p>';
    return `<p class="hubspot-scopes warn">Missing: ${missing.map((name) => `<code>${escapeHtml(name)}</code>`).join(", ")}</p>`;
  },

  pipelineLine() {
    const p = this.status.pipeline;
    if (!p) {
      return '<p class="hubspot-pipeline warn">No deal pipeline found. Deals are skipped until one exists.</p>';
    }
    const lost = p.stage_lost ? escapeHtml(p.stage_lost) : "<em>not found</em>";
    return `<p class="hubspot-pipeline">New &rarr; ${escapeHtml(p.stage_new || "not found")}, Meeting booked &rarr; ${escapeHtml(p.stage_booked || "not found")}, Lost &rarr; ${lost}</p>`;
  },

  render() {
    const card = $("#hubspotSettingsCard");
    if (!card) return;
    if (this.loadFailed) {
      card.innerHTML = '<p class="email-settings-muted">HubSpot status unavailable. Is the API running?</p>';
      return;
    }
    if (!this.status) return;

    if (!this.status.connected) {
      card.innerHTML = `
        <div class="email-settings-head"><strong>HubSpot</strong><small>Log companies, contacts, deals and emails</small></div>
        ${OAuthConnect.block("hubspot", "Use an access token instead", `
        <ol class="slack-steps">
          <li>Create a developer account and a developer test account at <a href="https://developers.hubspot.com" target="_blank" rel="noopener noreferrer">developers.hubspot.com</a> and use the test account's token while Proscout is in test mode.</li>
          <li>In that account go to <strong>Development &gt; Keys &gt; Service keys</strong> and click <strong>Create service key</strong>.</li>
          <li>Click <strong>Add new scope</strong>, tick the 9 scopes below, click <strong>Update</strong>, then <strong>Create</strong>.</li>
          <li>Click the key's name, then <strong>Show</strong> and <strong>Copy</strong>, and paste it below.</li>
        </ol>
        <p class="email-settings-muted hubspot-alt">Already have a legacy private app? Its token from the <strong>Auth</strong> tab works too. (HubSpot stopped allowing new legacy apps in October 2026.)</p>
        <div class="hubspot-scope-block">
          <pre id="hubspotScopes">${HUBSPOT_SCOPES.map(escapeHtml).join("\n")}</pre>
          <button class="btn-ghost" type="button" data-hubspot-action="copy-scopes">Copy</button>
        </div>
        <div class="slack-connect">
          <label for="hubspotTokenInput">Access token</label>
          <div class="slack-connect-row">
            <input id="hubspotTokenInput" type="password" autocomplete="off" spellcheck="false"
              placeholder="pat-na1-..." value="${escapeHtml(this.draftToken)}"
              ${this.connecting ? "disabled" : ""} aria-describedby="hubspotConnectError" />
            <button class="btn-filled" type="button" data-hubspot-action="connect" ${this.connecting ? "disabled" : ""}>
              ${this.connecting ? '<span class="btn-spinner"></span>Connecting' : "Connect"}
            </button>
          </div>
          <p class="field-error" id="hubspotConnectError" role="alert">${escapeHtml(this.connectError)}</p>
        </div>
        `)}
      `;
      return;
    }

    const s = this.status;
    card.innerHTML = `
      <div class="email-settings-head">
        <strong>HubSpot</strong>
        <span class="email-mode-badge connected">Connected</span>
      </div>
      <div class="email-settings-row"><span>Account</span><strong>Hub ID ${escapeHtml(s.hub_id || "")}</strong></div>
      ${s.via_oauth
        ? `<div class="email-settings-row"><span>Connected with</span><strong>HubSpot sign-in (renews automatically)</strong></div>`
        : `<div class="email-settings-row"><span>Token</span><strong>${escapeHtml(s.token_masked || "")}</strong></div>`}
      ${this.scopesLine()}
      ${this.pipelineLine()}
      <fieldset class="slack-events">
        <legend>When Proscout sends or records an outcome</legend>
        <label><input type="checkbox" data-hubspot-option="create_deals" ${s.create_deals ? "checked" : ""} />Create deals</label>
        <label><input type="checkbox" data-hubspot-option="log_notes" ${s.log_notes ? "checked" : ""} />Log emails as notes</label>
      </fieldset>
      ${
        this.confirmingDisconnect
          ? `<div class="slack-confirm" role="group" aria-label="Confirm disconnect">
              <span>Disconnect HubSpot? Syncing will stop.</span>
              <button class="btn-danger" type="button" data-hubspot-action="disconnect">Disconnect</button>
              <button class="btn-ghost" type="button" data-hubspot-action="cancel-disconnect">Cancel</button>
            </div>`
          : `<div class="slack-actions">
              <button class="btn-outline" type="button" data-hubspot-action="test" ${this.testing ? "disabled" : ""}>
                ${this.testing ? '<span class="btn-spinner"></span>Testing' : "Test connection"}
              </button>
              <button class="btn-ghost" type="button" data-hubspot-action="ask-disconnect">Disconnect</button>
            </div>`
      }
      <p class="email-settings-muted">While Proscout is in test mode, sync to a HubSpot test account, not your live CRM.</p>
    `;
  },
};

// The "HubSpot" section at the end of the lead panel's Overview tab.
const LeadHubspot = {
  leadId: null,
  status: null,
  syncing: false,
  initialized: false,

  init() {
    if (this.initialized) return;
    const panel = $("#leadDetailPanel");
    if (!panel) return;
    this.initialized = true;
    panel.addEventListener("click", (event) => {
      if (event.target.closest("[data-hubspot-lead-action]")) this.sync();
    });
  },

  async open(lead) {
    this.init();
    this.leadId = lead?.id || null;
    this.status = null;
    this.syncing = false;
    this.render();
    await this.load();
  },

  // Re-check after Settings connects or disconnects HubSpot.
  refresh() {
    if (this.leadId) this.load();
  },

  async load() {
    const leadId = this.leadId;
    if (!leadId) return;
    if (HubSpotSettings.status && !HubSpotSettings.connected) {
      this.status = { connected: false };
      this.render();
      return;
    }
    try {
      const status = await apiFetch(`/leads/${leadId}/hubspot`, { method: "GET" });
      if (leadId === this.leadId) this.status = status;
    } catch {
      if (leadId === this.leadId) this.status = null;
    }
    this.render();
  },

  // renderPanel() rebuilds the Overview tab; put the section back each time.
  mount() {
    const overview = $("#leadTabOverview");
    if (!overview) return;
    if (!$("#leadHubspotSection")) {
      const section = document.createElement("section");
      section.className = "panel-section lead-hubspot";
      section.id = "leadHubspotSection";
      section.hidden = true;
      overview.appendChild(section);
    }
    this.render();
  },

  async sync() {
    const leadId = this.leadId;
    if (!leadId || this.syncing) return;
    this.syncing = true;
    this.render();
    try {
      const status = await apiFetch(`/leads/${leadId}/hubspot/sync`, { method: "POST" });
      if (leadId === this.leadId) this.status = status;
      if (status.last_error) showToast(`HubSpot sync failed: ${status.last_error}`, null, { error: true });
      else showToast("Synced to HubSpot");
    } catch (error) {
      showToast(error.message, null, { error: true });
    } finally {
      this.syncing = false;
      this.render();
    }
  },

  render() {
    const section = $("#leadHubspotSection");
    if (!section) return;
    const s = this.status;
    if (!s || !s.connected || this.leadId !== Leads.selectedLead?.id) {
      section.hidden = true;
      section.innerHTML = "";
      return;
    }
    const links = [
      ["Contact", s.contact_url],
      ["Company", s.company_url],
      ["Deal", s.deal_url],
    ]
      .filter(([, url]) => safeExternalUrl(url))
      .map(([label, url]) => `<a href="${escapeHtml(safeExternalUrl(url))}" target="_blank" rel="noopener noreferrer">${label}</a>`)
      .join("");
    const state = s.synced && s.synced_at ? `Synced ${escapeHtml(Leads.timeAgo(s.synced_at))}` : "Not synced";
    const button = (label) =>
      `<button class="btn-outline" type="button" data-hubspot-lead-action="sync" ${this.syncing ? "disabled" : ""}>${
        this.syncing ? '<span class="btn-spinner"></span>Syncing' : label
      }</button>`;

    section.hidden = false;
    section.innerHTML = `
      <h3>HubSpot</h3>
      <p class="lead-hubspot-state">${state}</p>
      ${links ? `<div class="lead-hubspot-links">${links}</div>` : ""}
      ${
        s.last_error
          ? `<p class="lead-hubspot-error" role="alert">${escapeHtml(s.last_error)}</p>${button("Retry")}`
          : button("Sync to HubSpot")
      }
    `;
  },
};

const NotionSettings = {
  status: null,
  loadFailed: false,
  draftToken: "",
  connectError: "",
  connecting: false,
  confirmingDisconnect: false,
  initialized: false,

  get connected() {
    return Boolean(this.status?.connected);
  },

  async load() {
    this.init();
    try {
      this.status = await apiFetch("/integrations/notion", { method: "GET" });
      this.loadFailed = false;
      window.setIntegrationConnected("notion", this.status.connected);
    } catch {
      this.status = null;
      this.loadFailed = true;
    }
    this.render();
    Playbooks.render();
  },

  init() {
    if (this.initialized) return;
    const card = $("#notionSettingsCard");
    if (!card) return;
    this.initialized = true;
    card.addEventListener("input", (event) => {
      if (event.target.id === "notionTokenInput") this.draftToken = event.target.value;
    });
    card.addEventListener("keydown", (event) => {
      if (event.target.id === "notionTokenInput" && event.key === "Enter") {
        event.preventDefault();
        this.connect();
      }
    });
    card.addEventListener("click", (event) => {
      const action = event.target.closest("[data-notion-action]")?.dataset.notionAction;
      if (action === "connect") this.connect();
      if (action === "ask-disconnect") { this.confirmingDisconnect = true; this.render(); }
      if (action === "cancel-disconnect") { this.confirmingDisconnect = false; this.render(); }
      if (action === "disconnect") this.disconnect();
    });
  },

  async connect() {
    const token = this.draftToken.trim();
    if (!token) {
      this.connectError = "Paste your Notion integration token first.";
      this.render();
      return;
    }
    this.connecting = true;
    this.connectError = "";
    this.render();
    try {
      this.status = await apiFetch("/integrations/notion", {
        method: "PUT",
        body: JSON.stringify({ access_token: token }),
      });
      this.draftToken = "";
      window.setIntegrationConnected("notion", this.status.connected);
      showToast("Notion connected");
      Playbooks.render();
    } catch (error) {
      this.connectError = error.message;
    } finally {
      this.connecting = false;
      this.render();
    }
  },

  async disconnect() {
    try {
      await apiFetch("/integrations/notion", { method: "DELETE" });
      this.status = { connected: false };
      window.setIntegrationConnected("notion", false);
      showToast("Notion disconnected");
      Playbooks.render();
    } catch (error) {
      showToast(error.message, null, { error: true });
    } finally {
      this.confirmingDisconnect = false;
      this.render();
    }
  },

  render() {
    const card = $("#notionSettingsCard");
    if (!card) return;
    if (this.loadFailed) {
      card.innerHTML = '<p class="email-settings-muted">Notion status unavailable. Is the API running?</p>';
      return;
    }
    if (!this.status) return;
    if (!this.status.connected) {
      card.innerHTML = `
        <div class="email-settings-head"><strong>Notion</strong><small>Playbooks and loss reports</small></div>
        ${OAuthConnect.block("notion", "Use an integration token instead", `
        <ol class="slack-steps">
          <li>Go to <a href="https://www.notion.so/my-integrations" target="_blank" rel="noopener noreferrer">notion.so/my-integrations</a> and create a <strong>New integration</strong>. To send loss reports to Notion, give it the <strong>Insert content</strong> capability.</li>
          <li>Copy the <strong>Internal Integration Token</strong>.</li>
          <li>Open your playbook page in Notion, click the <strong>...</strong> menu &gt; <strong>Connections</strong> and add your integration; it can only read pages you share, and sharing a page also shares its sub-content.</li>
        </ol>
        <div class="slack-connect">
          <label for="notionTokenInput">Integration token</label>
          <div class="slack-connect-row">
            <input id="notionTokenInput" type="password" autocomplete="off" spellcheck="false"
              placeholder="ntn_..." value="${escapeHtml(this.draftToken)}"
              ${this.connecting ? "disabled" : ""} aria-describedby="notionConnectError" />
            <button class="btn-filled" type="button" data-notion-action="connect" ${this.connecting ? "disabled" : ""}>
              ${this.connecting ? '<span class="btn-spinner"></span>Connecting' : "Connect"}
            </button>
          </div>
          <p class="field-error" id="notionConnectError" role="alert">${escapeHtml(this.connectError)}</p>
        </div>
        <p class="email-settings-muted">Proscout only writes to Notion when you send a loss report.</p>
        `)}
      `;
      return;
    }
    const s = this.status;
    card.innerHTML = `
      <div class="email-settings-head">
        <strong>Notion</strong>
        <span class="email-mode-badge connected">Connected</span>
      </div>
      <div class="email-settings-row"><span>Workspace</span><strong>${escapeHtml(s.workspace_name || s.bot_name || "Connected workspace")}</strong></div>
      ${s.via_oauth
        ? `<div class="email-settings-row"><span>Connected with</span><strong>Notion sign-in</strong></div>`
        : `<div class="email-settings-row"><span>Token</span><strong>${escapeHtml(s.token_masked || "")}</strong></div>`}
      ${notionReportsRow(s)}
      ${
        this.confirmingDisconnect
          ? `<div class="slack-confirm" role="group" aria-label="Confirm disconnect">
              <span>Disconnect Notion? Saved playbooks keep working from their stored copy.</span>
              <button class="btn-danger" type="button" data-notion-action="disconnect">Disconnect</button>
              <button class="btn-ghost" type="button" data-notion-action="cancel-disconnect">Cancel</button>
            </div>`
          : `<div class="slack-actions">
              <button class="btn-ghost" type="button" data-notion-action="ask-disconnect">Disconnect</button>
            </div>`
      }
      <p class="email-settings-muted">Proscout only writes to Notion when you send a loss report. Manage playbooks under Settings &gt; Playbooks.</p>
    `;
  },
};

const PLAYBOOK_ADD_STEPS = ["Reading your Notion page...", "Extracting value props and proof points...", "Saving playbook..."];

function plural(count, word, many = `${word}s`) {
  return `${count} ${count === 1 ? word : many}`;
}

const Playbooks = {
  items: [],
  loaded: false,
  loadFailed: false,
  busy: {},
  confirmingRemove: null,
  initialized: false,
  pages: [],
  nextCursor: null,
  searching: false,
  searchError: "",
  searchTimer: null,
  searchSeq: 0,
  adding: null,
  addStep: 0,
  addTimer: null,
  addError: "",

  async load() {
    this.init();
    try {
      this.items = (await apiFetch("/playbooks", { method: "GET" })) || [];
      this.loadFailed = false;
    } catch {
      this.loadFailed = true;
    }
    this.loaded = true;
    this.render();
  },

  init() {
    if (this.initialized) return;
    this.initialized = true;
    const onClick = (event) => {
      const el = event.target.closest("[data-playbook-action]");
      if (!el) {
        if (event.target.classList?.contains("modal-overlay")) this.closeModals();
        return;
      }
      const { playbookAction: action, id } = el.dataset;
      if (action === "open-add") this.openAdd();
      if (action === "close-add" || action === "close-preview") this.closeModals();
      if (action === "goto-integrations") setSettingsPanel("integrations");
      if (action === "add") this.add(id);
      if (action === "more") this.search(true);
      if (action === "preview") this.preview(id);
      if (action === "sync") this.sync(id);
      if (action === "ask-remove") { this.confirmingRemove = id; this.render(); }
      if (action === "cancel-remove") { this.confirmingRemove = null; this.render(); }
      if (action === "remove") this.remove(id);
    };
    ["#playbooksPanel", "#playbookAddModal", "#playbookPreviewModal"].forEach((sel) => $(sel)?.addEventListener("click", onClick));
    $("#playbookSearchInput")?.addEventListener("input", () => {
      window.clearTimeout(this.searchTimer);
      this.searchTimer = window.setTimeout(() => this.search(false), 300);
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !this.adding) this.closeModals();
    });
  },

  closeModals() {
    if (this.adding) return; // keep the progress visible until the add finishes
    $("#playbookAddModal")?.setAttribute("hidden", "");
    $("#playbookPreviewModal")?.setAttribute("hidden", "");
  },

  render() {
    const panel = $("#playbooksPanel");
    if (!panel || !this.loaded) return;
    if (this.loadFailed) {
      panel.innerHTML = '<p class="email-settings-muted">Playbooks unavailable. Is the API running?</p>';
      return;
    }
    const connected = NotionSettings.connected;
    if (!connected && !this.items.length) {
      panel.innerHTML = `
        <div class="playbooks-empty">
          <strong>Connect Notion first</strong>
          <p>Playbooks are read from a Notion page you share with Proscout.</p>
          <button class="btn-outline" type="button" data-playbook-action="goto-integrations">Go to Integrations</button>
        </div>`;
      return;
    }
    const addButton = `<button class="btn-filled" type="button" data-playbook-action="open-add" ${connected ? "" : "disabled"}>Add playbook</button>`;
    const header = `
      <div class="playbooks-toolbar">
        ${addButton}
        ${connected ? "" : '<small class="email-settings-muted">Notion is disconnected. Saved playbooks still work from their stored copy; <button class="link-button" type="button" data-playbook-action="goto-integrations">reconnect</button> to add or sync.</small>'}
      </div>`;
    const list = this.items.length
      ? this.items.map((item) => this.cardTemplate(item)).join("")
      : '<p class="email-settings-muted">No playbooks yet. Click Add playbook and pick the Notion page you shared.</p>';
    panel.innerHTML = header + `<div class="playbook-list">${list}</div>`;
  },

  cardTemplate(item) {
    const id = escapeHtml(item.id);
    const url = safeExternalUrl(item.url);
    const title = escapeHtml(item.title || "Untitled");
    const counts = item.digest_counts || {};
    const chips = item.digest_ok
      ? [
          plural(counts.value_props || 0, "value prop"),
          plural(counts.proof_points || 0, "proof point"),
          plural(counts.tone_rules || 0, "tone rule"),
          plural(counts.objections || 0, "objection"),
        ].map((text) => `<span class="playbook-chip">${escapeHtml(text)}</span>`).join("")
      : '<span class="playbook-chip warn">No digest yet: writers use the raw page text</span>';
    const campaigns = item.campaigns || [];
    const used = campaigns.length
      ? `Used by: ${campaigns.map((c) => escapeHtml(c.name)).join(", ")}`
      : "Not attached to a campaign";
    const busy = this.busy[item.id];
    const actions =
      this.confirmingRemove === item.id
        ? `<div class="slack-confirm" role="group" aria-label="Confirm remove">
            <span>Remove this playbook? Campaigns using it will write without one.</span>
            <button class="btn-danger" type="button" data-playbook-action="remove" data-id="${id}">Remove</button>
            <button class="btn-ghost" type="button" data-playbook-action="cancel-remove">Cancel</button>
          </div>`
        : `<div class="slack-actions">
            <button class="btn-outline" type="button" data-playbook-action="preview" data-id="${id}">Preview</button>
            <button class="btn-outline" type="button" data-playbook-action="sync" data-id="${id}" ${busy ? "disabled" : ""}>
              ${busy === "sync" ? '<span class="btn-spinner"></span>Syncing' : "Sync now"}
            </button>
            <button class="btn-ghost" type="button" data-playbook-action="ask-remove" data-id="${id}">Remove</button>
          </div>`;
    const meta = [
      item.char_count != null ? `${Number(item.char_count).toLocaleString()} chars` : "",
      item.last_synced_at ? `Synced ${escapeHtml(Leads.timeAgo(item.last_synced_at))}` : "Not synced yet",
    ].filter(Boolean).join(" &middot; ");
    return `
      <article class="playbook-card" data-playbook-id="${id}">
        <div class="playbook-card-head">
          ${url ? `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${title}</a>` : `<strong>${title}</strong>`}
          <small>${meta}</small>
        </div>
        ${item.truncated ? '<p class="playbook-warn">This page is long; only the first part was read. Keep the playbook to one page.</p>' : ""}
        <div class="playbook-chips">${chips}</div>
        <p class="playbook-used">${used}</p>
        ${item.last_error ? `<p class="playbook-error" role="alert">${escapeHtml(item.last_error)}</p>` : ""}
        ${actions}
      </article>`;
  },

  openAdd() {
    this.addError = "";
    this.pages = [];
    this.nextCursor = null;
    const input = $("#playbookSearchInput");
    if (input) input.value = "";
    $("#playbookAddModal")?.removeAttribute("hidden");
    input?.focus();
    this.search(false);
  },

  async search(more) {
    const seq = ++this.searchSeq;
    const q = ($("#playbookSearchInput")?.value || "").trim();
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (more && this.nextCursor) params.set("cursor", this.nextCursor);
    this.searching = true;
    this.searchError = "";
    if (!more) this.pages = [];
    this.renderPages();
    try {
      const result = await apiFetch(`/notion/pages${params.toString() ? `?${params}` : ""}`, { method: "GET" });
      if (seq !== this.searchSeq) return;
      this.pages = more ? this.pages.concat(result.items || []) : result.items || [];
      this.nextCursor = result.next_cursor || null;
    } catch (error) {
      if (seq !== this.searchSeq) return;
      this.searchError = error.message;
    }
    this.searching = false;
    this.renderPages();
  },

  renderPages() {
    const list = $("#playbookPageList");
    if (!list) return;
    const parts = [];
    if (this.addError) parts.push(`<p class="playbook-error" role="alert">${escapeHtml(this.addError)}</p>`);
    if (this.searchError) parts.push(`<p class="playbook-error" role="alert">${escapeHtml(this.searchError)}</p>`);
    if (!this.pages.length && !this.searching && !this.searchError) {
      parts.push('<p class="playbook-empty-search">No pages found. Share your playbook page with the integration in Notion (... &gt; Connections), then search again.</p>');
    }
    parts.push(
      this.pages
        .map((page) => {
          const id = escapeHtml(page.id);
          const adding = this.adding === page.id;
          const button = page.already_added
            ? '<span class="playbook-added">Added</span>'
            : `<button class="btn-outline" type="button" data-playbook-action="add" data-id="${id}" ${this.adding ? "disabled" : ""}>${
                adding ? '<span class="btn-spinner"></span>Adding' : "Add"
              }</button>`;
          return `
            <div class="playbook-page-row">
              <div>
                <strong>${escapeHtml(page.title || "Untitled")}</strong>
                <small>${adding ? escapeHtml(PLAYBOOK_ADD_STEPS[this.addStep % PLAYBOOK_ADD_STEPS.length]) : `Edited ${escapeHtml(Leads.timeAgo(page.last_edited_time))}`}</small>
              </div>
              ${button}
            </div>`;
        })
        .join("")
    );
    if (this.searching) parts.push('<p class="email-settings-muted"><span class="btn-spinner"></span>Searching Notion...</p>');
    else if (this.nextCursor) parts.push('<button class="btn-ghost" type="button" data-playbook-action="more">Load more</button>');
    list.innerHTML = parts.join("");
  },

  async add(pageId) {
    if (this.adding || !pageId) return;
    this.adding = pageId;
    this.addStep = 0;
    this.addError = "";
    this.renderPages();
    this.addTimer = window.setInterval(() => {
      this.addStep = Math.min(this.addStep + 1, PLAYBOOK_ADD_STEPS.length - 1);
      this.renderPages();
    }, 2000);
    try {
      const created = await apiFetch("/playbooks", { method: "POST", body: JSON.stringify({ page_id: pageId }) });
      this.items = [created, ...this.items.filter((item) => item.id !== created.id)];
      this.pages = this.pages.map((page) => (page.id === pageId ? { ...page, already_added: true } : page));
      this.adding = null;
      this.closeModals();
      this.render();
      showToast(created.last_error ? `Playbook added with a warning: ${created.last_error}` : "Playbook added", null, created.last_error ? { error: true } : undefined);
    } catch (error) {
      this.addError = error.message;
    } finally {
      window.clearInterval(this.addTimer);
      this.adding = null;
      this.renderPages();
    }
  },

  async sync(id) {
    if (!id || this.busy[id]) return;
    this.busy[id] = "sync";
    this.render();
    try {
      const updated = await apiFetch(`/playbooks/${id}/sync?force=true`, { method: "POST" });
      this.items = this.items.map((item) => (item.id === id ? updated : item));
      if (updated.last_error) showToast(updated.last_error, null, { error: true });
      else showToast("Playbook synced");
    } catch (error) {
      showToast(error.message, null, { error: true });
    } finally {
      delete this.busy[id];
      this.render();
    }
  },

  async remove(id) {
    try {
      await apiFetch(`/playbooks/${id}`, { method: "DELETE" });
      this.items = this.items.filter((item) => item.id !== id);
      showToast("Playbook removed");
    } catch (error) {
      showToast(error.message, null, { error: true });
    } finally {
      this.confirmingRemove = null;
      this.render();
    }
  },

  async preview(id) {
    const body = $("#playbookPreviewBody");
    const title = $("#playbookPreviewTitle");
    if (!body) return;
    body.innerHTML = '<p class="email-settings-muted"><span class="btn-spinner"></span>Loading...</p>';
    $("#playbookPreviewModal")?.removeAttribute("hidden");
    try {
      const pb = await apiFetch(`/playbooks/${id}`, { method: "GET" });
      if (title) title.textContent = pb.title || "Playbook";
      const d = pb.digest || {};
      const list = (items) => (items || []).length ? `<ul>${items.map((i) => `<li>${escapeHtml(i)}</li>`).join("")}</ul>` : "";
      const sections = [
        ["Product", d.product_summary ? `<p>${escapeHtml(d.product_summary)}</p>` : ""],
        ["Value props", list(d.value_props)],
        ["Proof points", list(d.proof_points)],
        ["Tone rules", list(d.tone_rules)],
        ["Objections and answers", (d.objection_handling || []).length
          ? `<dl>${d.objection_handling.map((o) => `<dt>${escapeHtml(o.objection)}</dt><dd>${escapeHtml(o.response || "")}</dd>`).join("")}</dl>` : ""],
        ["Do", list(d.dos)],
        ["Don't", list(d.donts)],
        ["Never claim", list(d.banned_claims)],
        ["CTA", d.cta_style ? `<p>${escapeHtml(d.cta_style)}</p>` : ""],
      ].filter(([, html]) => html);
      body.innerHTML = `
        ${pb.digest ? "" : '<p class="playbook-warn">No digest yet. The writers use the raw page text below.</p>'}
        ${sections.map(([label, html]) => `<section class="playbook-section"><h3>${escapeHtml(label)}</h3>${html}</section>`).join("")}
        <details class="playbook-raw">
          <summary>Raw text${pb.char_count > 1500 ? " (first 1,500 characters)" : ""}</summary>
          <pre>${escapeHtml(pb.content_preview || "")}</pre>
        </details>`;
    } catch (error) {
      body.innerHTML = `<p class="playbook-error">${escapeHtml(error.message)}</p>`;
    }
  },
};

// The Playbook select in the campaign EDIT modal (not the create wizard).
const CampaignPlaybookField = {
  campaignId: null,
  original: "",
  ready: false,

  async open(campaign) {
    const field = $("#campaignPlaybookField");
    const select = $("#campaignPlaybook");
    if (!field || !select) return;
    this.campaignId = campaign?.id || null;
    this.ready = false;
    field.removeAttribute("hidden");
    select.disabled = true;
    select.innerHTML = '<option value="">Loading...</option>';
    try {
      const [list, current] = await Promise.all([
        apiFetch("/playbooks", { method: "GET" }),
        apiFetch(`/campaigns/${this.campaignId}/playbook`, { method: "GET" }),
      ]);
      if (campaign?.id !== this.campaignId) return;
      const options = ['<option value="">None</option>']
        .concat((list || []).map((pb) => `<option value="${escapeHtml(pb.id)}">${escapeHtml(pb.title || "Untitled")}</option>`));
      select.innerHTML = options.join("");
      this.original = current?.playbook?.id || "";
      select.value = this.original;
      select.disabled = false;
      this.ready = true;
    } catch {
      select.innerHTML = '<option value="">Playbooks unavailable</option>';
    }
  },

  async save(campaignId) {
    const select = $("#campaignPlaybook");
    if (!this.ready || !select || campaignId !== this.campaignId) return;
    const value = select.value || "";
    if (value === this.original) return;
    try {
      await apiFetch(`/campaigns/${campaignId}/playbook`, {
        method: "PUT",
        body: JSON.stringify({ playbook_id: value || null }),
      });
      this.original = value;
      Playbooks.load();
    } catch (error) {
      showToast(`Campaign saved, but the playbook was not: ${error.message}`, null, { error: true });
    }
  },
};

const LeadMessages = {
  items: [],
  leadId: null,
  generating: false,
  editingId: null,
  pendingSend: null,
  initialized: false,

  get lead() {
    return Leads.selectedLead;
  },

  async open(lead) {
    this.leadId = lead?.id || null;
    this.items = [];
    this.editingId = null;
    this.render(true);
    await Promise.all([
      this.load(),
      EmailState.status ? null : EmailState.load(),
      LeadSequence.load(this.leadId),
    ]);
    this.render();
  },

  async load() {
    if (!this.leadId) return;
    const leadId = this.leadId;
    try {
      const items = await apiFetch(`/leads/${leadId}/messages`, { method: "GET" });
      // WhatsApp messages live in the WhatsApp tab, not with the email drafts.
      if (leadId === this.leadId) this.items = (items || []).filter((m) => m.channel !== "whatsapp");
    } catch (error) {
      this.items = [];
      showToast(error.message, null, { error: true });
    }
  },

  render(loading = false) {
    const panel = $("#leadTabMessages");
    if (!panel) return;
    if (loading) {
      panel.innerHTML = '<div class="panel-empty">Loading messages...</div>';
      return;
    }
    const lead = this.lead;
    const hasContact = Boolean(lead?.contact_name);
    const initial = this.items.filter((m) => Number(m.step || 0) === 0);
    const drafts = initial.filter((m) => m.direction !== "inbound");
    const label = this.generating
      ? '<span class="btn-spinner"></span>Writing drafts'
      : initial.some((m) => !isSentMessage(m))
        ? "Regenerate drafts"
        : "Write 3 email drafts";
    const toolbar = `
      <div class="msg-toolbar">
        <span>Email drafts</span>
        <button class="btn-outline" type="button" data-msg-action="generate" ${hasContact && !this.generating ? "" : "disabled"}>${label}</button>
      </div>
      ${hasContact ? "" : '<p class="msg-hint">Research this lead to find a contact before writing emails.</p>'}
      ${this.playbookLine(drafts)}
    `;
    const list = initial.length
      ? `<div class="msg-list">${initial.map((m) => this.cardTemplate(m)).join("")}</div>`
      : '<div class="panel-empty">No messages yet</div>';
    panel.innerHTML = toolbar + list + '<div id="leadSequenceSection"></div>';
    LeadSequence.render();
  },

  playbookLine(initial) {
    if (!initial.length) return "";
    const playbook = initial.map((m) => m.meta?.playbook).find(Boolean);
    return `<p class="msg-playbook">${
      playbook ? `Written with playbook: ${escapeHtml(playbook.title || "Untitled")}` : "No playbook attached to this campaign"
    }</p>`;
  },

  cardTemplate(message) {
    if (message.direction === "inbound") return inboundReplyCard(message);
    const id = escapeHtml(message.id);
    const sent = isSentMessage(message);
    const variant = message.variant ? `Variant ${escapeHtml(message.variant)}` : "Email";
    if (this.editingId === message.id && !sent) {
      return `
        <article class="msg-card is-editing" data-message-id="${id}">
          <div class="msg-card-head"><span class="msg-variant">${variant}</span>${messageStatusPill(message)}</div>
          <input class="msg-edit-subject" type="text" value="${escapeHtml(message.subject || "")}" aria-label="Subject" />
          <textarea class="msg-edit-body" rows="9" aria-label="Body">${escapeHtml(message.body || "")}</textarea>
          <div class="msg-actions">
            <button class="btn-filled" type="button" data-msg-action="save-edit" data-id="${id}">Save</button>
            <button class="btn-ghost" type="button" data-msg-action="cancel-edit" data-id="${id}">Cancel</button>
          </div>
        </article>
      `;
    }

    let actions = "";
    if (sent) {
      actions = `
        <p class="msg-sent-line">Sent ${escapeHtml(Leads.timeAgo(message.sent_at))} to ${escapeHtml(message.sent_to || "")}${message.send_mode === "test" ? " (test mode)" : ""}</p>
        ${deliveryLine(message)}
        ${deliveryProblem(message)}
        ${simulateControls(message)}
      `;
    } else if (message.status === "approved") {
      const configured = EmailState.status ? EmailState.status.configured : true;
      const sendButton =
        message.channel === "email"
          ? `<button class="btn-send-email" type="button" data-msg-action="send" data-id="${id}" ${configured ? "" : "disabled"}>Send email &rarr;</button>
             ${configured ? "" : '<small class="msg-hint">Add RESEND_API_KEY to .env</small>'}`
          : "";
      actions = `
        <span class="msg-status approved">Selected</span>
        ${sendButton}
        <button class="btn-ghost" type="button" data-msg-action="edit" data-id="${id}">Edit</button>
      `;
    } else {
      actions = `
        <button class="btn-outline" type="button" data-msg-action="select" data-id="${id}">Select</button>
        <button class="btn-ghost" type="button" data-msg-action="edit" data-id="${id}">Edit</button>
        <button class="btn-ghost" type="button" data-msg-action="delete" data-id="${id}">Delete</button>
      `;
    }
    const error =
      !sent && message.send_error
        ? `<p class="msg-error">Last send failed: ${escapeHtml(message.send_error)}</p>`
        : "";
    return `
      <article class="msg-card ${sent ? "is-sent" : ""}" data-message-id="${id}">
        <div class="msg-card-head"><span class="msg-variant">${variant}</span>${messageStatusPill(message)}</div>
        <strong class="msg-subject">${escapeHtml(message.subject || "(no subject)")}</strong>
        <p class="msg-body">${escapeHtml(message.body || "")}</p>
        ${historyUsedLine(message)}
        ${this.claimsNote(message, sent)}
        ${error}
        <div class="msg-actions">${actions}</div>
      </article>
    `;
  },

  claimsNote(message, sent) {
    const issues = sent ? [] : (message.meta?.quality_issues || []).filter(Boolean);
    if (!issues.length) return "";
    return `<div class="msg-claims" role="note"><strong>Check before sending</strong><ul>${issues
      .map((issue) => `<li>${escapeHtml(issue)}</li>`)
      .join("")}</ul></div>`;
  },

  replaceItem(updated) {
    this.items = this.items.map((m) => (m.id === updated.id ? updated : m));
  },

  async generate() {
    const lead = this.lead;
    if (!lead || this.generating) return;
    this.generating = true;
    this.render();
    try {
      await apiFetch(`/leads/${lead.id}/messages/generate`, { method: "POST" });
      await this.load();
      showToast("3 email drafts written");
    } catch (error) {
      showToast(error.message, null, { error: true });
    } finally {
      this.generating = false;
      this.render();
    }
  },

  async select(id) {
    try {
      const updated = await apiFetch(`/messages/${id}/select`, { method: "POST" });
      this.items = this.items.map((m) =>
        m.id === updated.id ? updated : m.status === "approved" && m.channel === updated.channel ? { ...m, status: "draft" } : m,
      );
      this.render();
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
  },

  async saveEdit(id) {
    const card = document.querySelector(`.msg-card[data-message-id="${CSS.escape(id)}"]`);
    const subject = card?.querySelector(".msg-edit-subject")?.value ?? "";
    const body = card?.querySelector(".msg-edit-body")?.value ?? "";
    if (!body.trim()) {
      showToast("Body cannot be empty", null, { error: true });
      return;
    }
    try {
      const updated = await apiFetch(`/messages/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ subject, body }),
      });
      this.replaceItem(updated);
      this.editingId = null;
      this.render();
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
  },

  async remove(id) {
    if (!window.confirm("Delete this draft?")) return;
    try {
      await apiFetch(`/messages/${id}`, { method: "DELETE" });
      this.items = this.items.filter((m) => m.id !== id);
      this.render();
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
  },

  async openSend(id) {
    const message = this.items.find((m) => m.id === id);
    if (!message || !this.lead) return;
    await this.openSendFor(message, this.lead);
  },

  // Feature 8 send-confirm modal for any approved message (initial or follow-up).
  async openSendFor(message, lead) {
    if (!message || !lead) return;
    this.pendingSend = message;
    const status = (await EmailState.load()) || {};
    const isLive = status.mode === "live";
    const leadEmail = lead.contact_email || "(no email)";

    const banner = $("#sendEmailBanner");
    banner.className = `send-banner ${isLive ? "live" : "test"}`;
    banner.textContent = isLive
      ? `LIVE: this will email ${leadEmail}`
      : `TEST MODE: this will be delivered to ${status.test_recipient || "TEST_EMAIL_RECIPIENT (not set)"}, not to ${leadEmail}`;

    const body = message.body || "";
    $("#sendEmailMeta").innerHTML = `
      <div><dt>From</dt><dd>${escapeHtml(status.from || "Not set")}</dd></div>
      <div><dt>To</dt><dd>${escapeHtml(leadEmail)}</dd></div>
      <div><dt>Subject</dt><dd>${escapeHtml(message.subject || "(no subject)")}</dd></div>
    `;
    $("#sendEmailPreview").textContent = body.length > 300 ? `${body.slice(0, 300)}...` : body;
    $("#sendEmailUsage").textContent = `${status.sent_today ?? 0} of ${status.daily_limit ?? 0} sent today`;

    const button = $("#btnConfirmSendEmail");
    button.disabled = false;
    button.textContent = "Send now";
    $("#sendEmailModal")?.removeAttribute("hidden");
  },

  closeSend() {
    $("#sendEmailModal")?.setAttribute("hidden", "");
    this.pendingSend = null;
  },

  async confirmSend() {
    const message = this.pendingSend;
    const button = $("#btnConfirmSendEmail");
    if (!message || button.disabled) return;
    button.disabled = true;
    button.innerHTML = '<span class="btn-spinner"></span>Sending';
    try {
      const result = await apiFetch(`/messages/${message.id}/send`, { method: "POST" });
      this.closeSend();
      showToast(`Sent (${result.mode} mode) to ${result.sent_to}`);
      this.replaceItem(result.message);
      FollowupQueue.afterAction();
      this.editingId = null;
      this.render();
      EmailState.load();
      Leads.load();
      try {
        const lead = await apiFetch(`/leads/${message.lead_id}`, { method: "GET" });
        if (Leads.selectedLead?.id === lead.id) {
          Leads.selectedLead = { ...Leads.selectedLead, ...lead };
          $("#leadPanelStatus").innerHTML = Leads.statusPill(lead.status);
        }
      } catch {
        // The panel header refreshes on next open.
      }
    } catch (error) {
      this.closeSend();
      showToast(error.message, null, { error: true });
      await this.load();
      this.render();
    }
  },

  async simulate(id, button) {
    const box = button.closest(".msg-sim");
    const event = box?.querySelector(".msg-sim-event")?.value;
    const treatAsLive = Boolean(box?.querySelector(".msg-sim-treat-live")?.checked);
    if (!event) return;
    button.disabled = true;
    try {
      const result = await apiFetch("/dev/webhooks/resend/simulate", {
        method: "POST",
        body: JSON.stringify({ message_id: id, event, treat_as_live: treatAsLive }),
      });
      const actions = (result.actions || []).filter((a) => a !== "test_mode_no_side_effects");
      const note = (result.actions || []).includes("test_mode_no_side_effects")
        ? " (test mode: no suppression)"
        : actions.length
          ? ` (${actions.join(", ").replace(/_/g, " ")})`
          : "";
      showToast(`Simulated ${event.replace("_", " ")}: status ${result.status_after || "unchanged"}${note}`);
      await Promise.all([this.load(), LeadSequence.load(this.leadId)]);
      this.render();
    } catch (error) {
      showToast(error.message, null, { error: true });
      button.disabled = false;
    }
  },

  init() {
    if (this.initialized) return;
    $("#leadTabMessages")?.addEventListener("click", (event) => {
      const button = event.target.closest("[data-msg-action]");
      if (!button || button.disabled) return;
      const id = button.dataset.id;
      const action = button.dataset.msgAction;
      if (action === "generate") this.generate();
      if (action === "select") this.select(id);
      if (action === "delete") this.remove(id);
      if (action === "send") this.openSend(id);
      if (action === "save-edit") this.saveEdit(id);
      if (action === "simulate") this.simulate(id, button);
      if (action === "edit") {
        this.editingId = id;
        this.render();
      }
      if (action === "cancel-edit") {
        this.editingId = null;
        this.render();
      }
    });
    $("#leadTabMessages")?.addEventListener("click", (event) => {
      const button = event.target.closest("[data-seq-action]");
      if (!button || button.disabled) return;
      LeadSequence.handleAction(button.dataset.seqAction, button.dataset.id, button);
    });
    $("#leadTabMessages")?.addEventListener("change", (event) => {
      if (event.target.matches("[data-seq-outcome]")) LeadSequence.markOutcome(event.target);
    });
    $("#btnConfirmSendEmail")?.addEventListener("click", () => this.confirmSend());
    $("#btnCancelSendEmail")?.addEventListener("click", () => this.closeSend());
    $("#btnCloseSendEmail")?.addEventListener("click", () => this.closeSend());
    $("#sendEmailModal")?.addEventListener("click", (event) => {
      if (event.target === event.currentTarget) this.closeSend();
    });
    document.addEventListener("keydown", (event) => {
      if (event.key !== "Escape") return;
      if (!$("#sendEmailModal")?.hidden) this.closeSend();
      else FollowupReview.close();
    });
    this.initialized = true;
  },
};

const MessagesPage = {
  items: [],
  initialized: false,

  async load() {
    this.init();
    FollowupQueue.load();
    try {
      const data = await apiFetch("/messages", { method: "GET" });
      this.items = data.items || [];
    } catch (error) {
      this.items = [];
      showToast(`Failed to load messages: ${error.message}`, null, { error: true });
    }
    this.render();
  },

  render() {
    const container = $("#messagesList");
    if (!container) return;
    if (!this.items.length) {
      container.innerHTML = `
        <div class="empty-state page-empty">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 6h16v12H4zM4 7l8 6 8-6" /></svg>
          <strong>No messages yet</strong>
          <span>Outreach sent to leads will appear here across email and WhatsApp.</span>
        </div>
      `;
      return;
    }
    container.innerHTML = `
      <div class="campaign-table-wrap">
        <table class="campaign-table messages-table">
          <thead>
            <tr><th>Lead</th><th>Step</th><th>Subject</th><th>Status</th><th>Engagement</th><th>Date</th><th>Actions</th></tr>
          </thead>
          <tbody>
            ${this.items
              .map((m) => {
                if (m.channel === "whatsapp" && typeof whatsappMessageRow === "function") return whatsappMessageRow(m);
                if (m.direction === "inbound") return inboundReplyRow(m);
                const sent = isSentMessage(m);
                const when = sent ? m.sent_at : m.created_at;
                const detail = sent && m.sent_to ? `<small>to ${escapeHtml(m.sent_to)}</small>` : "";
                return `
                  <tr>
                    <td><b>${escapeHtml(m.company_name || "Lead")}</b><small>${escapeHtml(m.contact_name || m.contact_email || "")}</small></td>
                    <td><span class="msg-step-label">${escapeHtml(messageStepLabel(m))}</span></td>
                    <td>${escapeHtml(truncate(m.subject || "(no subject)", 70))}${m.variant && Number(m.step || 0) === 0 ? `<small>Variant ${escapeHtml(m.variant)}</small>` : ""}</td>
                    <td>${messageStatusPill(m)}${detail}</td>
                    <td>${m.open_count ? `<span title="${escapeHtml(OPENS_TOOLTIP)}">${escapeHtml(engagementText(m))}</span>` : escapeHtml(engagementText(m) || "-")}</td>
                    <td>${escapeHtml(Leads.timeAgo(when))}</td>
                    <td>${
                      sent || m.status === "cancelled" || Number(m.step || 0) >= 1
                        ? ""
                        : `<button class="icon-button delete" type="button" data-message-delete="${escapeHtml(m.id)}" aria-label="Delete message">${iconSvg("delete")}</button>`
                    }</td>
                  </tr>
                `;
              })
              .join("")}
          </tbody>
        </table>
      </div>
    `;
  },

  async remove(id) {
    if (!window.confirm("Delete this message?")) return;
    try {
      await apiFetch(`/messages/${id}`, { method: "DELETE" });
      this.items = this.items.filter((m) => m.id !== id);
      this.render();
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
  },

  init() {
    if (this.initialized) return;
    $("#messagesList")?.addEventListener("click", (event) => {
      const button = event.target.closest("[data-message-delete]");
      if (button) this.remove(button.dataset.messageDelete);
    });
    this.initialized = true;
  },
};

// ---------------------------------------------------------- Follow-up sequences

const SEQUENCE_STATE_LABELS = {
  sent: "Sent",
  draft_ready: "Draft ready",
  due: "Due",
  scheduled: "Scheduled",
  cancelled: "Cancelled",
};

function formatShortDate(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const day = date.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  const time = date.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  return `${day}, ${time}`;
}

function countWords(text) {
  return String(text || "").split(/\s+/).filter(Boolean).length;
}

const SequenceConfig = {
  value: null,

  async get() {
    if (this.value) return this.value;
    try {
      this.value = await apiFetch("/sequences/config", { method: "GET" });
    } catch {
      return { enabled: false, schedule_days: [], dev_mode: false };
    }
    return this.value;
  },
};

const LeadSequence = {
  leadId: null,
  data: null,
  config: null,
  busy: false,

  async load(leadId) {
    this.leadId = leadId || null;
    this.data = null;
    if (!leadId) return;
    try {
      const [data, config] = await Promise.all([
        apiFetch(`/leads/${leadId}/sequence`, { method: "GET" }),
        SequenceConfig.get(),
      ]);
      if (leadId === this.leadId) {
        this.data = data;
        this.config = config;
      }
    } catch {
      this.data = null;
    }
  },

  async reload() {
    if (!this.leadId) return;
    await this.load(this.leadId);
    this.render();
  },

  statusText(sequence) {
    if (sequence.status === "awaiting_approval") return "Waiting for your approval";
    if (sequence.status === "active") return "Running";
    if (sequence.status === "completed") return "Completed";
    if (sequence.stop_reason === "bounced") return "Stopped: email bounced";
    if (sequence.stop_reason === "complained") return "Stopped: spam complaint";
    return `Stopped: ${String(sequence.stop_reason || "manual").replace(/_/g, " ")}`;
  },

  render() {
    const container = $("#leadSequenceSection");
    if (!container) return;
    const sequence = this.data?.sequence;
    if (!sequence) {
      container.innerHTML = `
        <div class="seq-section">
          <div class="msg-toolbar"><span>Sequence</span></div>
          <p class="msg-hint">Follow-ups start automatically (as drafts for your approval) after the first email is sent.</p>
        </div>
      `;
      return;
    }
    const isOpen = ["active", "awaiting_approval"].includes(sequence.status);
    const id = escapeHtml(sequence.id);
    const controls = isOpen
      ? `
        <div class="seq-controls">
          <select class="seq-outcome" data-seq-outcome aria-label="Mark outcome">
            <option value="">Mark outcome...</option>
            <option value="replied">Replied</option>
            <option value="meeting_booked">Meeting booked</option>
            <option value="lost">Not interested</option>
          </select>
          <button class="btn-ghost" type="button" data-seq-action="stop" data-id="${id}">Stop sequence</button>
          ${
            this.config?.dev_mode
              ? `<button class="seq-dev-link" type="button" data-seq-action="make-due" data-id="${id}">Make next step due now</button>`
              : ""
          }
        </div>
      `
      : "";
    const steps = (this.data.steps || [])
      .map((step) => {
        let date = "";
        if (step.state === "sent") date = `Sent ${formatShortDate(step.sent_at)}`;
        else if (step.state !== "cancelled" && step.due_at) date = `Due ${formatShortDate(step.due_at)}`;
        const review =
          step.state === "draft_ready" && step.message_id
            ? `<button class="btn-outline seq-review" type="button" data-seq-action="review" data-id="${escapeHtml(step.message_id)}">Review draft</button>`
            : "";
        return `
          <li class="seq-step is-${escapeHtml(step.state)}">
            <span class="seq-dot" aria-hidden="true"></span>
            <div class="seq-step-main">
              <div class="seq-step-head">
                <strong>${escapeHtml(step.label)}</strong>
                <span class="seq-chip ${escapeHtml(step.state)}">${escapeHtml(SEQUENCE_STATE_LABELS[step.state] || step.state)}</span>
              </div>
              ${date ? `<small>${escapeHtml(date)}</small>` : ""}
              ${review}
            </div>
          </li>
        `;
      })
      .join("");
    container.innerHTML = `
      <div class="seq-section">
        <div class="msg-toolbar"><span>Sequence</span><small class="seq-status">${escapeHtml(this.statusText(sequence))}</small></div>
        ${controls}
        <ol class="seq-timeline">${steps}</ol>
      </div>
    `;
  },

  async handleAction(action, id, button) {
    if (this.busy) return;
    if (action === "review") {
      FollowupReview.openById(id);
      return;
    }
    if (action === "stop") {
      if (!window.confirm("Stop this sequence? Pending follow-up drafts will be cancelled.")) return;
      await this.run(() => apiFetch(`/sequences/${id}/stop`, { method: "POST" }), "Sequence stopped");
    }
    if (action === "make-due") {
      if (button) button.innerHTML = '<span class="btn-spinner"></span>Running scheduler';
      await this.run(
        () => apiFetch(`/sequences/${id}/make-due`, { method: "POST" }),
        null,
        (result) => {
          const c = result?.counts || {};
          const text = `Scheduler ran: drafted ${c.drafted || 0}, stopped ${c.stopped || 0}, skipped ${c.skipped || 0}`;
          showToast(c.failed ? `${text}, failed ${c.failed} (see Agents)` : text, null, c.failed ? { error: true } : {});
        },
      );
    }
  },

  async markOutcome(select) {
    const outcome = select.value;
    if (!outcome) return;
    const label = select.options[select.selectedIndex].text;
    if (!window.confirm(`Mark this lead as "${label}"? The sequence stops and pending follow-ups are cancelled.`)) {
      select.value = "";
      return;
    }
    const leadId = this.leadId;
    await this.run(
      () => apiFetch(`/leads/${leadId}/outcome`, { method: "POST", body: JSON.stringify({ outcome }) }),
      `Marked as ${label}`,
    );
    if (outcome === "lost") LeadLoss.watch(leadId);
    try {
      const lead = await apiFetch(`/leads/${leadId}`, { method: "GET" });
      if (Leads.selectedLead?.id === lead.id) {
        Leads.selectedLead = { ...Leads.selectedLead, ...lead };
        $("#leadPanelStatus").innerHTML = Leads.statusPill(lead.status);
      }
    } catch {
      // The panel header refreshes on next open.
    }
    Leads.load();
  },

  async run(request, successText, onResult) {
    this.busy = true;
    $$("#leadSequenceSection button, #leadSequenceSection select").forEach((el) => {
      el.disabled = true;
    });
    try {
      const result = await request();
      if (successText) showToast(successText);
      if (onResult) onResult(result);
    } catch (error) {
      showToast(error.message, null, { error: true });
    } finally {
      this.busy = false;
      await FollowupQueue.afterAction();
    }
  },
};

const FollowupQueue = {
  items: [],
  timer: null,
  initialized: false,

  async load() {
    try {
      this.items = (await apiFetch("/followups", { method: "GET" })) || [];
    } catch {
      return;
    }
    this.render();
    this.renderBadge();
  },

  // Refresh everything a follow-up action can change.
  async afterAction() {
    const messagesActive = $("#section-messages")?.classList.contains("is-active");
    await Promise.all([messagesActive ? MessagesPage.load() : this.load(), LeadSequence.reload()]);
  },

  renderBadge() {
    const badge = $("#followupNavBadge");
    if (!badge) return;
    const count = this.items.length;
    badge.textContent = count > 99 ? "99+" : String(count);
    badge.hidden = count === 0;
  },

  stepText(item) {
    return item.step >= item.steps_total
      ? `Final follow-up (${item.step} of ${item.steps_total})`
      : `Follow-up ${item.step} of ${item.steps_total}`;
  },

  render() {
    const container = $("#followupQueue");
    if (!container) return;
    if (!this.items.length) {
      container.hidden = true;
      container.innerHTML = "";
      return;
    }
    container.hidden = false;
    container.innerHTML = `
      <div class="followup-queue-card">
        <div class="followup-queue-head">
          <strong>Follow-ups waiting for approval (${this.items.length})</strong>
          <small>Nothing is sent until you approve and confirm.</small>
        </div>
        <div class="followup-queue-list">${this.items.map((item) => this.rowTemplate(item)).join("")}</div>
      </div>
    `;
  },

  rowTemplate(item) {
    const id = escapeHtml(item.message_id);
    const who = [item.contact_name, item.company_name].filter(Boolean).join(" at ") || "Lead";
    const flag =
      item.quality_passed === false
        ? `<span class="followup-flag" title="${escapeHtml((item.quality_issues || []).join("; "))}">Needs a look</span>`
        : "";
    const approved = item.status === "approved" ? '<span class="msg-status approved">Approved</span>' : "";
    return `
      <article class="followup-row">
        <div class="followup-row-main">
          <div class="followup-row-top">
            <b>${escapeHtml(who)}</b>
            <span class="followup-label">${escapeHtml(this.stepText(item))}</span>
            ${approved}${flag}
            <small>due ${escapeHtml(Leads.timeAgo(item.due_since))}</small>
          </div>
          <strong class="followup-subject">${escapeHtml(item.subject || "(no subject)")}</strong>
          <p class="followup-preview">${escapeHtml(item.body || "")}</p>
        </div>
        <div class="followup-row-actions">
          <button class="btn-ghost" type="button" data-followup-action="review" data-id="${id}">Review</button>
          <button class="btn-filled" type="button" data-followup-action="approve" data-id="${id}">Approve &amp; send</button>
          <button class="btn-ghost" type="button" data-followup-action="skip" data-id="${id}">Skip</button>
        </div>
      </article>
    `;
  },

  find(id) {
    return this.items.find((item) => item.message_id === id) || null;
  },

  async skip(id) {
    if (!window.confirm("Skip this follow-up? The sequence moves on to the next step.")) return false;
    try {
      await apiFetch(`/messages/${id}/skip`, { method: "POST" });
      showToast("Follow-up skipped");
      return true;
    } catch (error) {
      showToast(error.message, null, { error: true });
      return false;
    } finally {
      await this.afterAction();
    }
  },

  // Approve (optionally saving edits first), then hand off to the Feature 8 send-confirm modal.
  async approveAndSend(item, edits = null) {
    try {
      if (edits) {
        await apiFetch(`/messages/${item.message_id}`, { method: "PATCH", body: JSON.stringify(edits) });
      }
      const message = await apiFetch(`/messages/${item.message_id}/approve`, { method: "POST" });
      await this.afterAction();
      await LeadMessages.openSendFor(message, { id: item.lead_id, contact_email: item.contact_email });
      return true;
    } catch (error) {
      showToast(error.message, null, { error: true });
      await this.afterAction();
      return false;
    }
  },

  init() {
    if (this.initialized) return;
    $("#followupQueue")?.addEventListener("click", (event) => {
      const button = event.target.closest("[data-followup-action]");
      if (!button || button.disabled) return;
      const item = this.find(button.dataset.id);
      if (!item) return;
      const action = button.dataset.followupAction;
      if (action === "review") FollowupReview.open(item);
      if (action === "skip") this.skip(item.message_id);
      if (action === "approve") {
        button.disabled = true;
        this.approveAndSend(item).finally(() => {
          button.disabled = false;
        });
      }
    });
    this.load();
    this.timer = window.setInterval(() => this.load(), 60000);
    this.initialized = true;
  },
};

const FollowupReview = {
  item: null,
  busy: false,
  initialized: false,

  async openById(id) {
    let item = FollowupQueue.find(id);
    if (!item) {
      await FollowupQueue.load();
      item = FollowupQueue.find(id);
    }
    if (!item) {
      showToast("This draft is no longer waiting for approval", null, { error: true });
      return;
    }
    this.open(item);
  },

  open(item) {
    this.item = item;
    const who = [item.contact_name, item.company_name].filter(Boolean).join(" at ") || "Lead";
    $("#followupReviewTitle").textContent = `Review ${item.label}`;
    $("#followupReviewSub").textContent = `${who} - ${FollowupQueue.stepText(item)}${
      item.campaign_name ? ` - ${item.campaign_name}` : ""
    }`;
    $("#followupReviewSubject").value = item.subject || "";
    $("#followupReviewBody").value = item.body || "";
    this.renderQuality();
    this.renderCounts();
    const why = [
      item.angle_used ? `<div><span>Angle used</span><p>${escapeHtml(item.angle_used)}</p></div>` : "",
      item.why_this_works ? `<div><span>Why this works</span><p>${escapeHtml(item.why_this_works)}</p></div>` : "",
    ].join("");
    $("#followupReviewWhy").innerHTML = why;
    this.setBusy(false);
    $("#followupReviewModal")?.removeAttribute("hidden");
  },

  close() {
    $("#followupReviewModal")?.setAttribute("hidden", "");
    this.item = null;
  },

  renderQuality() {
    const item = this.item;
    const box = $("#followupReviewQuality");
    if (!item || !box) return;
    const issues = item.quality_issues || [];
    const llmNote = item.quality_reviewed_by_llm === false
      ? '<small>The AI tone review was unavailable for this draft; only the rule checks ran.</small>'
      : "";
    if (item.quality_passed === true) {
      box.innerHTML = `<span class="followup-badge pass">Quality check passed</span>${llmNote}`;
    } else if (item.quality_passed === false) {
      box.innerHTML = `
        <span class="followup-badge warn">Quality issues</span>
        <ul>${issues.map((issue) => `<li>${escapeHtml(issue)}</li>`).join("")}</ul>
        ${llmNote}
      `;
    } else {
      box.innerHTML = '<span class="followup-badge">Not reviewed</span>';
    }
  },

  renderCounts() {
    const item = this.item;
    if (!item) return;
    const words = countWords($("#followupReviewBody").value);
    const chars = $("#followupReviewSubject").value.length;
    const wordCount = $("#followupWordCount");
    const subjectCount = $("#followupSubjectCount");
    wordCount.textContent = `${words} / ${item.word_limit} words`;
    wordCount.classList.toggle("is-over", words > item.word_limit);
    subjectCount.textContent = `${chars} / ${item.subject_max_chars} chars`;
    subjectCount.classList.toggle("is-over", chars > item.subject_max_chars);
  },

  edits() {
    const subject = $("#followupReviewSubject").value.trim();
    const body = $("#followupReviewBody").value.trim();
    if (subject === (this.item.subject || "") && body === (this.item.body || "").trim()) return null;
    return { subject, body };
  },

  setBusy(busy, button = null, label = "") {
    this.busy = busy;
    $$(".followup-review-footer button").forEach((el) => {
      el.disabled = busy;
    });
    if (button && busy) {
      button.dataset.label = button.innerHTML;
      button.innerHTML = `<span class="btn-spinner"></span>${label}`;
    }
    if (!busy) {
      $$(".followup-review-footer button").forEach((el) => {
        if (el.dataset.label) {
          el.innerHTML = el.dataset.label;
          delete el.dataset.label;
        }
      });
    }
  },

  async save() {
    const edits = this.edits();
    if (!edits) {
      showToast("No changes to save");
      return;
    }
    if (!edits.body) {
      showToast("Body cannot be empty", null, { error: true });
      return;
    }
    this.setBusy(true, $("#btnFollowupSave"), "Saving");
    try {
      const updated = await apiFetch(`/messages/${this.item.message_id}`, {
        method: "PATCH",
        body: JSON.stringify(edits),
      });
      this.item = { ...this.item, subject: updated.subject, body: updated.body };
      showToast("Draft saved");
      FollowupQueue.load();
    } catch (error) {
      showToast(error.message, null, { error: true });
    } finally {
      this.setBusy(false);
    }
  },

  async regenerate() {
    const item = this.item;
    if (!item) return;
    if (this.edits() && !window.confirm("Discard your edits and write a new draft?")) return;
    this.setBusy(true, $("#btnFollowupRegenerate"), "Writing");
    try {
      const message = await apiFetch(`/messages/${item.message_id}/regenerate-followup`, { method: "POST" });
      await FollowupQueue.afterAction();
      const fresh = FollowupQueue.find(message.id);
      if (fresh && this.item) this.open(fresh);
      else this.setBusy(false);
      showToast("New draft written");
    } catch (error) {
      showToast(error.message, null, { error: true });
      this.setBusy(false);
    }
  },

  async skip() {
    const item = this.item;
    if (!item) return;
    this.setBusy(true);
    const skipped = await FollowupQueue.skip(item.message_id);
    this.setBusy(false);
    if (skipped) this.close();
  },

  async approve() {
    const item = this.item;
    if (!item) return;
    const edits = this.edits();
    if (edits && !edits.body) {
      showToast("Body cannot be empty", null, { error: true });
      return;
    }
    this.setBusy(true, $("#btnFollowupApprove"), "Approving");
    const fresh = { ...item, ...(edits || {}) };
    this.close();
    await FollowupQueue.approveAndSend(fresh, edits);
    this.setBusy(false);
  },

  init() {
    if (this.initialized) return;
    $("#followupReviewBody")?.addEventListener("input", () => this.renderCounts());
    $("#followupReviewSubject")?.addEventListener("input", () => this.renderCounts());
    $("#btnFollowupSave")?.addEventListener("click", () => this.save());
    $("#btnFollowupRegenerate")?.addEventListener("click", () => this.regenerate());
    $("#btnFollowupSkip")?.addEventListener("click", () => this.skip());
    $("#btnFollowupApprove")?.addEventListener("click", () => this.approve());
    $("#btnCloseFollowupReview")?.addEventListener("click", () => this.close());
    $("#followupReviewModal")?.addEventListener("click", (event) => {
      if (event.target === event.currentTarget) this.close();
    });
    this.initialized = true;
  },
};

const SIGNAL_SCAN_STEPS = [
  "Planning searches from your ICP...",
  "Searching funding news...",
  "Searching job boards...",
  "Checking evidence...",
  "Scoring fit...",
];
const SIGNAL_CAMPAIGN_KEY = "proscout_signal_campaign";
const SIGNAL_TYPE_LABELS = { funding: "Funding", hiring: "Hiring", news: "News" };
const SIGNAL_STRENGTH_LABELS = { high: "High", medium: "Medium", low: "Low" };
const SIGNAL_PAGE_SIZE = 50;

const Signals = {
  initialized: false,
  loaded: false,
  loadFailed: false,
  campaigns: [],
  campaignId: localStorage.getItem(SIGNAL_CAMPAIGN_KEY) || "",
  tab: "new",
  items: [],
  total: 0,
  counts: { new: 0, approved: 0, dismissed: 0 },
  budget: null,
  settings: null,
  scanning: false,
  scanTimer: null,
  scanStep: 0,
  lastResult: null,
  busy: {},
  domainErrors: {},
  expanded: new Set(),

  init() {
    if (this.initialized) return;
    this.initialized = true;
    $("#signalCampaignSelect")?.addEventListener("change", (event) => this.selectCampaign(event.target.value));
    $("#btnSignalScan")?.addEventListener("click", () => this.scan());
    $("#signalAutoScan")?.addEventListener("change", (event) => this.setAutoScan(event.target.checked));
    $("#signalSampleLink")?.addEventListener("click", () => this.addSamples());
    $("#signalLoadMore")?.addEventListener("click", () => this.loadSignals(true));
    $("#signalTabs")?.addEventListener("click", (event) => {
      const button = event.target.closest("[data-signal-tab]");
      if (button) this.setTab(button.dataset.signalTab);
    });
    $("#signalList")?.addEventListener("click", (event) => {
      const el = event.target.closest("[data-signal-action]");
      if (!el) return;
      const { signalAction: action, id } = el.dataset;
      if (action === "approve") this.approve(id);
      if (action === "approve-run") this.approveAndRun(id);
      if (action === "dismiss") this.act(id, "dismiss", "Signal dismissed");
      if (action === "restore") this.act(id, "restore", "Signal restored");
      if (action === "view-lead") this.openLead(el.dataset.leadId);
      if (action === "goto-campaigns") setSection("campaigns");
      if (action === "toggle-quote") this.toggleQuote(id);
    });
    $("#signalList")?.addEventListener("input", (event) => {
      const id = event.target.dataset?.signalDomain;
      if (id && this.domainErrors[id]) {
        delete this.domainErrors[id];
        event.target.closest(".signal-domain-field")?.classList.remove("has-error");
        const msg = event.target.closest(".signal-card")?.querySelector(".signal-domain-error");
        if (msg) msg.hidden = true;
      }
    });
  },

  async load() {
    this.init();
    const [campaigns, budget] = await Promise.all([
      apiFetch("/campaigns", { method: "GET" }).catch(() => null),
      apiFetch("/signals/budget", { method: "GET" }).catch(() => null),
    ]);
    this.loadFailed = campaigns === null;
    this.campaigns = campaigns || [];
    this.budget = budget;
    if (this.campaignId && !this.campaigns.some((c) => c.id === this.campaignId)) {
      this.campaignId = "";
      localStorage.removeItem(SIGNAL_CAMPAIGN_KEY);
    }
    await Promise.all([this.loadSignals(false), this.loadSettings()]);
    this.loaded = true;
    this.renderControls();
  },

  async loadSignals(append = false) {
    const params = new URLSearchParams({ status: this.tab, limit: String(SIGNAL_PAGE_SIZE), offset: String(append ? this.items.length : 0) });
    if (this.campaignId) params.set("campaign_id", this.campaignId);
    try {
      const data = await apiFetch(`/signals?${params}`, { method: "GET" });
      this.items = append ? this.items.concat(data.items) : data.items;
      this.total = data.total;
      this.counts = data.counts;
      this.loadFailed = false;
    } catch {
      if (!append) this.items = [];
      this.loadFailed = true;
    }
    this.renderTabs();
    this.renderList();
    await this.loadBadge();
  },

  async loadSettings() {
    this.settings = null;
    if (!this.campaignId) return;
    try {
      this.settings = await apiFetch(`/campaigns/${this.campaignId}/signal-settings`, { method: "GET" });
    } catch {
      this.settings = null;
    }
  },

  async loadBudget() {
    try {
      this.budget = await apiFetch("/signals/budget", { method: "GET" });
    } catch {
      // keep the previous numbers
    }
  },

  async loadBadge() {
    let count = this.counts.new;
    if (this.campaignId || !this.loaded) {
      try {
        const data = await apiFetch("/signals?status=new&limit=1", { method: "GET" });
        count = data.counts.new;
      } catch {
        return;
      }
    }
    const badge = $("#signalNavBadge");
    if (!badge) return;
    badge.textContent = count > 99 ? "99+" : String(count);
    badge.hidden = !count;
  },

  selectedCampaign() {
    return this.campaigns.find((c) => c.id === this.campaignId) || null;
  },

  async selectCampaign(id) {
    this.campaignId = id;
    if (id) localStorage.setItem(SIGNAL_CAMPAIGN_KEY, id);
    else localStorage.removeItem(SIGNAL_CAMPAIGN_KEY);
    this.lastResult = null;
    this.expanded.clear();
    await Promise.all([this.loadSignals(false), this.loadSettings()]);
    this.renderControls();
  },

  setTab(tab) {
    if (!["new", "approved", "dismissed"].includes(tab) || tab === this.tab) return;
    this.tab = tab;
    this.expanded.clear();
    this.loadSignals(false);
  },

  renderControls() {
    const select = $("#signalCampaignSelect");
    if (select) {
      select.innerHTML = '<option value="">All campaigns</option>' + this.campaigns
        .map((c) => `<option value="${escapeHtml(c.id)}">${escapeHtml(c.name)}</option>`)
        .join("");
      select.value = this.campaignId;
    }
    const budget = this.budget;
    const maxPerScan = budget?.max_per_scan ?? 4;
    const campaign = this.selectedCampaign();
    const hasIcp = Boolean((campaign?.icp_description || "").trim());
    const overBudget = budget ? budget.used_today + maxPerScan > budget.daily_cap : false;

    const scanButton = $("#btnSignalScan");
    const scanHint = $("#signalScanHint");
    if (scanButton) {
      scanButton.disabled = this.scanning || !campaign || !hasIcp || (budget && !budget.tavily_configured) || overBudget;
      scanButton.textContent = this.scanning ? "Scanning..." : "Scan now";
    }
    if (scanHint) {
      let hint = `Uses up to ${maxPerScan} Tavily credits`;
      if (budget && !budget.tavily_configured) hint = "Add TAVILY_API_KEY to .env to scan";
      else if (!campaign) hint = `Choose a campaign to scan. ${hint}`;
      else if (!hasIcp) hint = "Add an ICP to this campaign first";
      else if (overBudget) hint = "Daily search budget reached. Resets at midnight UTC.";
      scanHint.textContent = hint;
    }

    const budgetLine = $("#signalBudgetLine");
    if (budgetLine) {
      budgetLine.hidden = !budget;
      if (budget) budgetLine.textContent = `${budget.used_today} of ${budget.daily_cap} searches used today`;
    }

    const autoField = $("#signalAutoField");
    const autoInput = $("#signalAutoScan");
    const autoHint = $("#signalAutoHint");
    if (autoField) autoField.hidden = !campaign;
    if (autoInput) {
      autoInput.checked = Boolean(this.settings?.auto_scan);
      autoInput.disabled = !this.settings || !hasIcp;
    }
    if (autoHint) {
      autoHint.textContent = budget && !budget.autoscan_enabled
        ? "Auto-scan is turned off on this server (SIGNAL_AUTOSCAN_ENABLED)"
        : `Scans once a day, up to ${maxPerScan} credits per scan`;
    }

    const sample = $("#signalSampleLink");
    if (sample) sample.hidden = !budget?.dev_mode;

    this.renderLastScan();
  },

  renderLastScan() {
    const line = $("#signalLastScan");
    if (!line) return;
    const last = this.settings?.last_scan;
    if (!this.campaignId || !last) {
      line.hidden = true;
      return;
    }
    line.hidden = false;
    line.classList.toggle("is-error", last.status === "failed");
    const when = last.finished_at ? Leads.timeAgo(last.finished_at) : "";
    if (last.status === "running") line.textContent = "A scan is running...";
    else if (last.status === "failed") line.textContent = `Last scan ${when} failed: ${last.error || "unknown error"}`;
    else line.textContent = `Last scan ${when}: ${last.created ?? 0} new, ${plural(last.credits_used, "credit")}`;
  },

  renderTabs() {
    $$("#signalTabs [data-signal-tab]").forEach((button) => {
      const tab = button.dataset.signalTab;
      const label = tab.charAt(0).toUpperCase() + tab.slice(1);
      button.textContent = `${label} (${this.counts[tab] || 0})`;
      button.classList.toggle("is-active", tab === this.tab);
      button.setAttribute("aria-selected", tab === this.tab ? "true" : "false");
    });
  },

  emptyTemplate() {
    if (!this.campaigns.length) {
      return `
        <div class="empty-state signal-empty">
          <strong>Create a campaign with an ICP first</strong>
          <span>The Signal Watcher plans its searches from your campaign's ideal customer profile.</span>
          <button class="btn-outline" type="button" data-signal-action="goto-campaigns">Go to Campaigns</button>
        </div>`;
    }
    const totalAll = (this.counts.new || 0) + (this.counts.approved || 0) + (this.counts.dismissed || 0);
    if (this.tab === "new" && this.lastResult && this.lastResult.created === 0) {
      return `
        <div class="empty-state signal-empty">
          <strong>No new signals this time</strong>
          <span>Your ICP may be too narrow, nothing recent matched it, or every company found is already in your pipeline. Try broadening the ICP or scan again in a few days.</span>
        </div>`;
    }
    if (!totalAll) {
      return `
        <div class="empty-state signal-empty">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M13 2 5 14h6l-1 8 9-13h-6z" /></svg>
          <strong>No signals yet</strong>
          <span>Choose a campaign and click Scan now.</span>
        </div>`;
    }
    const text = { new: "No new signals to review.", approved: "No approved signals yet.", dismissed: "No dismissed signals." }[this.tab];
    return `<p class="email-settings-muted signal-empty-line">${text}</p>`;
  },

  renderList() {
    const list = $("#signalList");
    if (!list) return;
    if (this.loadFailed && !this.items.length) {
      list.innerHTML = '<p class="email-settings-muted">Signals unavailable. Is the API running?</p>';
    } else {
      list.innerHTML = this.items.length ? this.items.map((item) => this.cardTemplate(item)).join("") : this.emptyTemplate();
    }
    const more = $("#signalMore");
    if (more) more.hidden = this.items.length >= this.total;
  },

  formatEventDate(value) {
    if (!value) return '<span class="signal-date unknown">Date unknown</span>';
    const date = new Date(`${value}T00:00:00`);
    if (Number.isNaN(date.getTime())) return '<span class="signal-date unknown">Date unknown</span>';
    const opts = { month: "short", day: "numeric" };
    if (date.getFullYear() !== new Date().getFullYear()) opts.year = "numeric";
    return `<span class="signal-date">${escapeHtml(date.toLocaleDateString("en-US", opts))}</span>`;
  },

  cardTemplate(item) {
    const id = escapeHtml(item.id);
    const strength = SIGNAL_STRENGTH_LABELS[item.signal_strength] ? item.signal_strength : "low";
    const typeLabel = SIGNAL_TYPE_LABELS[item.signal_type] || capitalize(item.signal_type || "signal");
    const url = safeExternalUrl(item.evidence_url);
    const quote = item.evidence_quote || "";
    const expanded = this.expanded.has(item.id);
    const busy = this.busy[item.id];
    const domainError = this.domainErrors[item.id];

    const domainBlock = item.company_domain
      ? `<span class="signal-domain">${escapeHtml(item.company_domain)}</span>`
      : item.status === "new"
        ? `<label class="signal-domain-field ${domainError ? "has-error" : ""}">
             <input type="text" placeholder="Add domain, e.g. acme.com" data-signal-domain="${id}" aria-label="Company domain for ${escapeHtml(item.company_name)}" autocomplete="off" />
           </label>`
        : '<span class="signal-domain">No domain</span>';

    const points = (item.matched_icp_points || []).map((p) => `<li>${escapeHtml(p)}</li>`).join("");
    const why = item.fit_reason || points
      ? `<details class="signal-why">
           <summary>Why it fits</summary>
           ${item.fit_reason ? `<p>${escapeHtml(item.fit_reason)}</p>` : ""}
           ${points ? `<ul>${points}</ul>` : ""}
         </details>`
      : "";

    let actions = "";
    if (item.status === "new") {
      actions = `
        <button class="btn-filled" type="button" data-signal-action="approve" data-id="${id}" ${busy ? "disabled" : ""}>${busy === "approve" ? "Adding..." : "Approve"}</button>
        <button class="btn-outline" type="button" data-signal-action="approve-run" data-id="${id}" ${busy ? "disabled" : ""}>${busy === "approve-run" ? "Starting..." : "Approve &amp; run"}</button>
        <button class="btn-ghost" type="button" data-signal-action="dismiss" data-id="${id}" ${busy ? "disabled" : ""}>Dismiss</button>`;
    } else if (item.status === "dismissed") {
      actions = `<button class="btn-outline" type="button" data-signal-action="restore" data-id="${id}" ${busy ? "disabled" : ""}>Restore</button>`;
    } else if (item.lead_id) {
      actions = `<button class="btn-outline" type="button" data-signal-action="view-lead" data-id="${id}" data-lead-id="${escapeHtml(item.lead_id)}">View lead</button>`;
    }

    return `
      <article class="signal-card" data-signal-id="${id}">
        <div class="signal-card-head">
          <div class="signal-company">
            <strong>${escapeHtml(item.company_name)}</strong>
            ${domainBlock}
            ${item.sample ? '<span class="signal-sample">Sample</span>' : ""}
          </div>
          <div class="signal-tags">
            <span class="lead-signal ${strength}"><span aria-hidden="true">&#9889;</span>${SIGNAL_STRENGTH_LABELS[strength]}</span>
            <span class="playbook-chip signal-type ${escapeHtml(item.signal_type)}">${escapeHtml(typeLabel)}</span>
            ${item.fit_score != null ? `<span class="playbook-chip">Fit ${escapeHtml(item.fit_score)}</span>` : ""}
            ${item.campaign_name ? `<span class="signal-campaign">${escapeHtml(item.campaign_name)}</span>` : ""}
          </div>
        </div>
        <p class="signal-trigger">${escapeHtml(item.trigger_reason)}</p>
        <div class="signal-evidence">
          ${quote ? `<blockquote class="${expanded ? "is-expanded" : ""}">${escapeHtml(quote)}</blockquote>` : ""}
          ${quote.length > 160 ? `<button class="link-button signal-more-link" type="button" data-signal-action="toggle-quote" data-id="${id}">${expanded ? "show less" : "show more"}</button>` : ""}
          <div class="signal-source">
            ${url ? `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">Source: ${escapeHtml(item.evidence_host || "link")}</a>` : "<span>Source unavailable</span>"}
            ${this.formatEventDate(item.event_date)}
          </div>
        </div>
        ${why}
        ${domainError ? `<p class="signal-domain-error">${escapeHtml(domainError)}</p>` : ""}
        <div class="signal-actions">${actions}</div>
      </article>`;
  },

  toggleQuote(id) {
    if (this.expanded.has(id)) this.expanded.delete(id);
    else this.expanded.add(id);
    this.renderList();
  },

  startCycling() {
    const progress = $("#signalProgress");
    const text = $("#signalProgressText");
    this.scanStep = 0;
    if (text) text.textContent = SIGNAL_SCAN_STEPS[0];
    if (progress) progress.hidden = false;
    window.clearInterval(this.scanTimer);
    this.scanTimer = window.setInterval(() => {
      this.scanStep = (this.scanStep + 1) % SIGNAL_SCAN_STEPS.length;
      if (text) text.textContent = SIGNAL_SCAN_STEPS[this.scanStep];
    }, 2500);
  },

  stopCycling() {
    window.clearInterval(this.scanTimer);
    this.scanTimer = null;
    const progress = $("#signalProgress");
    if (progress) progress.hidden = true;
  },

  async scan() {
    if (this.scanning || !this.campaignId) return;
    const campaignId = this.campaignId;
    this.scanning = true;
    this.lastResult = null;
    $("#signalSummary").hidden = true;
    this.renderControls();
    this.startCycling();
    try {
      const result = await apiFetch(`/campaigns/${campaignId}/signals/scan`, { method: "POST" });
      this.lastResult = result;
      showToast(`Found ${plural(result.created, "new signal")}`);
      const d = result.dropped || {};
      const summary = $("#signalSummary");
      if (summary) {
        summary.textContent = `${result.duplicates || 0} already in your pipeline, ${d.unverifiable || 0} dropped (could not verify), ${d.low_fit || 0} low fit, ${d.stale || 0} too old`;
        summary.hidden = false;
      }
      this.tab = "new";
    } catch (error) {
      showToast(error.message, null, { error: true });
    } finally {
      this.scanning = false;
      this.stopCycling();
      await Promise.all([this.loadBudget(), this.loadSettings(), this.loadSignals(false)]);
      this.renderControls();
    }
  },

  async setAutoScan(enabled) {
    if (!this.campaignId) return;
    const input = $("#signalAutoScan");
    if (input) input.disabled = true;
    try {
      this.settings = await apiFetch(`/campaigns/${this.campaignId}/signal-settings`, {
        method: "PUT",
        body: JSON.stringify({ auto_scan: enabled }),
      });
      showToast(enabled ? "Auto-scan on for this campaign" : "Auto-scan off");
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
    this.renderControls();
  },

  async approve(id) {
    const item = this.items.find((i) => i.id === id);
    if (!item || this.busy[id]) return;
    let domain = null;
    if (!item.company_domain) {
      const input = $(`[data-signal-domain="${CSS.escape(id)}"]`);
      domain = (input?.value || "").trim();
      if (!domain) {
        this.domainErrors[id] = "Add the company domain first";
        this.renderList();
        $(`[data-signal-domain="${CSS.escape(id)}"]`)?.focus();
        return;
      }
    }
    this.busy[id] = "approve";
    this.renderList();
    try {
      const result = await apiFetch(`/signals/${id}/approve`, {
        method: "POST",
        body: JSON.stringify(domain ? { domain } : {}),
      });
      delete this.domainErrors[id];
      showToast(result.created ? "Added to pipeline" : "Already in your pipeline: linked to the existing lead", {
        label: "Open lead",
        onClick: () => this.openLead(result.lead_id),
      });
    } catch (error) {
      if (!item.company_domain) {
        this.domainErrors[id] = error.message;
        // keep what the user typed
        delete this.busy[id];
        this.renderList();
        const input = $(`[data-signal-domain="${CSS.escape(id)}"]`);
        if (input) input.value = domain || "";
        return;
      }
      showToast(error.message, null, { error: true });
    }
    delete this.busy[id];
    await this.loadSignals(false);
  },

  // Approve, then start the pipeline on the lead it created or linked.
  approveAndRun(id) {
    const item = this.items.find((i) => i.id === id);
    if (!item || this.busy[id]) return;
    let domain = null;
    if (!item.company_domain) {
      domain = ($(`[data-signal-domain="${CSS.escape(id)}"]`)?.value || "").trim();
      if (!domain) {
        this.domainErrors[id] = "Add the company domain first";
        this.renderList();
        $(`[data-signal-domain="${CSS.escape(id)}"]`)?.focus();
        return;
      }
    }
    PipelineConfirm.open(
      "/pipeline/plan",
      async () => {
        this.busy[id] = "approve-run";
        this.renderList();
        let approved;
        try {
          approved = await apiFetch(`/signals/${id}/approve`, {
            method: "POST",
            body: JSON.stringify(domain ? { domain } : {}),
          });
          delete this.domainErrors[id];
        } catch (error) {
          delete this.busy[id];
          if (!item.company_domain) this.domainErrors[id] = error.message;
          await this.loadSignals(false);
          throw error;
        }
        const openLead = { label: "Open lead", onClick: () => this.openLead(approved.lead_id) };
        try {
          await apiFetch(`/leads/${approved.lead_id}/pipeline/run`, {
            method: "POST",
            body: JSON.stringify({ trigger: "signal" }),
          });
          showToast("Pipeline started", openLead);
        } catch (error) {
          showToast(`Added to pipeline, but the run did not start: ${error.message}`, openLead, { error: true });
        }
        delete this.busy[id];
        await this.loadSignals(false);
      },
      "Approve this signal, then research it, find a contact, build a persona and draft emails. Nothing is sent.",
    );
  },

  async act(id, action, message) {
    if (this.busy[id]) return;
    this.busy[id] = action;
    this.renderList();
    try {
      await apiFetch(`/signals/${id}/${action}`, { method: "POST" });
      showToast(message);
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
    delete this.busy[id];
    await this.loadSignals(false);
  },

  openLead(leadId) {
    if (!leadId) return;
    setSection("leads");
    Leads.openPanel({ id: leadId });
  },

  async addSamples() {
    const params = this.campaignId ? `?campaign_id=${encodeURIComponent(this.campaignId)}` : "";
    try {
      const result = await apiFetch(`/dev/signals/sample${params}`, { method: "POST" });
      showToast(result.created ? `Added ${plural(result.created, "sample signal")}` : "Sample signals are already here");
      this.tab = "new";
      await this.loadSignals(false);
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
  },
};

const PIPELINE_TERMINAL = ["input-required", "completed", "failed", "canceled"];
const PIPELINE_POLL_MS = 2000;
const PIPELINE_AGENT_LABELS = {
  orchestrator: "Orchestrator",
  lead_researcher: "Lead Researcher",
  contact_finder: "Contact Finder",
  persona_builder: "Persona Builder",
  message_writer: "Message Writer",
  user: "You",
};
const PIPELINE_TRIGGER_LABELS = { manual: "Manual", signal: "Signal", resume: "Resume", api: "API", a2a: "A2A" };

// Public API / A2A runs get a chip (Feature 23). A resume of an A2A task keeps its A2A chip.
const PIPELINE_SOURCE_CHIPS = { api: "api", a2a: "a2a", public_api: "api" };
function pipelineTriggerCell(run, sources = {}) {
  const chip = PIPELINE_SOURCE_CHIPS[run.trigger] || PIPELINE_SOURCE_CHIPS[sources[run.id]];
  const label = run.trigger === "api" || run.trigger === "a2a" ? "" : escapeHtml(PIPELINE_TRIGGER_LABELS[run.trigger] || run.trigger);
  return `${label}${chip ? ` <span class="pipe-chip is-trigger-${chip}">${chip}</span>` : ""}`;
}
async function pipelineRunSources() {
  try {
    return await apiFetch("/developer/run-sources", { method: "GET" });
  } catch {
    return {};
  }
}
const PIPELINE_STATUS_LABELS = {
  queued: "Queued",
  running: "Running",
  "input-required": "Needs your input",
  completed: "Completed",
  failed: "Failed",
  canceled: "Canceled",
};

function formatDuration(ms) {
  if (ms === null || ms === undefined) return "";
  if (ms < 1000) return `${ms}ms`;
  const seconds = Math.round(ms / 1000);
  if (seconds < 60) return `${seconds}s`;
  return `${Math.floor(seconds / 60)}m ${seconds % 60}s`;
}

function pipelineStatusChip(status) {
  const label = PIPELINE_STATUS_LABELS[status] || capitalize(status || "");
  return `<span class="pipe-chip is-${escapeHtml(status || "pending")}">${escapeHtml(label)}</span>`;
}

function pipelineCreditsText(credits) {
  const parts = [];
  if (credits.apollo) parts.push(`Apollo ${credits.apollo}`);
  if (credits.prospeo) parts.push(`Prospeo up to ${credits.prospeo}`);
  if (credits.tavily) parts.push(`Tavily ${credits.tavily}`);
  if (credits.openrouter_calls) parts.push(`AI calls ${credits.openrouter_calls}`);
  return parts.join(", ");
}

// Confirm modal shared by the lead panel and Signals "Approve & run".
const PipelineConfirm = {
  onRun: null,
  initialized: false,

  init() {
    if (this.initialized) return;
    this.initialized = true;
    const close = () => this.close();
    $("#btnClosePipelineConfirm")?.addEventListener("click", close);
    $("#btnPipelineConfirmCancel")?.addEventListener("click", close);
    $("#pipelineConfirmModal")?.addEventListener("click", (event) => {
      if (event.target.id === "pipelineConfirmModal") close();
    });
    $("#btnPipelineConfirmRun")?.addEventListener("click", async () => {
      const button = $("#btnPipelineConfirmRun");
      if (!this.onRun || button.disabled) return;
      button.disabled = true;
      button.textContent = "Starting...";
      const run = this.onRun;
      try {
        await run();
        this.close();
      } catch (error) {
        showToast(error.message, null, { error: true });
        button.disabled = false;
        button.textContent = "Run";
      }
    });
  },

  // planPath: /leads/{id}/pipeline/plan or /pipeline/plan (a lead not created yet)
  async open(planPath, onRun, subtitle = null) {
    this.init();
    this.onRun = null;
    const body = $("#pipelineConfirmBody");
    const button = $("#btnPipelineConfirmRun");
    if (subtitle) $("#pipelineConfirmSub").textContent = subtitle;
    else $("#pipelineConfirmSub").textContent = "Research, contacts, persona and email drafts. Nothing is sent: drafts wait for your approval.";
    body.innerHTML = '<div class="panel-empty">Loading plan...</div>';
    button.disabled = true;
    button.textContent = "Run";
    $("#pipelineConfirmModal")?.removeAttribute("hidden");
    let plan;
    try {
      plan = await apiFetch(planPath, { method: "GET" });
    } catch (error) {
      body.innerHTML = `<p class="pipeline-plan-error">${escapeHtml(error.message)}</p>`;
      return;
    }
    if (plan.nothing_to_run) {
      body.innerHTML = `<p class="pipeline-plan-nothing">${escapeHtml(plan.nothing_reason || "Nothing to run: drafts already exist")}</p>`;
      return;
    }
    const steps = plan.steps
      .map((step) => {
        const credits = pipelineCreditsText(step.est_credits);
        const detail = step.will_run
          ? step.cached
            ? "Will run · cached, no credits"
            : `Will run${credits ? ` · ${escapeHtml(credits)}` : ""}`
          : `Skipped: ${escapeHtml(step.skip_reason || "")}`;
        return `<li class="${step.will_run ? "will-run" : "will-skip"}"><strong>${escapeHtml(step.label)}</strong><span>${detail}</span></li>`;
      })
      .join("");
    const totals = pipelineCreditsText(plan.totals) || "No paid API calls";
    const capped = plan.runs_today >= plan.daily_cap;
    body.innerHTML = `
      <ol class="pipeline-plan-steps">${steps}</ol>
      <div class="pipeline-plan-totals"><span>Estimated credits</span><strong>${escapeHtml(totals)}</strong></div>
      <p class="pipeline-plan-note">Estimates are upper limits; cached data costs nothing.</p>
      <p class="pipeline-plan-budget ${capped ? "is-capped" : ""}">${plan.runs_today} of ${plan.daily_cap} runs used today${capped ? " · daily limit reached" : ""}</p>`;
    if (!capped) {
      this.onRun = onRun;
      button.disabled = false;
    }
  },

  close() {
    $("#pipelineConfirmModal")?.setAttribute("hidden", "");
    this.onRun = null;
  },
};

const PipelineMessages = {
  initialized: false,

  init() {
    if (this.initialized) return;
    this.initialized = true;
    const close = () => $("#agentMessagesModal")?.setAttribute("hidden", "");
    $("#btnCloseAgentMessages")?.addEventListener("click", close);
    $("#agentMessagesModal")?.addEventListener("click", (event) => {
      if (event.target.id === "agentMessagesModal") close();
    });
  },

  async open(runId) {
    this.init();
    if (!runId) return;
    const log = $("#agentMessagesLog");
    $("#agentMessagesContext").innerHTML = `Context id <code>${escapeHtml(runId)}</code>`;
    Promise.all([apiFetch(`/pipeline/runs/${runId}`, { method: "GET" }), pipelineRunSources()])
      .then(([run, sources]) => {
        const chip = PIPELINE_SOURCE_CHIPS[run.trigger] || PIPELINE_SOURCE_CHIPS[sources[run.id]];
        if (chip) $("#agentMessagesContext").innerHTML += ` <span class="pipe-chip is-trigger-${chip}">${chip}</span>`;
      })
      .catch(() => {});
    log.innerHTML = '<div class="panel-empty">Loading...</div>';
    $("#agentMessagesModal")?.removeAttribute("hidden");
    try {
      const messages = await apiFetch(`/pipeline/runs/${runId}/messages`, { method: "GET" });
      log.innerHTML = messages.length
        ? messages.map((m) => this.rowTemplate(m)).join("")
        : '<div class="panel-empty">No messages yet</div>';
    } catch (error) {
      log.innerHTML = `<div class="panel-empty">${escapeHtml(error.message)}</div>`;
    }
  },

  rowTemplate(m) {
    const time = new Date(m.created_at).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", second: "2-digit" });
    const text = (m.parts || []).filter((p) => p.kind === "text").map((p) => p.text).join(" ");
    const from = PIPELINE_AGENT_LABELS[m.from_agent] || m.from_agent;
    const to = PIPELINE_AGENT_LABELS[m.to_agent] || m.to_agent;
    const json = JSON.stringify({ messageId: m.messageId, taskId: m.taskId, role: m.role, parts: m.parts, metadata: m.metadata }, null, 2);
    return `
      <article class="agent-message-row">
        <div class="agent-message-meta">
          <time>${escapeHtml(time)}</time>
          <strong>${escapeHtml(from)} &rarr; ${escapeHtml(to)}</strong>
          <span class="pipe-chip is-kind">${escapeHtml(m.kind)}</span>
          <span class="pipe-chip is-${escapeHtml(m.state)}">${escapeHtml(m.state)}</span>
        </div>
        <p>${escapeHtml(text)}</p>
        <details><summary>Parts (JSON)</summary><pre>${escapeHtml(json)}</pre></details>
      </article>`;
  },
};

const LeadPipeline = {
  leadId: null,
  run: null,
  loaded: false,
  pollTimer: null,
  busy: false,
  initialized: false,

  init() {
    if (this.initialized) return;
    const panel = $("#leadDetailPanel");
    if (!panel) return;
    this.initialized = true;
    panel.addEventListener("click", (event) => {
      const el = event.target.closest("[data-pipeline-action]");
      if (!el) return;
      const action = el.dataset.pipelineAction;
      if (action === "run" || action === "retry") this.confirmRun();
      if (action === "cancel") this.cancel();
      if (action === "continue") this.start({ contact_confirmed: true, trigger: "resume" });
      if (action === "choose") this.scrollToContacts();
      if (action === "open-drafts") Leads.setPanelTab("messages");
      if (action === "messages") PipelineMessages.open(this.run?.id);
    });
  },

  async open(lead) {
    this.init();
    this.stopPolling();
    this.leadId = lead?.id || null;
    this.run = null;
    this.loaded = false;
    this.render();
    const leadId = this.leadId;
    if (!leadId) return;
    try {
      const runs = await apiFetch(`/pipeline/runs?lead_id=${leadId}&limit=1`, { method: "GET" });
      if (leadId !== this.leadId) return;
      this.run = runs[0] || null;
    } catch {
      this.run = null;
    }
    this.loaded = true;
    this.render();
    if (this.run && !PIPELINE_TERMINAL.includes(this.run.status)) this.startPolling();
  },

  close() {
    this.stopPolling();
    this.leadId = null;
    this.run = null;
  },

  // renderPanel() rebuilds the Overview tab; put the card back at the top each time.
  mount() {
    const overview = $("#leadTabOverview");
    if (!overview) return;
    if (!$("#leadPipelineCard")) {
      const section = document.createElement("section");
      section.className = "panel-section lead-pipeline";
      section.id = "leadPipelineCard";
      overview.prepend(section);
    }
    this.render();
  },

  confirmRun() {
    const leadId = this.leadId;
    if (!leadId) return;
    PipelineConfirm.open(`/leads/${leadId}/pipeline/plan`, () => this.start({ trigger: "manual" }, leadId));
  },

  async start(body, leadId = this.leadId) {
    if (!leadId || this.busy) return;
    this.busy = true;
    this.render();
    try {
      const result = await apiFetch(`/leads/${leadId}/pipeline/run`, { method: "POST", body: JSON.stringify(body) });
      if (leadId === this.leadId) {
        this.run = await apiFetch(`/pipeline/runs/${result.run_id}`, { method: "GET" });
        this.startPolling();
      }
      showToast("Pipeline started");
    } catch (error) {
      showToast(error.message, null, { error: true });
      throw error;
    } finally {
      this.busy = false;
      this.render();
    }
  },

  async cancel() {
    if (!this.run) return;
    try {
      this.run = await apiFetch(`/pipeline/runs/${this.run.id}/cancel`, { method: "POST" });
      showToast("Canceling after the current step");
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
    this.render();
  },

  startPolling() {
    this.stopPolling();
    this.pollTimer = window.setInterval(() => this.poll(), PIPELINE_POLL_MS);
  },

  stopPolling() {
    if (this.pollTimer) window.clearInterval(this.pollTimer);
    this.pollTimer = null;
  },

  async poll() {
    const run = this.run;
    if (!run) return this.stopPolling();
    try {
      const fresh = await apiFetch(`/pipeline/runs/${run.id}`, { method: "GET" });
      if (!this.run || this.run.id !== run.id) return;
      const changed = JSON.stringify(fresh.steps) !== JSON.stringify(this.run.steps);
      this.run = fresh;
      if (PIPELINE_TERMINAL.includes(fresh.status)) {
        this.stopPolling();
        await this.refreshLead();
        Leads.load?.();
      } else if (changed) {
        // A step finished: show its output (profile, contact, persona) as it lands.
        await this.refreshLead();
      }
    } catch {
      // keep polling; a missed tick is harmless
    }
    this.render();
  },

  async refreshLead() {
    const leadId = this.leadId;
    if (!leadId || Leads.selectedLead?.id !== leadId) return;
    try {
      const profile = await Leads.fetchLeadProfile(leadId);
      Leads.selectedProfile = profile;
      Leads.selectedLead = profile.lead;
    } catch {
      try {
        Leads.selectedLead = await apiFetch(`/leads/${leadId}`, { method: "GET" });
      } catch {
        return;
      }
    }
    if (leadId !== this.leadId) return;
    Leads.selectedAgentRuns = await Leads.fetchAgentRuns(leadId);
    Leads.renderPanel();
    await LeadMessages.load();
    LeadMessages.render();
  },

  scrollToContacts() {
    const target = $("#leadTabOverview .contact-card, #leadTabOverview .contact-empty");
    target?.closest(".panel-section")?.scrollIntoView({ behavior: "smooth", block: "start" });
  },

  elapsed(run) {
    const start = run.started_at || run.created_at;
    const end = run.finished_at ? new Date(run.finished_at) : new Date();
    return formatDuration(Math.max(0, end - new Date(start)));
  },

  stepTemplate(step, runStatus) {
    const done = PIPELINE_TERMINAL.includes(runStatus);
    let status = step.status;
    if ((status === "pending" && done) || status === "not_run") status = "not_run";
    const labels = {
      pending: "Pending",
      running: "Running",
      done: `Done${step.duration_ms !== null && step.duration_ms !== undefined ? ` · ${formatDuration(step.duration_ms)}` : ""}`,
      skipped: "Skipped",
      failed: "Failed",
      "input-required": "Needs input",
      not_run: "Not run",
    };
    let detail = "";
    if (status === "skipped") detail = step.reason;
    else if (status === "failed") detail = step.error;
    else if (status === "input-required") detail = step.reason;
    else if (status === "done") detail = step.summary;
    return `
      <li class="pipe-step is-${escapeHtml(status)}">
        <span class="pipe-step-dot" aria-hidden="true"></span>
        <div>
          <div class="pipe-step-head"><strong>${escapeHtml(step.label)}</strong><span class="pipe-chip is-${escapeHtml(status)}">${escapeHtml(labels[status] || status)}</span></div>
          ${detail ? `<p>${escapeHtml(detail)}</p>` : ""}
        </div>
      </li>`;
  },

  bannerTemplate(run) {
    if (run.status === "input-required") {
      const info = run.input_required || {};
      const buttons =
        info.reason === "choose_contact"
          ? `<div class="pipe-banner-actions">
               <button class="btn-outline" type="button" data-pipeline-action="choose">Choose contact</button>
               ${info.current_contact ? `<button class="btn-filled" type="button" data-pipeline-action="continue" ${this.busy ? "disabled" : ""}>Continue with ${escapeHtml(info.current_contact)}</button>` : ""}
             </div>`
          : "";
      return `<div class="pipe-banner is-input"><strong>Needs your input</strong><p>${escapeHtml(info.message || run.summary || "")}</p>${buttons}</div>`;
    }
    if (run.status === "completed") {
      return `<div class="pipe-banner is-done"><p>${escapeHtml(run.summary || "Pipeline finished")}</p>
        <div class="pipe-banner-actions"><button class="btn-filled" type="button" data-pipeline-action="open-drafts">Open drafts</button></div></div>`;
    }
    if (run.status === "failed") {
      return `<div class="pipe-banner is-failed"><strong>Pipeline failed</strong><p>${escapeHtml(run.error || "Unknown error")}</p>
        <div class="pipe-banner-actions"><button class="btn-outline" type="button" data-pipeline-action="retry" ${this.busy ? "disabled" : ""}>Retry</button></div></div>`;
    }
    if (run.status === "canceled") {
      return `<div class="pipe-banner"><p>${escapeHtml(run.summary || "Run canceled")}</p>
        <div class="pipe-banner-actions"><button class="btn-outline" type="button" data-pipeline-action="run" ${this.busy ? "disabled" : ""}>Run pipeline</button></div></div>`;
    }
    return "";
  },

  render() {
    const card = $("#leadPipelineCard");
    if (!card) return;
    const run = this.run;
    const head = '<div class="pipe-card-head"><h3>Pipeline</h3>';
    const link = run ? '<button class="link-button pipe-messages-link" type="button" data-pipeline-action="messages">View agent messages</button>' : "";
    if (!this.loaded) {
      card.innerHTML = `${head}</div><p class="pipe-muted">Loading...</p>`;
      return;
    }
    if (!run) {
      card.innerHTML = `${head}</div>
        <p class="pipe-muted">Run the full pipeline: research, contacts, persona, drafts</p>
        <button class="btn-filled pipe-run-button" type="button" data-pipeline-action="run" ${this.busy ? "disabled" : ""}>${this.busy ? "Starting..." : "Run pipeline"}</button>`;
      return;
    }
    const active = !PIPELINE_TERMINAL.includes(run.status);
    const controls = active
      ? `<span class="pipe-elapsed">${escapeHtml(this.elapsed(run))}</span>${
          run.cancel_requested
            ? '<span class="pipe-muted">Canceling...</span>'
            : '<button class="link-button" type="button" data-pipeline-action="cancel">Cancel</button>'
        }`
      : `<span class="pipe-elapsed">${escapeHtml(this.elapsed(run))}</span>`;
    card.innerHTML = `${head}<div class="pipe-card-meta">${pipelineStatusChip(run.status)}${controls}</div></div>
      ${this.bannerTemplate(run)}
      <ol class="pipe-timeline">${run.steps.map((s) => this.stepTemplate(s, run.status)).join("")}</ol>
      ${link}`;
  },
};

const PipelineRuns = {
  timer: null,
  initialized: false,

  init() {
    if (this.initialized) return;
    this.initialized = true;
    $("#pipelineRunsTable")?.addEventListener("click", (event) => {
      const el = event.target.closest("[data-run-messages]");
      if (el) PipelineMessages.open(el.dataset.runMessages);
    });
  },

  start() {
    this.init();
    this.load();
    if (!this.timer) this.timer = window.setInterval(() => this.load(), 10000);
  },

  stop() {
    if (this.timer) window.clearInterval(this.timer);
    this.timer = null;
  },

  async load() {
    const table = $("#pipelineRunsTable");
    if (!table) return;
    try {
      const [runs, budget] = await Promise.all([
        apiFetch("/pipeline/runs?limit=20", { method: "GET" }),
        apiFetch("/pipeline/budget", { method: "GET" }),
        pipelineRunSources().then((sources) => { this.sources = sources; }),
      ]);
      $("#pipelineRunsBudget").textContent = `${budget.runs_today} of ${budget.daily_cap} runs today · ${budget.running} running`;
      table.innerHTML = runs.length ? this.tableTemplate(runs) : '<div class="panel-empty">No pipeline runs yet. Open a lead and click Run pipeline.</div>';
    } catch (error) {
      table.innerHTML = `<div class="panel-empty">${escapeHtml(error.message)}</div>`;
    }
  },

  tableTemplate(runs) {
    const rows = runs
      .map((run) => {
        const dots = run.steps
          .map((s) => {
            const status = s.status === "pending" && PIPELINE_TERMINAL.includes(run.status) ? "not_run" : s.status;
            return `<span class="pipe-dot is-${escapeHtml(status)}" title="${escapeHtml(`${s.label}: ${status.replace("_", " ")}`)}"></span>`;
          })
          .join("");
        return `
          <tr>
            <td><strong>${escapeHtml(run.company_name || "Lead")}</strong>${run.contact_name ? `<span>${escapeHtml(run.contact_name)}</span>` : ""}</td>
            <td>${pipelineTriggerCell(run, this.sources)}</td>
            <td>${pipelineStatusChip(run.status)}</td>
            <td><div class="pipe-dots">${dots}</div></td>
            <td>${escapeHtml(formatDuration(run.duration_ms) || "-")}</td>
            <td>${escapeHtml(Leads.timeAgo(run.started_at || run.created_at))}</td>
            <td><button class="link-button" type="button" data-run-messages="${escapeHtml(run.id)}">View</button></td>
          </tr>`;
      })
      .join("");
    return `<table class="pipeline-runs-table">
      <thead><tr><th>Lead</th><th>Trigger</th><th>Status</th><th>Steps</th><th>Duration</th><th>Started</th><th></th></tr></thead>
      <tbody>${rows}</tbody></table>`;
  },
};

// ---------------------------------------------------------------- Dashboard (Feature 20)

const ACTIVITY_ICONS = {
  email_sent: '<path d="M4 6h16v12H4zM4 7l8 6 8-6" />',
  reply: '<path d="M10 8 5 12l5 4M5 12h9a5 5 0 0 1 5 5v1" />',
  lead_added: '<path d="M16 11a4 4 0 1 0-8 0M4 20a6 6 0 0 1 12 0M19 8v6M16 11h6" />',
  research: '<path d="M11 18a7 7 0 1 1 0-14 7 7 0 0 1 0 14zM16 16l4 4" />',
  signal: '<path d="M13 2 5 14h6l-1 8 9-13h-6z" />',
  pipeline: '<path d="M5 6h4v4H5zM15 14h4v4h-4zM9 8h4a2 2 0 0 1 2 2v4" />',
  loss_report: '<path d="M4 20V4M4 20h16M8 9l4 4 3-3 5 5" />',
};

const Dashboard = {
  seq: 0,

  async load() {
    const seq = ++this.seq;
    const [overview, activity] = await Promise.all([
      apiFetch("/analytics/overview?days=30&mode=auto", { method: "GET" }).catch(() => null),
      apiFetch("/analytics/activity?limit=20", { method: "GET" }).catch(() => null),
    ]);
    if (seq !== this.seq) return;
    if (overview?.dashboard) {
      const d = overview.dashboard;
      const set = (id, value) => {
        const el = $(id);
        if (el) el.textContent = value;
      };
      set("#stat-leads", d.total_leads);
      set("#stat-campaigns", d.active_campaigns);
      set("#stat-emails", d.emails_sent);
      set("#stat-meetings", d.meetings_booked);
      const emailNote = $("#stat-emails")?.parentElement?.querySelector("small");
      if (emailNote) {
        emailNote.textContent = overview.mode_resolved === "live" ? "live outreach" : "includes test-mode sends";
      }
    }
    this.renderActivity(activity?.items || []);
  },

  renderActivity(items) {
    const feed = $("#activityFeed");
    const empty = $("#activityEmpty");
    if (!feed || !empty) return;
    feed.hidden = !items.length;
    empty.hidden = Boolean(items.length);
    feed.innerHTML = items
      .map((item) => `<li>
        <button type="button" class="activity-item" ${item.lead_id ? `data-activity-lead="${escapeHtml(item.lead_id)}"` : "disabled"}>
          <svg viewBox="0 0 24 24" aria-hidden="true">${ACTIVITY_ICONS[item.type] || ACTIVITY_ICONS.pipeline}</svg>
          <span>${escapeHtml(item.text)}</span>
          <time datetime="${escapeHtml(item.at)}">${escapeHtml(Leads.timeAgo(item.at))}</time>
        </button></li>`)
      .join("");
    feed.querySelectorAll("[data-activity-lead]").forEach((button) => {
      button.addEventListener("click", () => {
        setSection("leads");
        Leads.openPanel({ id: button.dataset.activityLead });
      });
    });
  },
};

// ---------------------------------------------------------------- Analytics page (Feature 20)

const ANALYTICS_KPIS = [
  ["leads_added", "Leads added"],
  ["contacted", "Contacted"],
  ["emails_sent", "Emails sent"],
  ["replies", "Replies"],
  ["reply_rate", "Reply rate", true],
  ["meetings", "Meetings booked"],
  ["tracking_coverage", "Tracking coverage", true],
  ["delivery_rate", "Delivery rate", true],
  ["open_rate", "Open rate (rough signal)", true],
  ["pipeline_runs_completed", "Pipeline runs completed"],
  ["signals_approved", "Signals approved"],
];
const ANALYTICS_AGENT_NAMES = {
  signal_watcher: "Signal Watcher",
  lead_researcher: "Lead Researcher",
  contact_finder: "Contact Finder",
  persona_builder: "Persona Builder",
  message_writer: "Message Writer",
  followup_writer: "Follow-up Writer",
  outreach_executor: "Outreach Executor",
  followup_scheduler: "Follow-up Scheduler",
  crm_logger: "CRM Logger",
  lost_deal_analyzer: "Lost Deal Analyzer",
};
const ANALYTICS_ENDPOINTS = {
  overview: ["overview", "campaigns"],
  messages: ["messages"],
  scoring: ["scoring"],
  agents: ["agents"],
  signals: ["signals"],
};

function aPct(rate, digits = 1) {
  if (rate == null) return "n/a";
  const value = rate * 100;
  return `${value.toFixed(value === 0 || value === 100 ? 0 : digits)}%`;
}

function aNum(value) {
  return value == null ? "n/a" : Number(value).toLocaleString("en-US");
}

function aMs(ms) {
  if (ms == null) return "n/a";
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

function aLowSample(block) {
  return block?.low_sample ? '<span class="memory-chip warn" title="Too few to rely on">low sample</span>' : "";
}

// A rate with its count, interval and sample size. "n/a" when nothing to divide by.
function aRate(block, { compact = false } = {}) {
  if (!block) return '<span class="analytics-na">n/a</span>';
  if (block.rate == null) return `<span class="analytics-na" title="No data to divide by">n/a</span> <small class="analytics-sub">n=0</small>`;
  const interval = `95% CI ${aPct(block.ci_low, 0)} to ${aPct(block.ci_high, 0)}`;
  return `<b>${aPct(block.rate)}</b> <small class="analytics-sub" title="${interval}">${block.numerator}/${block.denominator}${compact ? "" : ` &middot; ${interval}`}</small> ${aLowSample(block)}`;
}

function aTag(label, source) {
  const cls = label === "exact" ? "good" : label === "estimated" ? "warn" : "";
  return `<span class="memory-chip ${cls} analytics-tag" title="${escapeHtml(source || "")}">${escapeHtml(label)}</span>`;
}

function aWords(value) {
  return capitalize(String(value ?? "").replace(/_/g, " "));
}

const Analytics = {
  tab: "overview",
  days: 30,
  campaignId: "",
  mode: "auto",
  includeDemo: false,
  campaigns: [],
  devMode: false,
  data: {},
  loading: false,
  error: "",
  seq: 0,
  hidden: new Set(),
  showTable: false,
  wired: false,
  updatedTimer: null,

  get visible() {
    return $("#section-analytics")?.classList.contains("is-active");
  },

  async load() {
    this.wire();
    const [campaigns, config] = await Promise.all([
      apiFetch("/campaigns", { method: "GET" }).catch(() => []),
      SequenceConfig.get(),
    ]);
    this.campaigns = Array.isArray(campaigns) ? campaigns : campaigns?.items || [];
    this.devMode = Boolean(config.dev_mode);
    await this.fetch();
  },

  wire() {
    if (this.wired) return;
    this.wired = true;
    $$("[data-analytics-tab]").forEach((button) =>
      button.addEventListener("click", () => {
        this.tab = button.dataset.analyticsTab;
        $$("[data-analytics-tab]").forEach((b) => b.classList.toggle("is-active", b === button));
        this.fetch();
      }),
    );
    $("#section-analytics")?.addEventListener("click", (event) => {
      const action = event.target.closest("[data-analytics-action]")?.dataset.analyticsAction;
      if (action === "refresh") this.fetch(true);
      if (action === "add-demo") this.demo("POST");
      if (action === "remove-demo") this.demo("DELETE");
      const series = event.target.closest("[data-series]")?.dataset.series;
      if (series) {
        if (this.hidden.has(series)) this.hidden.delete(series);
        else this.hidden.add(series);
        this.renderBody();
      }
      if (event.target.closest("[data-analytics-table]")) {
        this.showTable = !this.showTable;
        this.renderBody();
      }
    });
    $("#analyticsFilters")?.addEventListener("change", (event) => {
      const el = event.target;
      if (el.name === "days") this.days = Number(el.value);
      if (el.name === "campaign") this.campaignId = el.value;
      if (el.name === "mode") this.mode = el.value;
      if (el.name === "demo") this.includeDemo = el.checked;
      this.fetch();
    });
    this.updatedTimer = window.setInterval(() => this.renderUpdated(), 30000);
  },

  params(fresh) {
    const params = new URLSearchParams({ days: this.days, mode: this.mode });
    if (this.campaignId) params.set("campaign_id", this.campaignId);
    if (this.includeDemo) params.set("include_demo", "true");
    if (fresh) params.set("fresh", "true");
    return params;
  },

  async fetch(fresh = false) {
    const seq = ++this.seq;
    this.loading = true;
    this.error = "";
    this.renderBody();
    try {
      const names = ANALYTICS_ENDPOINTS[this.tab];
      const results = await Promise.all(
        names.map((name) => apiFetch(`/analytics/${name}?${this.params(fresh)}`, { method: "GET" })),
      );
      if (seq !== this.seq) return;
      this.data = Object.fromEntries(names.map((name, i) => [name, results[i]]));
    } catch (error) {
      if (seq !== this.seq) return;
      this.error = error.message;
      this.data = {};
    }
    this.loading = false;
    this.render();
  },

  get main() {
    return this.data[ANALYTICS_ENDPOINTS[this.tab][0]];
  },

  render() {
    this.renderFilters();
    this.renderBanner();
    this.renderUpdated();
    this.renderBody();
    const dev = $("#analyticsDev");
    if (dev) dev.hidden = !this.devMode;
  },

  renderUpdated() {
    const el = $("#analyticsUpdated");
    const at = this.main?.generated_at;
    if (el) el.textContent = at ? `Updated ${Leads.timeAgo(at)}${this.main.cached ? " (cached)" : ""}` : "";
  },

  renderFilters() {
    const el = $("#analyticsFilters");
    if (!el) return;
    const option = (value, label, current) =>
      `<option value="${escapeHtml(value)}" ${String(value) === String(current) ? "selected" : ""}>${escapeHtml(label)}</option>`;
    const hasDemo = this.main?.has_demo;
    el.innerHTML = `
      <label class="analytics-filter">Range <select name="days">${[7, 30, 90].map((d) => option(d, `Last ${d} days`, this.days)).join("")}</select></label>
      <label class="analytics-filter">Campaign <select name="campaign">${option("", "All campaigns", this.campaignId)}${this.campaigns
        .filter((c) => this.includeDemo || !String(c.name || "").startsWith("[DEMO]"))
        .map((c) => option(c.id, c.name, this.campaignId))
        .join("")}</select></label>
      <label class="analytics-filter">Mode <select name="mode">${[["auto", "Auto"], ["all", "All"], ["live", "Live"], ["test", "Test"]]
        .map(([v, l]) => option(v, l, this.mode))
        .join("")}</select></label>
      ${hasDemo || this.includeDemo ? `<label class="analytics-switch"><input type="checkbox" name="demo" ${this.includeDemo ? "checked" : ""}/> Show demo data</label>` : ""}`;
  },

  renderBanner() {
    const el = $("#analyticsBanner");
    if (!el) return;
    const d = this.main;
    const show = d && d.mode_resolved === "all" && d.counts.test_sent > 0;
    el.hidden = !show;
    if (show) {
      el.textContent = `Includes ${plural(d.counts.test_sent, "test-mode email")} delivered to your own inbox. Real outreach metrics appear once you send in live mode.`;
    }
  },

  skeleton() {
    return `<div class="analytics-skeleton">${'<div class="skeleton analytics-skel-card"></div>'.repeat(4)}
      <div class="skeleton analytics-skel-wide"></div><div class="skeleton analytics-skel-wide"></div></div>`;
  },

  empty(title, text) {
    return `<div class="empty-state page-empty analytics-empty">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 19h16M5 15l4-5 4 3 6-8" /></svg>
      <strong>${escapeHtml(title)}</strong><span>${escapeHtml(text)}</span></div>`;
  },

  // Live mode with nothing sent in live mode: an empty state, not a page of zeros.
  liveEmpty(d) {
    const live = d.counts.live_sent + (d.include_demo ? d.counts.demo_sent : 0);
    return d.mode_resolved === "live" && live === 0;
  },

  renderBody() {
    const body = $("#analyticsBody");
    if (!body) return;
    if (this.loading && !this.main) {
      body.innerHTML = this.skeleton();
      return;
    }
    body.classList.toggle("is-loading", this.loading);
    if (this.error) {
      body.innerHTML = `<p class="msg-error">Could not load analytics: ${escapeHtml(this.error)}</p>`;
      return;
    }
    const d = this.main;
    if (!d) return;
    if (this.liveEmpty(d) && this.tab !== "agents") {
      body.innerHTML = this.empty("No live emails in this range", "Real outreach metrics appear once you send in live mode. Switch Mode to All or Test to see test sends.");
      return;
    }
    const render = {
      overview: () => this.overviewHtml(d),
      messages: () => this.messagesHtml(d),
      scoring: () => this.scoringHtml(d),
      agents: () => this.agentsHtml(d),
      signals: () => this.signalsHtml(d),
    }[this.tab];
    body.innerHTML = render();
    if (this.tab === "overview" && !this.showTable) this.drawLine(d);
  },

  card(title, inner, extra = "") {
    return `<article class="dashboard-card analytics-card ${extra}"><h3>${title}</h3>${inner}</article>`;
  },

  table(head, rows, empty = "No data in this range.") {
    if (!rows.length) return `<p class="email-settings-muted">${escapeHtml(empty)}</p>`;
    return `<div class="campaign-table-wrap analytics-table-wrap"><table class="campaign-table analytics-table">
      <thead><tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr></thead>
      <tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  },

  // ---------------- overview

  changeHtml(kpi, isRate) {
    const c = kpi.change;
    if (!c || c.delta == null) return '<small class="analytics-change">no previous data</small>';
    if (c.delta === 0) return '<small class="analytics-change">same as previous period</small>';
    const up = c.delta > 0;
    const text = isRate
      ? `${up ? "+" : ""}${(c.delta * 100).toFixed(1)} pts`
      : `${up ? "+" : ""}${aNum(c.delta)}${c.pct != null ? ` (${up ? "+" : ""}${Math.round(c.pct * 100)}%)` : ""}`;
    return `<small class="analytics-change ${up ? "is-up" : "is-down"}">${up ? "&#9650;" : "&#9660;"} ${text} vs previous ${this.days} days</small>`;
  },

  kpiHtml(d) {
    const coverage = d.kpis.tracking_coverage.value;
    return `<div class="analytics-kpis">${ANALYTICS_KPIS.map(([key, label, isRate]) => {
      const kpi = d.kpis[key];
      if ((key === "delivery_rate" || key === "open_rate") && kpi.value == null) {
        return `<article class="analytics-kpi is-muted"><span>${escapeHtml(label)}</span><strong>Not tracked</strong>
          <small class="analytics-sub">No delivery webhook events for these emails (coverage ${aPct(coverage?.rate)}).</small></article>`;
      }
      const value = isRate
        ? `<strong>${aPct(kpi.value?.rate)}</strong><small class="analytics-sub">${kpi.value?.denominator ? `${kpi.value.numerator}/${kpi.value.denominator} &middot; 95% CI ${aPct(kpi.value.ci_low, 0)} to ${aPct(kpi.value.ci_high, 0)}` : "nothing to measure yet"}</small> ${kpi.value?.denominator ? aLowSample(kpi.value) : ""}`
        : `<strong>${aNum(kpi.value)}</strong>`;
      const covNote = (key === "delivery_rate" || key === "open_rate") ? `<small class="analytics-sub">coverage ${aPct(coverage?.rate)}</small>` : "";
      return `<article class="analytics-kpi"><span>${escapeHtml(label)}</span>${value}${covNote}${this.changeHtml(kpi, isRate)}</article>`;
    }).join("")}</div>`;
  },

  funnelHtml(d) {
    const stages = d.funnel.stages.map((s) => ({
      label: s.label,
      count: s.count,
      note: s.note,
      sub: s.count == null || !s.from_previous
        ? s.count == null ? "" : ""
        : `${aPct(s.from_previous.rate, 0)} of previous &middot; ${aPct(s.from_added?.rate, 0)} of added`,
    }));
    const note = d.funnel.has_tracking
      ? "Delivered and Opened count only contacted leads whose emails have delivery tracking. Opens are a rough signal, not reads."
      : "Delivered and Opened need delivery webhooks (Resend). None of these emails have tracking events, so those stages are not shown.";
    return this.card("Funnel <small>leads added in range</small>", `${Charts.funnel(stages)}<p class="analytics-note">${note}</p>`);
  },

  drawLine(d) {
    const el = $("#analyticsLine");
    if (!el) return;
    const series = d.daily.series
      .map((s, i) => ({ ...s, color: Charts.colorFor(i) }))
      .filter((s) => !this.hidden.has(s.key));
    Charts.line(el, { days: d.daily.days, series });
  },

  dailyHtml(d) {
    const legend = d.daily.series
      .map((s, i) => `<button type="button" class="chart-legend-item ${this.hidden.has(s.key) ? "is-off" : ""}" data-series="${s.key}" aria-pressed="${!this.hidden.has(s.key)}">
        <i style="background:${Charts.colorFor(i)}"></i>${escapeHtml(s.label)}</button>`)
      .join("");
    const table = this.showTable
      ? this.table(["Day", ...d.daily.series.map((s) => escapeHtml(s.label))],
        d.daily.days.map((day, i) => [escapeHtml(day), ...d.daily.series.map((s) => s.values[i])]).reverse())
      : '<div id="analyticsLine" class="analytics-line"></div>';
    return this.card(`Daily activity <small>${escapeHtml(d.range.tz)}</small>`, `
      <div class="chart-legend">${legend}<button type="button" class="link-button" data-analytics-table>${this.showTable ? "Show chart" : "Show as table"}</button></div>
      ${table}<p class="analytics-note">${escapeHtml(d.daily.note)}</p>`);
  },

  campaignsHtml() {
    const c = this.data.campaigns;
    if (!c) return "";
    const rows = c.campaigns.map((r) => [
      `<strong>${escapeHtml(r.name)}</strong>${r.demo ? ' <span class="memory-chip info">Demo</span>' : ""}`,
      aNum(r.leads), aNum(r.researched), aNum(r.contacted), aRate(r.replied, { compact: true }), aNum(r.meetings),
      aNum(r.lost), aNum(r.signals_approved), `${aNum(r.credits_used.value)} ${aTag("mixed", r.credits_used.source)}`,
    ]);
    return this.card("Campaigns", `${this.table(["Campaign", "Leads", "Researched", "Contacted", "Replied", "Meetings", "Lost", "Signals approved", "Credits"], rows, "No campaigns in this range.")}
      <p class="analytics-note">${escapeHtml(c.note)}</p>`);
  },

  overviewHtml(d) {
    if (!d.kpis.leads_added.value && !d.kpis.emails_sent.value && !d.dashboard.total_leads) {
      return this.empty("Nothing to measure yet", "Add leads and send emails to see your funnel, reply rates and trends here.");
    }
    return `${this.kpiHtml(d)}<div class="analytics-grid">${this.funnelHtml(d)}${this.dailyHtml(d)}</div>${this.campaignsHtml()}`;
  },

  // ---------------- messages

  messagesHtml(d) {
    if (!d.variants.some((v) => v.sent) && !d.by_step.length) {
      return this.empty("No sent emails in this range", "Variant, step and channel results appear after emails are sent.");
    }
    const tracked = d.variants.some((v) => v.tracked);
    const variantRows = d.variants.map((v) => [
      `<strong>${v.variant}</strong>${d.verdict.winner === v.variant ? ' <span class="memory-chip good">Winner</span>' : ""}`,
      v.approaches.map((a) => `${escapeHtml(aWords(a.name))} <small class="analytics-sub">(${a.count})</small>`).join("<br>") || "n/a",
      aNum(v.sent),
      tracked ? aRate(v.delivery_rate, { compact: true }) : "not tracked",
      tracked ? aRate(v.open_rate, { compact: true }) : "not tracked",
      aRate(v.reply_rate),
    ]);
    const verdict = d.verdict.winner
      ? `<span class="memory-chip good">Variant ${d.verdict.winner} is ahead</span>`
      : `<span class="memory-chip">${escapeHtml(d.verdict.text)}</span>`;
    const stepBars = Charts.bars(
      d.by_step.map((s) => ({
        label: `${s.label} (${s.sent} sent)`,
        value: s.reply_rate.rate ?? 0,
        muted: s.reply_rate.low_sample,
        display: aRate(s.reply_rate, { compact: true }),
        title: "Each reply is credited to the latest email sent before it.",
      })),
      { max: Math.max(0.05, ...d.by_step.map((s) => s.reply_rate.rate || 0)) },
    );
    const channelRows = d.by_channel.map((c) => [escapeHtml(aWords(c.channel)), aNum(c.sent), aRate(c.reply_rate)]);
    const t = d.time_to_reply;
    const ttr = t.n
      ? `<div class="analytics-stat-row"><div><span>Median</span><strong>${t.median_hours} h</strong></div><div><span>Mean</span><strong>${t.mean_hours} h</strong></div><div><span>Replies measured</span><strong>${t.n}</strong></div></div>`
      : '<p class="email-settings-muted">No replies to measure yet.</p>';
    const quality = Object.values(d.writer_quality).map((q) => [
      escapeHtml(q.label), aNum(q.drafts),
      q.passed ? aRate(q.passed) : `<span class="analytics-na">${escapeHtml(q.note)}</span>`,
      q.unverified_claims ? aRate(q.unverified_claims) : "n/a",
    ]);
    return `${this.card(`Initial email variants ${verdict}`, `${this.table(["Variant", "Approach", "Sent", "Delivered", "Opened", "Reply rate"], variantRows)}
        <p class="analytics-note">${escapeHtml(d.verdict.rule)} ${escapeHtml(d.note)}</p>`)}
      <div class="analytics-grid">
        ${this.card("Replies by step", stepBars)}
        ${this.card("Time to first reply", `${ttr}<p class="analytics-note">${escapeHtml(t.note)}</p>`)}
      </div>
      <div class="analytics-grid">
        ${this.card("By channel", this.table(["Channel", "Sent", "Reply rate"], channelRows))}
        ${this.card("Writer quality", `${this.table(["Drafts", "Written", "Passed quality check", "Unverified claims"], quality)}
          <p class="analytics-note">Share of drafts written in this range that passed the quality check, and the share flagged for a claim not found in the research.</p>`)}
      </div>`;
  },

  // ---------------- scoring

  scoringHtml(d) {
    if (!d.contacted) return this.empty("No contacted leads in this range", "Scoring comparisons appear once leads have been emailed.");
    const tables = d.tables.map((t) => this.card(escapeHtml(t.label), this.table(
      ["Group", "Contacted", "Reply rate"],
      t.rows.map((r) => [escapeHtml(aWords(r.group)), aNum(r.contacted), aRate(r.reply_rate)]),
    ))).join("");
    return `<p class="analytics-caveat">${escapeHtml(d.note)} Groups under 5 leads are marked low sample.</p><div class="analytics-grid">${tables}</div>`;
  },

  // ---------------- agents and credits

  agentsHtml(d) {
    const agentRows = d.agents.map((a) => [
      `<strong>${escapeHtml(ANALYTICS_AGENT_NAMES[a.agent] || aWords(a.agent))}</strong>`,
      aNum(a.runs), aRate(a.success_rate, { compact: true }), aMs(a.avg_ms), aMs(a.p95_ms),
      a.failures_7d ? `<span class="memory-chip bad">${a.failures_7d}</span>` : "0",
      a.last_run ? escapeHtml(Leads.timeAgo(a.last_run)) : "never",
      `${aNum(a.tokens.value)} ${aTag(a.tokens.label, a.tokens.source)}`,
      a.cache_hit_rate ? aRate(a.cache_hit_rate, { compact: true }) : '<span class="analytics-na">not recorded</span>',
    ]);
    const p = d.pipeline;
    const pipeline = p.runs
      ? `<div class="analytics-stat-row">
          <div><span>Completed</span><strong>${p.completed}</strong></div><div><span>Failed</span><strong>${p.failed}</strong></div>
          <div><span>Needs input</span><strong>${p.input_required}</strong></div><div><span>Canceled</span><strong>${p.canceled}</strong></div>
          <div><span>Avg duration</span><strong>${aMs(p.avg_ms)}</strong></div></div>
          <p class="analytics-note">Completion ${aRate(p.completion_rate)}${p.most_common_stop ? `. Runs most often stop at <b>${escapeHtml(p.most_common_stop.step)}</b> (${p.most_common_stop.runs}).` : "."}</p>`
      : '<p class="email-settings-muted">No pipeline runs in this range.</p>';
    const saved = d.cache.credits_saved;
    const cache = `<div class="analytics-stat-row"><div><span>Research cache hits</span><strong>${d.cache.research_hits}</strong></div>
      <div><span>Persona cache hits</span><strong>${d.cache.persona_hits}</strong></div>
      <div><span>Credits saved ${aTag(d.cache.label, d.cache.source)}</span><strong>${["apollo", "prospeo", "tavily"].map((k) => `${aNum(saved[k] || 0)} ${aWords(k)}`).join(" &middot; ")}</strong></div></div>`;
    const providers = d.credits.providers.map((c) => `<div class="analytics-credit">
        <div class="analytics-credit-head"><strong>${escapeHtml(aWords(c.provider))}</strong> ${aTag(c.label, c.source)}</div>
        <div class="analytics-credit-nums"><span>${aNum(c.used)} <small>in range</small></span><span>${aNum(c.month_to_date)} <small>this month</small></span></div>
        ${c.monthly_limit ? `${Charts.meter(c.month_to_date, c.monthly_limit)}<small class="analytics-sub">${aNum(c.remaining)} of ${aNum(c.monthly_limit)} left this month</small>`
          : `<small class="analytics-sub">Monthly limit unknown. Set ${escapeHtml(c.limit_env)} to show what is left.</small>`}
      </div>`).join("");
    const ai = d.credits.ai;
    const e = d.credits.efficiency;
    const efficiency = `<div class="analytics-stat-row">
      <div><span>Credits used</span><strong>${aNum(e.credits_used)}</strong></div>
      <div><span>Per contacted lead</span><strong>${e.per_contacted_lead ?? "n/a"}</strong></div>
      <div><span>Per reply</span><strong>${e.per_reply ?? "n/a"}</strong></div></div><p class="analytics-note">${escapeHtml(e.note)}</p>`;
    const aiHtml = `<div class="analytics-stat-row">
      <div><span>AI calls (${escapeHtml(ai.provider)}) ${aTag(ai.calls.label, ai.calls.source)}</span><strong>${aNum(ai.calls.value)}</strong><small class="analytics-sub">${aNum(ai.calls.month_to_date)} this month</small></div>
      <div><span>Tokens ${aTag(ai.tokens.label, ai.tokens.source)}</span><strong>${aNum(ai.tokens.value)}</strong><small class="analytics-sub">${aNum(ai.tokens.month_to_date)} this month</small></div>
      ${ai.cost ? `<div><span>Cost ${aTag(ai.cost.label, ai.cost.source)}</span><strong>${escapeHtml(ai.cost.text)}</strong></div>` : ""}</div>
      ${ai.cost ? "" : '<p class="analytics-note">Set LLM_COST_PER_1M_TOKENS_USD to show a rough cost.</p>'}`;
    return `${this.card("Agents", this.table(["Agent", "Runs", "Success", "Avg", "p95", "Failures (7d)", "Last run", "Tokens", "Cache hits"], agentRows, "No agent runs in this range."))}
      <div class="analytics-grid">${this.card("Pipeline runs", pipeline)}${this.card("Cache", cache)}</div>
      ${this.card("Credits by provider", `<div class="analytics-credits">${providers}</div>
        <p class="analytics-note">Signal scans: ${d.credits.signal_scans.runs} runs, ${d.credits.signal_scans.credits} Tavily credits (included above). Hover a tag to see where a number comes from.</p>`)}
      <div class="analytics-grid">${this.card("Efficiency", efficiency)}${this.card("AI usage", aiHtml)}</div>`;
  },

  // ---------------- signals

  signalsHtml(d) {
    if (!d.found && !d.scans.runs) return this.empty("No signals in this range", "Run a signal scan from a campaign to see how many signals you find and approve.");
    const funnel = Charts.funnel(d.funnel.map((f) => ({ label: f.label, count: f.count })));
    const rows = (list) => list.map((r) => [
      escapeHtml(aWords(r.group)), aNum(r.found), aNum(r.approved), aRate(r.approval_rate, { compact: true }),
      aRate(r.contacted, { compact: true }), aRate(r.replied, { compact: true }),
    ]);
    const head = ["Group", "Found", "Approved", "Approval rate", "Approved and contacted", "Contacted and replied"];
    return `<div class="analytics-grid">
        ${this.card("Signal funnel", `${funnel}<p class="analytics-note">Approval rate ${aRate(d.approval_rate)}. ${d.pending} waiting for review.</p>`)}
        ${this.card("Scans", `<div class="analytics-stat-row"><div><span>Scans run</span><strong>${d.scans.runs}</strong></div><div><span>Failed</span><strong>${d.scans.failed}</strong></div><div><span>Tavily credits ${aTag(d.scans.label, d.scans.source)}</span><strong>${d.scans.credits}</strong></div></div>`)}
      </div>
      ${this.card("By type", this.table(head, rows(d.by_type)))}
      ${this.card("By strength", this.table(head, rows(d.by_strength)))}
      <p class="analytics-note">${escapeHtml(d.note)}</p>`;
  },

  // ---------------- dev demo data

  async demo(method) {
    try {
      const result = await apiFetch("/dev/analytics/demo", { method });
      const counts = result.added || result.removed || {};
      const total = Object.values(counts).reduce((a, b) => a + b, 0);
      this.includeDemo = method === "POST";
      if (method !== "POST") this.campaignId = "";
      this.campaigns = await apiFetch("/campaigns", { method: "GET" }).catch(() => this.campaigns);
      await this.fetch(true);
      Dashboard.load();
      if (method === "POST") showToast(`Added demo data: ${counts.leads || 0} leads, ${counts.messages || 0} messages`);
      else showToast(total ? `Removed ${plural(total, "demo row")}` : "No demo data to remove");
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
  },
};

function wireNavigation() {
  $$("[data-section]").forEach((link) => {
    link.addEventListener("click", (event) => {
      event.preventDefault();
      setSection(link.dataset.section);
    });
  });

  const saved = localStorage.getItem(SECTION_STORAGE_KEY) || "dashboard";
  setSection(saved);
}

function wireSettings() {
  $$(".settings-link").forEach((link) => {
    link.addEventListener("click", () => setSettingsPanel(link.dataset.settingsPanel));
  });
  setSettingsPanel("profile");
}

function bootConsole() {
  wireNavigation();
  wireSettings();
  updateChecklist();
  LeadMessages.init();
  FollowupReview.init();
  FollowupQueue.init();
  EmailState.load();
  SlackSettings.load();
  HubSpotSettings.load();
  NotionSettings.load();
  if (typeof WhatsAppSettings !== "undefined") WhatsAppSettings.load();
  Playbooks.load();
  OAuthConnect.load();
  OAuthConnect.handleReturn();
  Signals.loadBadge();
  checkApiHealth();
  window.setInterval(checkApiHealth, 30000);
}

document.addEventListener("DOMContentLoaded", bootConsole);
