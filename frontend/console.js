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

function showToast(message) {
  const toast = $("#toast");
  if (!toast) return;
  window.clearTimeout(toastTimer);
  toast.textContent = message;
  toast.classList.add("is-visible");
  toastTimer = window.setTimeout(() => toast.classList.remove("is-visible"), 2800);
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
    this.clearErrors();
    $("#campaignModalTitle").textContent = "New Campaign";
    $("#campaignName").value = "";
    $("#campaignDesc").value = "";
    $("#campaignIcp").value = "";
    $("#campaignStatus").value = "draft";
    $("#campaignStatusField").setAttribute("hidden", "");
    this.setSaveLoading(false);
    this.showModal("#campaignModal");
    $("#campaignName").focus();
  },

  openEditModal(campaign) {
    this.editing = campaign;
    this.clearErrors();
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

  showModal(selector) {
    $(selector)?.removeAttribute("hidden");
  },

  closeModal(selector) {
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
  ["company_name", "Company Name"],
  ["company_domain", "Company Domain"],
  ["company_size", "Company Size"],
  ["industry", "Industry"],
  ["country", "Country"],
  ["contact_name", "Contact Name"],
  ["contact_title", "Contact Title"],
  ["contact_email", "Contact Email"],
  ["contact_linkedin", "Contact LinkedIn"],
  ["notes", "Notes"],
  ["skip", "Skip this column"],
];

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
  editing: null,
  pendingDeleteId: null,
  initialized: false,
  loaded: false,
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
    this.populateCampaignSelect("#leadCampaignId", "Not assigned", $("#leadCampaignId")?.value || "");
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
        if (button.dataset.leadAction === "edit") this.openEditModal(lead);
        if (button.dataset.leadAction === "delete") this.deleteLead(lead.id);
      });
    });
  },

  rowTemplate(lead) {
    const profileDots = [
      lead.has_profile ? '<span class="lead-dot teal" title="Enriched"></span>' : "",
      lead.has_persona ? '<span class="lead-dot amber" title="Persona built"></span>' : "",
    ].join("");
    const contact = lead.contact_name
      ? `<strong>${escapeHtml(lead.contact_name)}</strong><small>${escapeHtml(lead.contact_title || "")}</small>`
      : '<em class="lead-muted-empty">No contact</em>';
    const campaign = lead.campaign_name
      ? `<span class="lead-campaign-name">${escapeHtml(lead.campaign_name)}</span>`
      : '<span class="lead-empty-dash">&mdash;</span>';

    return `
      <tr>
        <td>
          <div class="lead-company-cell">
            <div>
              <strong>${escapeHtml(lead.company_name)}</strong>
              <small>${escapeHtml(lead.company_domain || "No domain")}</small>
            </div>
            <span class="lead-dot-row">${profileDots}</span>
          </div>
        </td>
        <td>${contact}</td>
        <td>${campaign}</td>
        <td>${this.statusPill(lead.status)}</td>
        <td>${this.signalPill(lead)}</td>
        <td><time datetime="${escapeHtml(lead.created_at)}">${escapeHtml(this.timeAgo(lead.created_at))}</time></td>
        <td>
          <div class="campaign-actions lead-actions">
            <button class="icon-button" type="button" data-lead-action="view" data-id="${escapeHtml(lead.id)}" aria-label="View ${escapeHtml(lead.company_name)}">${iconSvg("eye")}</button>
            <button class="icon-button" type="button" data-lead-action="edit" data-id="${escapeHtml(lead.id)}" aria-label="Edit ${escapeHtml(lead.company_name)}">${iconSvg("edit")}</button>
            <button class="icon-button delete" type="button" data-lead-action="delete" data-id="${escapeHtml(lead.id)}" aria-label="Delete ${escapeHtml(lead.company_name)}">${iconSvg("delete")}</button>
          </div>
        </td>
      </tr>
    `;
  },

  statusLabel(status) {
    const labels = {
      new: "New",
      researching: "Researching",
      ready: "Ready",
      outreach_sent: "Outreach Sent",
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
    if ($("#leadSignalFilter")) $("#leadSignalFilter").value = "";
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
    $("#leadModalTitle").textContent = "Add Lead";
    this.setSaveLoading(false);
    this.showModal("#leadModal");
    $("#leadCompanyName")?.focus();
  },

  openEditModal(lead) {
    this.editing = lead;
    this.resetForm();
    this.populateCampaignSelects();
    $("#leadModalTitle").textContent = "Edit Lead";
    $("#leadCompanyName").value = lead.company_name || "";
    $("#leadCompanyDomain").value = lead.company_domain || "";
    $("#leadCompanySize").value = lead.company_size || "";
    $("#leadIndustry").value = lead.industry || "";
    $("#leadCountry").value = lead.country || "";
    $("#leadCampaignId").value = lead.campaign_id || "";
    $("#leadSignalType").value = lead.signal_type || "manual";
    $("#leadSignalStrength").value = lead.signal_strength || "";
    $("#leadContactName").value = lead.contact_name || "";
    $("#leadContactTitle").value = lead.contact_title || "";
    $("#leadContactEmail").value = lead.contact_email || "";
    $("#leadContactLinkedin").value = lead.contact_linkedin || "";
    $("#leadNotes").value = lead.notes || "";
    this.setSignalVisibility();
    this.setSaveLoading(false);
    this.showModal("#leadModal");
    $("#leadCompanyName")?.focus();
  },

  resetForm() {
    [
      "#leadCompanyName",
      "#leadCompanyDomain",
      "#leadCompanySize",
      "#leadIndustry",
      "#leadCountry",
      "#leadCampaignId",
      "#leadSignalStrength",
      "#leadContactName",
      "#leadContactTitle",
      "#leadContactEmail",
      "#leadContactLinkedin",
      "#leadNotes",
    ].forEach((selector) => {
      const field = $(selector);
      if (field) field.value = "";
    });
    if ($("#leadSignalType")) $("#leadSignalType").value = "manual";
    if ($("#leadCompanyError")) $("#leadCompanyError").textContent = "";
    if ($("#leadCompanyWarning")) $("#leadCompanyWarning").textContent = "";
    this.setSignalVisibility();
  },

  setSignalVisibility() {
    const isManual = ($("#leadSignalType")?.value || "manual") === "manual";
    const field = $("#leadSignalStrengthField");
    if (!field) return;
    if (isManual) {
      field.setAttribute("hidden", "");
      if ($("#leadSignalStrength")) $("#leadSignalStrength").value = "";
    } else {
      field.removeAttribute("hidden");
    }
  },

  payload() {
    const signalType = $("#leadSignalType")?.value || "manual";
    return {
      company_name: $("#leadCompanyName").value.trim(),
      company_domain: blankToNull($("#leadCompanyDomain").value),
      company_size: blankToNull($("#leadCompanySize").value),
      industry: blankToNull($("#leadIndustry").value),
      country: blankToNull($("#leadCountry").value),
      campaign_id: blankToNull($("#leadCampaignId").value),
      signal_type: signalType || null,
      signal_strength: signalType === "manual" ? null : blankToNull($("#leadSignalStrength").value),
      contact_name: blankToNull($("#leadContactName").value),
      contact_title: blankToNull($("#leadContactTitle").value),
      contact_email: blankToNull($("#leadContactEmail").value),
      contact_linkedin: blankToNull($("#leadContactLinkedin").value),
      notes: blankToNull($("#leadNotes").value),
    };
  },

  validate() {
    const error = $("#leadCompanyError");
    if (error) error.textContent = "";
    if (!$("#leadCompanyName").value.trim()) {
      if (error) error.textContent = "Company name is required.";
      return false;
    }
    return true;
  },

  async save() {
    if (!this.validate()) return;
    this.setSaveLoading(true);
    const isEdit = Boolean(this.editing);
    const path = isEdit ? `/leads/${this.editing.id}` : "/leads";
    const method = isEdit ? "PATCH" : "POST";

    try {
      const saved = await apiFetch(path, {
        method,
        body: JSON.stringify(this.payload()),
      });
      this.closeModal("#leadModal");
      await this.load();
      if (this.selectedLead?.id === saved.id) {
        this.selectedLead = saved;
        this.renderPanel();
      }
      showToast(isEdit ? "Lead updated" : "Lead created");
    } catch (error) {
      showToast(error.message);
    } finally {
      this.setSaveLoading(false);
    }
  },

  setSaveLoading(isLoading) {
    const button = $("#btnSaveLead");
    if (!button) return;
    button.disabled = isLoading;
    button.innerHTML = isLoading ? '<span class="btn-spinner"></span>Saving' : "Save Lead";
  },

  async checkCompanyExists() {
    const warning = $("#leadCompanyWarning");
    if (warning) warning.textContent = "";
    const query = $("#leadCompanyName")?.value.trim();
    if (!query) return;

    try {
      const data = await apiFetch("/leads/search-company", {
        method: "POST",
        body: JSON.stringify({ query }),
      });
      const existing = data.existing;
      if (!existing || existing.id === this.editing?.id) return;
      if (warning) {
        warning.textContent = `\u26A0 ${existing.company_name} is already in your pipeline (${this.statusLabel(existing.status)})`;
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
    try {
      this.selectedLead = await apiFetch(`/leads/${lead.id}`, { method: "GET" });
    } catch (error) {
      this.selectedLead = lead;
      showToast(error.message);
    }
    this.renderPanel();
    this.setPanelTab("overview");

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
    $("#leadPanelCompany").textContent = lead.company_name || "Lead";
    $("#leadPanelDomain").textContent = lead.company_domain || "No domain";
    $("#leadPanelStatus").innerHTML = this.statusPill(lead.status);
    $("#leadPanelSignal").innerHTML = this.signalPill(lead);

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
        ${this.panelField("Domain", lead.company_domain || "Not available")}
        ${this.panelField("Size", lead.company_size || "Not available")}
        ${this.panelField("Industry", lead.industry || "Not available")}
        ${this.panelField("Country", lead.country || "Not available")}
      </section>
      <section class="panel-section">
        <h3>Contact</h3>
        ${this.panelField("Name", lead.contact_name || "No contact")}
        ${this.panelField("Title", lead.contact_title || "No title")}
        ${this.panelField("Email", email, true)}
        ${this.panelField("LinkedIn", linkedin, true)}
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
          showToast("Lead Researcher coming in Feature 5");
        } else {
          showToast("Coming soon");
        }
      });
    });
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
    if (["company", "company name", "account", "account name", "name"].includes(value)) return "company_name";
    if (value.includes("domain") || value.includes("website") || value.includes("url")) return "company_domain";
    if (value.includes("size") || value.includes("employees")) return "company_size";
    if (value.includes("industry")) return "industry";
    if (value.includes("country") || value.includes("location")) return "country";
    if (value.includes("linkedin")) return "contact_linkedin";
    if (value.includes("email")) return "contact_email";
    if (value.includes("title") || value.includes("role")) return "contact_title";
    if (value.includes("contact") || value.includes("person")) return "contact_name";
    if (value.includes("note")) return "notes";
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
    button.textContent = `Import ${count} ${count === 1 ? "lead" : "leads"}`;
  },

  mappedCSVLeads() {
    const validSizes = new Set(["1-10", "11-50", "51-200", "201-500", "500+"]);
    return this.csv.rows
      .map((row) => {
        const lead = {};
        Object.entries(this.csv.mappings).forEach(([index, field]) => {
          if (!field || field === "skip") return;
          const value = blankToNull(row[Number(index)]);
          if (value) lead[field] = value;
        });
        if (lead.company_size && !validSizes.has(lead.company_size)) {
          lead.company_size = null;
        }
        return lead.company_name ? lead : null;
      })
      .filter(Boolean);
  },

  async importCSV() {
    const leads = this.mappedCSVLeads();
    if (!leads.length) {
      showToast("Map a Company Name column before importing");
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
      showToast("CSV import complete");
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
      $("#leadSignalFilter")?.addEventListener("change", (event) =>
        this.setFilter("signal_strength", event.target.value),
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
      $("#leadSignalType")?.addEventListener("change", () => this.setSignalVisibility());
      $("#leadCompanyName")?.addEventListener("blur", () => this.checkCompanyExists());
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
  checkApiHealth();
  window.setInterval(checkApiHealth, 30000);
}

document.addEventListener("DOMContentLoaded", bootConsole);
