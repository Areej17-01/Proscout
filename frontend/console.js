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
  if (sectionName === "agents") {
    AgentsDashboard.init();
  }
  if (sectionName === "messages") {
    MessagesPage.load();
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
    const response = await fetch("http://localhost:8001/health", {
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

const AgentsDashboard = {
  initialized: false,

  async init() {
    if (this.initialized) return;
    this.initialized = true;
    await this.refreshPersonaBuilder();
  },

  async refreshPersonaBuilder() {
    const card = document.querySelector('[data-agent-card="persona_builder"]');
    const lastRun = card?.querySelector("[data-agent-last-run]");
    if (!lastRun) return;

    try {
      const data = await apiFetch("/leads?limit=200&offset=0", { method: "GET" });
      const personaLeads = (data.items || []).filter((lead) => lead.has_persona);
      let latest = null;
      for (const lead of personaLeads) {
        const runs = await apiFetch(`/leads/${lead.id}/agent-runs`, { method: "GET" });
        const completed = (runs || [])
          .filter((run) => run.agent_name === "persona_builder" && run.status === "completed")
          .sort((a, b) => new Date(b.created_at) - new Date(a.created_at))[0];
        if (completed && (!latest || new Date(completed.created_at) > new Date(latest.created_at))) {
          latest = completed;
        }
      }
      lastRun.innerHTML = latest
        ? `<b>Last run:</b> ${escapeHtml(Leads.timeAgo(latest.created_at))}`
        : "<b>Last run:</b> Never";
    } catch {
      lastRun.innerHTML = "<b>Last run:</b> Never";
    }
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

    const activeCount = this.items.filter((campaign) => campaign.status === "active").length;
    const statCampaigns = $("#stat-campaigns");
    if (statCampaigns) statCampaigns.textContent = activeCount;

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
    const statLeads = $("#stat-leads");
    if (statLeads) statLeads.textContent = this.total;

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
      "agent-runs": "#leadTabAgentRuns",
    };
    Object.entries(panels).forEach(([key, selector]) => {
      $(selector)?.classList.toggle("is-active", key === name);
    });
  },

  closePanel() {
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

const SENT_MESSAGE_STATUSES = ["sent", "delivered", "opened", "clicked", "replied", "bounced"];

function isSentMessage(message) {
  return SENT_MESSAGE_STATUSES.includes(message?.status);
}

function messageStatusPill(message) {
  if (isSentMessage(message)) return '<span class="msg-status sent">Sent</span>';
  if (message?.status === "cancelled") return '<span class="msg-status cancelled">Cancelled</span>';
  if (message?.status === "approved") {
    return `<span class="msg-status approved">${Number(message.step || 0) >= 1 ? "Approved" : "Selected"}</span>`;
  }
  return '<span class="msg-status draft">Draft</span>';
}

function messageStepLabel(message) {
  const step = Number(message?.step || 0);
  return step >= 1 ? `Follow-up ${step}` : "Initial";
}

const EmailState = {
  status: null,

  async load() {
    try {
      this.status = await apiFetch("/email/status", { method: "GET" });
    } catch {
      this.status = null;
    }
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
    `;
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
      if (leadId === this.leadId) this.items = items || [];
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
    `;
    const list = initial.length
      ? `<div class="msg-list">${initial.map((m) => this.cardTemplate(m)).join("")}</div>`
      : '<div class="panel-empty">No messages yet</div>';
    panel.innerHTML = toolbar + list + '<div id="leadSequenceSection"></div>';
    LeadSequence.render();
  },

  cardTemplate(message) {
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
      actions = `<p class="msg-sent-line">Sent ${escapeHtml(Leads.timeAgo(message.sent_at))} to ${escapeHtml(message.sent_to || "")}</p>`;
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
        ${error}
        <div class="msg-actions">${actions}</div>
      </article>
    `;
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
            <tr><th>Lead</th><th>Step</th><th>Subject</th><th>Status</th><th>Date</th><th>Actions</th></tr>
          </thead>
          <tbody>
            ${this.items
              .map((m) => {
                const sent = isSentMessage(m);
                const when = sent ? m.sent_at : m.created_at;
                const detail = sent && m.sent_to ? `<small>to ${escapeHtml(m.sent_to)}</small>` : "";
                return `
                  <tr>
                    <td><b>${escapeHtml(m.company_name || "Lead")}</b><small>${escapeHtml(m.contact_name || m.contact_email || "")}</small></td>
                    <td><span class="msg-step-label">${escapeHtml(messageStepLabel(m))}</span></td>
                    <td>${escapeHtml(truncate(m.subject || "(no subject)", 70))}${m.variant && Number(m.step || 0) === 0 ? `<small>Variant ${escapeHtml(m.variant)}</small>` : ""}</td>
                    <td>${messageStatusPill(m)}${detail}</td>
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
  checkApiHealth();
  window.setInterval(checkApiHealth, 30000);
}

document.addEventListener("DOMContentLoaded", bootConsole);
