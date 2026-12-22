// Conversation memory (Feature 18). Loaded after console.js and uses its helpers.

const MEMORY_KINDS = {
  email_sent: { label: "Sent", cls: "sent", icon: '<path d="M4 6h16v12H4zM4 7l8 6 8-6" />' },
  reply: { label: "Reply", cls: "reply", icon: '<path d="M10 8 5 12l5 4M5 12h9a5 5 0 0 1 5 5v1" />' },
  note: { label: "Note", cls: "note", icon: '<path d="M6 4h9l4 4v12H6zM9 11h7M9 15h5" />' },
  outcome: { label: "Outcome", cls: "outcome", icon: '<path d="M6 21V4M6 5h11l-2 4 2 4H6" />' },
  // Only WhatsApp sends use message_sent (Feature 22).
  message_sent: { label: "Sent (WhatsApp)", cls: "sent", icon: '<path d="M5 19l1-4a7 7 0 1 1 3 3zM9 10c1.2 2.4 2.6 3.8 5 5" />' },
};
const MEMORY_INTENTS = {
  interested: ["Interested", "good"],
  asks_for_info: ["Asks for info", "info"],
  objection: ["Objection", "warn"],
  not_now: ["Not now", "warn"],
  not_interested: ["Not interested", "bad"],
  out_of_office: ["Out of office", "quiet"],
  unsubscribe: ["Unsubscribe", "bad"],
  other: ["Other", "quiet"],
};
const MEMORY_SENTIMENTS = { positive: "good", neutral: "quiet", negative: "bad" };
const MEMORY_ACTIONS = {
  sequence_stopped: "Sequence stopped",
  marked_replied: "Lead marked Replied",
  suppressed: "Added to suppression",
  no_email_to_suppress: "No contact email on this lead, so nothing to suppress",
  stored_only: "Saved only; the sequence keeps running",
  kept_meeting_booked: "Lead stays Meeting booked",
};
const MEMORY_TEXT_PREVIEW = 260;

function memoryChip(label, cls) {
  return `<span class="memory-chip ${cls}">${escapeHtml(label)}</span>`;
}

function memoryIntentChip(intent) {
  if (!intent) return "";
  const [label, cls] = MEMORY_INTENTS[intent] || [intent.replace(/_/g, " "), "quiet"];
  return memoryChip(label, cls);
}

function memoryKindChip(kind) {
  const info = MEMORY_KINDS[kind] || { label: kind, cls: "" };
  return memoryChip(info.label, info.cls);
}

function memoryTime(value) {
  const exact = new Date(value).toLocaleString();
  return `<time title="${escapeHtml(exact)}">${escapeHtml(Leads.timeAgo(value))}</time>`;
}

// ---- used by the Messages tab and the Messages page in console.js

function historyUsedLine(message) {
  const count = Number(message.meta?.history_items || 0);
  if (!count) return "";
  return `<p class="msg-history-used">Used ${count} ${count === 1 ? "item" : "items"} of lead history</p>`;
}

function inboundReplyCard(message) {
  const analysis = message.meta?.reply_analysis || {};
  return `
    <article class="msg-card is-sent" data-message-id="${escapeHtml(message.id)}">
      <div class="msg-card-head"><span class="msg-variant">Their reply</span>${memoryIntentChip(analysis.intent)}</div>
      <p class="msg-body">${escapeHtml(message.body || "")}</p>
      <p class="msg-sent-line">Received ${memoryTime(message.meta?.occurred_at || message.created_at)}</p>
    </article>
  `;
}

function inboundReplyRow(message) {
  const analysis = message.meta?.reply_analysis || {};
  return `
    <tr>
      <td><b>${escapeHtml(message.company_name || "Lead")}</b><small>${escapeHtml(message.contact_name || message.contact_email || "")}</small></td>
      <td><span class="msg-step-label">Reply</span></td>
      <td>${escapeHtml(truncate(message.body || "", 70))}</td>
      <td>${memoryIntentChip(analysis.intent) || "Reply"}</td>
      <td>-</td>
      <td>${memoryTime(message.meta?.occurred_at || message.created_at)}</td>
      <td></td>
    </tr>
  `;
}

// ---------------------------------------------------------------- lead panel tab

const LeadMemory = {
  leadId: null,
  items: [],
  expanded: new Set(),
  loading: false,
  error: "",
  query: "",
  results: null,
  searching: false,
  refreshTimer: null,

  async open(lead) {
    this.close();
    this.leadId = lead?.id || null;
    if (!this.leadId) return;
    this.loading = true;
    this.render();
    await this.load();
  },

  close() {
    window.clearTimeout(this.refreshTimer);
    this.leadId = null;
    this.items = [];
    this.expanded = new Set();
    this.error = "";
    this.query = "";
    this.results = null;
  },

  async load() {
    const leadId = this.leadId;
    if (!leadId) return;
    try {
      const data = await apiFetch(`/leads/${leadId}/memory`, { method: "GET" });
      if (leadId !== this.leadId) return;
      this.items = data.items || [];
      this.error = "";
    } catch (error) {
      if (leadId !== this.leadId) return;
      this.error = error.message;
    }
    this.loading = false;
    this.render();
  },

  // Outcomes are stored, and items indexed, a few seconds after the response: refresh once more then.
  refreshSoon() {
    window.clearTimeout(this.refreshTimer);
    this.refreshTimer = window.setTimeout(() => this.load(), 6000);
  },

  render() {
    const panel = $("#leadTabMemory");
    if (!panel) return;
    if (!panel.querySelector("#leadMemoryList")) {
      panel.innerHTML = `
        <div class="msg-toolbar">
          <span>Memory</span>
          <div class="memory-buttons">
            <button class="btn-ghost" type="button" data-memory-action="add-note">Add note</button>
            <button class="btn-outline" type="button" data-memory-action="log-reply">Log reply</button>
          </div>
        </div>
        <form class="memory-search-row" id="leadMemorySearch">
          <input type="search" id="leadMemoryQuery" maxlength="500" placeholder="Search this lead's memory" aria-label="Search this lead's memory" />
          <button class="btn-ghost" type="submit">Search</button>
        </form>
        <div id="leadMemoryResults" aria-live="polite"></div>
        <div id="leadMemoryList"></div>
      `;
    }
    const input = $("#leadMemoryQuery");
    if (!this.query && document.activeElement !== input) input.value = "";
    this.renderResults();
    const list = $("#leadMemoryList");
    if (this.loading) {
      list.innerHTML = '<div class="panel-empty">Loading memory...</div>';
    } else if (this.error) {
      list.innerHTML = `<div class="panel-empty">Could not load memory: ${escapeHtml(this.error)}</div>`;
    } else if (!this.items.length) {
      list.innerHTML = '<div class="panel-empty">Nothing remembered yet. Sent emails, replies, notes and outcomes appear here.</div>';
    } else {
      list.innerHTML = `<ol class="memory-timeline">${this.items.map((item) => this.itemTemplate(item)).join("")}</ol>`;
    }
  },

  itemTemplate(item) {
    const info = MEMORY_KINDS[item.kind] || MEMORY_KINDS.note;
    const id = escapeHtml(item.id);
    const open = this.expanded.has(item.id);
    const long = item.text.length > MEMORY_TEXT_PREVIEW;
    const text = long && !open ? `${item.text.slice(0, MEMORY_TEXT_PREVIEW).trimEnd()}...` : item.text;
    const [dot, tip] = item.indexed
      ? ["ok", "Searchable by meaning"]
      : item.index_error
        ? ["failed", `Indexing failed: ${item.index_error}`]
        : ["pending", "Not indexed yet (keyword search still finds it)"];
    return `
      <li class="memory-item ${info.cls}">
        <span class="memory-icon" aria-hidden="true"><svg viewBox="0 0 24 24">${info.icon}</svg></span>
        <div class="memory-main">
          <div class="memory-head">
            ${memoryKindChip(item.kind)}
            ${memoryIntentChip(item.intent)}
            ${memoryTime(item.occurred_at)}
            <span class="memory-dot ${dot}" role="img" title="${escapeHtml(tip)}" aria-label="${escapeHtml(tip)}"></span>
            ${
              item.kind === "note"
                ? `<button class="icon-button delete" type="button" data-memory-action="delete" data-id="${id}" aria-label="Delete note">${iconSvg("delete")}</button>`
                : ""
            }
            ${
              item.kind === "reply"
                ? `<button class="memory-more memory-eval" type="button" data-memory-action="eval-case" data-id="${id}" data-intent="${escapeHtml(item.intent || "")}">Save as eval case</button>`
                : ""
            }
          </div>
          <p class="memory-text">${escapeHtml(text)}</p>
          ${long ? `<button class="memory-more" type="button" data-memory-action="toggle" data-id="${id}">${open ? "Show less" : "Show more"}</button>` : ""}
        </div>
      </li>
    `;
  },

  renderResults() {
    const box = $("#leadMemoryResults");
    if (!box) return;
    if (this.searching) {
      box.innerHTML = '<p class="msg-hint">Searching...</p>';
    } else if (!this.results) {
      box.innerHTML = "";
    } else {
      box.innerHTML = `
        <div class="memory-results">
          <div class="memory-results-head">${memoryModePill(this.results)}<button class="memory-more" type="button" data-memory-action="clear-search">Clear</button></div>
          ${
            this.results.items.length
              ? this.results.items.map((item) => memoryResultTemplate(item, this.results.mode, false)).join("")
              : '<p class="msg-hint">No matches in this lead\'s memory.</p>'
          }
        </div>
      `;
    }
  },

  async search(query) {
    this.query = query.trim();
    if (!this.query) {
      this.results = null;
      this.renderResults();
      return;
    }
    const leadId = this.leadId;
    this.searching = true;
    this.renderResults();
    try {
      const params = new URLSearchParams({ q: this.query, lead_id: leadId, limit: "5" });
      const results = await apiFetch(`/memory/search?${params}`, { method: "GET" });
      if (leadId === this.leadId) this.results = results;
    } catch (error) {
      this.results = null;
      showToast(error.message, null, { error: true });
    }
    this.searching = false;
    this.renderResults();
  },

  async deleteNote(id) {
    if (!window.confirm("Delete this note?")) return;
    try {
      await apiFetch(`/memory/${id}`, { method: "DELETE" });
      this.items = this.items.filter((item) => item.id !== id);
      if (this.results) this.results.items = this.results.items.filter((item) => item.id !== id);
      this.render();
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
  },

  init() {
    const panel = $("#leadTabMemory");
    if (!panel) return;
    panel.addEventListener("click", (event) => {
      const button = event.target.closest("[data-memory-action]");
      if (!button) return;
      const { memoryAction: action, id } = button.dataset;
      if (action === "add-note") MemoryModal.openNote(this.leadId);
      if (action === "log-reply") MemoryModal.openReply(this.leadId);
      if (action === "delete") this.deleteNote(id);
      if (action === "eval-case") EvalUI.openReplyCase(id, button.dataset.intent);
      if (action === "clear-search") {
        this.query = "";
        this.results = null;
        this.render();
      }
      if (action === "toggle") {
        if (!this.expanded.delete(id)) this.expanded.add(id);
        this.render();
      }
    });
    panel.addEventListener("submit", (event) => {
      event.preventDefault();
      this.search($("#leadMemoryQuery").value);
    });
  },
};

// ------------------------------------------------------------- search result parts

const MEMORY_STORES = { pinecone: "Pinecone", qdrant: "Qdrant" };

function memoryModePill(results) {
  if (results.mode === "semantic") return '<span class="memory-mode semantic">Semantic search</span>';
  const reason = results.configured ? `${MEMORY_STORES[results.store]} not ready` : "no vector store configured";
  return `<span class="memory-mode">Keyword search (${reason})</span>`;
}

function memoryResultTemplate(item, mode, withLead) {
  const score =
    mode === "semantic" && typeof item.score === "number"
      ? `<span class="memory-score" title="Similarity score">${item.score.toFixed(2)}</span>`
      : "";
  const lead = withLead
    ? `<div class="memory-result-lead"><b>${escapeHtml(item.company_name)}</b><span>${escapeHtml(item.contact_name || "")}</span></div>`
    : "";
  return `
    <article class="memory-result">
      ${lead}
      <div class="memory-head">${memoryKindChip(item.kind)}${memoryIntentChip(item.intent)}${memoryTime(item.occurred_at)}${score}</div>
      <p class="memory-snippet">${escapeHtml(item.snippet)}</p>
      ${withLead ? `<button class="btn-ghost" type="button" data-memory-open="${escapeHtml(item.lead_id)}">Open lead</button>` : ""}
    </article>
  `;
}

// ------------------------------------------------------------ Messages page search

const MemorySearch = {
  init() {
    const box = $("#memorySearch");
    if (!box) return;
    box.innerHTML = `
      <form class="memory-search-row" id="memorySearchForm">
        <input type="search" id="memorySearchInput" maxlength="500" placeholder="Search memory (try 'budget concerns' or 'asked for pricing')" aria-label="Search memory" />
        <button class="btn-outline" type="submit">Search</button>
      </form>
      <p class="msg-hint">Just-added items can take a few seconds to become searchable.</p>
      <div id="memorySearchResults" aria-live="polite"></div>
    `;
    box.addEventListener("submit", (event) => {
      event.preventDefault();
      this.run($("#memorySearchInput").value.trim());
    });
    $("#memorySearchInput").addEventListener("input", (event) => {
      if (!event.target.value) $("#memorySearchResults").innerHTML = "";
    });
    box.addEventListener("click", (event) => {
      const button = event.target.closest("[data-memory-open]");
      if (button) this.openLead(button.dataset.memoryOpen);
    });
  },

  async run(query) {
    const box = $("#memorySearchResults");
    if (!query) {
      box.innerHTML = "";
      return;
    }
    box.innerHTML = '<p class="msg-hint">Searching...</p>';
    try {
      const results = await apiFetch(`/memory/search?${new URLSearchParams({ q: query })}`, { method: "GET" });
      if ($("#memorySearchInput").value.trim() !== query) return;
      box.innerHTML = `
        <div class="memory-results">
          <div class="memory-results-head">${memoryModePill(results)}</div>
          ${
            results.items.length
              ? results.items.map((item) => memoryResultTemplate(item, results.mode, true)).join("")
              : '<p class="msg-hint">No matches. Older emails need "Index existing messages" in Settings &gt; Integrations first.</p>'
          }
        </div>
      `;
    } catch (error) {
      box.innerHTML = `<p class="msg-error">Search failed: ${escapeHtml(error.message)}</p>`;
    }
  },

  async openLead(leadId) {
    try {
      const lead = await apiFetch(`/leads/${leadId}`, { method: "GET" });
      setSection("leads");
      await Leads.openPanel(lead);
      Leads.setPanelTab("memory");
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
  },
};

// ------------------------------------------------------ add note / log reply modal

const MemoryModal = {
  leadId: null,
  busy: false,

  show(title, body) {
    $("#memoryModalTitle").textContent = title;
    $("#memoryModalBody").innerHTML = body;
    $("#memoryModal").removeAttribute("hidden");
    $("#memoryModalBody textarea")?.focus();
  },

  close() {
    if (this.busy) return;
    $("#memoryModal")?.setAttribute("hidden", "");
  },

  openNote(leadId) {
    this.leadId = leadId;
    this.show(
      "Add note",
      `<form data-memory-form="note">
        <label for="memoryText">Note</label>
        <textarea id="memoryText" rows="5" maxlength="2000" required placeholder="Met at a SaaS meetup; asked to follow up after their Q3 budget cycle"></textarea>
        <p class="field-error" role="alert"></p>
        <div class="modal-footer">
          <button class="btn-ghost" type="button" data-memory-modal="close">Cancel</button>
          <button class="btn-filled" type="submit">Save</button>
        </div>
      </form>`,
    );
  },

  openReply(leadId) {
    this.leadId = leadId;
    const now = new Date();
    const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    this.show(
      "Log reply",
      `<form data-memory-form="reply">
        <label for="memoryText">Their reply</label>
        <textarea id="memoryText" rows="8" maxlength="5000" required placeholder="Paste their reply"></textarea>
        <label for="memoryWhen">When they replied</label>
        <input id="memoryWhen" type="datetime-local" value="${local}" max="${local}" required />
        <p class="field-error" role="alert"></p>
        <div class="modal-footer">
          <button class="btn-ghost" type="button" data-memory-modal="close">Cancel</button>
          <button class="btn-filled" type="submit">Analyze &amp; save</button>
        </div>
      </form>`,
    );
  },

  async submit(form) {
    if (this.busy) return;
    const kind = form.dataset.memoryForm;
    const text = form.querySelector("#memoryText").value.trim();
    const errorLine = form.querySelector(".field-error");
    if (!text) {
      errorLine.textContent = kind === "note" ? "Write a note first." : "Paste their reply first.";
      return;
    }
    const button = form.querySelector('[type="submit"]');
    const label = button.innerHTML;
    errorLine.textContent = "";
    this.busy = true;
    button.disabled = true;
    button.innerHTML = `<span class="btn-spinner"></span>${kind === "note" ? "Saving" : "Analyzing reply..."}`;
    const leadId = this.leadId;
    try {
      if (kind === "note") {
        await apiFetch(`/leads/${leadId}/memory/notes`, { method: "POST", body: JSON.stringify({ text }) });
        this.busy = false;
        this.close();
        showToast("Note saved");
      } else {
        const when = new Date(form.querySelector("#memoryWhen").value);
        const result = await apiFetch(`/leads/${leadId}/replies`, {
          method: "POST",
          body: JSON.stringify({ text, occurred_at: Number.isNaN(when.getTime()) ? null : when.toISOString() }),
        });
        this.busy = false;
        this.showResult(result);
        this.refreshLead(leadId);
        if (result.analysis.intent === "unsubscribe") LeadLoss.watch(leadId);
      }
      LeadMemory.load();
      LeadMemory.refreshSoon();
    } catch (error) {
      errorLine.textContent = error.message;
      button.disabled = false;
      button.innerHTML = label;
    } finally {
      this.busy = false;
    }
  },

  showResult({ analysis, actions }) {
    const suggested = analysis.suggested_outcome;
    const outcomeButton = (outcome, label) =>
      `<button class="${suggested === outcome ? "btn-filled" : "btn-outline"}" type="button" data-memory-modal="outcome" data-outcome="${outcome}">${label}</button>`;
    const row = (label, value) =>
      value ? `<div class="memory-result-row"><span>${label}</span><p>${escapeHtml(value)}</p></div>` : "";
    this.show(
      "Reply saved",
      `<div class="memory-result-card">
        <div class="memory-head">${memoryIntentChip(analysis.intent)}${memoryChip(capitalize(analysis.sentiment), MEMORY_SENTIMENTS[analysis.sentiment] || "quiet")}</div>
        ${row("Summary", analysis.summary)}
        ${row("Objection", analysis.objection_type ? capitalize(analysis.objection_type) : "")}
        ${row("Suggested next step", analysis.suggested_next_step)}
        <ul class="memory-actions">${actions.map((action) => `<li>${escapeHtml(MEMORY_ACTIONS[action] || action)}</li>`).join("")}</ul>
      </div>
      <p class="field-error" role="alert"></p>
      <div class="modal-footer memory-result-footer">
        ${outcomeButton("meeting_booked", "Mark meeting booked")}
        ${outcomeButton("lost", "Mark not interested")}
        <button class="btn-ghost" type="button" data-memory-modal="close">Done</button>
      </div>`,
    );
  },

  async markOutcome(button) {
    if (this.busy) return;
    const leadId = this.leadId;
    this.busy = true;
    $$("#memoryModalBody button").forEach((el) => (el.disabled = true));
    try {
      await apiFetch(`/leads/${leadId}/outcome`, {
        method: "POST",
        body: JSON.stringify({ outcome: button.dataset.outcome }),
      });
      this.busy = false;
      this.close();
      showToast(button.dataset.outcome === "lost" ? "Marked as Not interested" : "Marked as Meeting booked");
      this.refreshLead(leadId);
      LeadMemory.refreshSoon();
      if (button.dataset.outcome === "lost") LeadLoss.watch(leadId);
    } catch (error) {
      this.busy = false;
      $$("#memoryModalBody button").forEach((el) => (el.disabled = false));
      $("#memoryModalBody .field-error").textContent = error.message;
    }
  },

  // A reply can change the lead status, its messages and its sequence.
  async refreshLead(leadId) {
    Leads.load();
    if (Leads.selectedLead?.id !== leadId) return;
    try {
      const lead = await apiFetch(`/leads/${leadId}`, { method: "GET" });
      if (Leads.selectedLead?.id !== leadId) return;
      Leads.selectedLead = { ...Leads.selectedLead, ...lead };
      $("#leadPanelStatus").innerHTML = Leads.statusPill(lead.status);
    } catch {
      // The panel header refreshes on next open.
    }
    await LeadMessages.load();
    await FollowupQueue.afterAction();
    LeadMessages.render();
  },

  init() {
    const modal = $("#memoryModal");
    if (!modal) return;
    modal.addEventListener("submit", (event) => {
      event.preventDefault();
      this.submit(event.target);
    });
    modal.addEventListener("click", (event) => {
      const button = event.target.closest("[data-memory-modal]");
      if (button?.dataset.memoryModal === "close") this.close();
      if (button?.dataset.memoryModal === "outcome") this.markOutcome(button);
    });
    // Capture phase: Escape closes this dialog only, not the lead panel behind it.
    document.addEventListener(
      "keydown",
      (event) => {
        if (event.key !== "Escape" || modal.hidden) return;
        event.stopImmediatePropagation();
        this.close();
      },
      true,
    );
  },
};

// ------------------------------------------------------------------- settings card

const MemorySettings = {
  status: null,
  busy: "",
  result: "",

  async load() {
    try {
      this.status = await apiFetch("/memory/status", { method: "GET" });
    } catch {
      this.status = null;
    }
    this.render();
  },

  render() {
    const card = $("#memorySettingsCard");
    if (!card) return;
    const s = this.status;
    if (!s) {
      card.innerHTML = '<p class="email-settings-muted">Memory status unavailable. Is the API running?</p>';
      return;
    }
    const button = (action, label, busyLabel, cls) =>
      `<button class="${cls}" type="button" data-memory-settings="${action}" ${this.busy ? "disabled" : ""}>${
        this.busy === action ? `<span class="btn-spinner"></span>${busyLabel}` : label
      }</button>`;
    card.innerHTML = `
      <div class="email-settings-head">
        <strong>${s.configured ? MEMORY_STORES[s.store] : "Memory search"}</strong>
        ${s.configured ? '<span class="email-mode-badge connected">Configured</span>' : "<small>Search memory by meaning</small>"}
      </div>
      ${
        s.configured
          ? `<div class="email-settings-row"><span>Running</span><strong>${{ cloud: "Cloud,", server: "Server,", embedded: "Embedded, folder" }[s.backend]} ${escapeHtml(s.location)}</strong></div>
             <div class="email-settings-row"><span>${s.store === "pinecone" ? "Index" : "Collection"}</span><strong>${escapeHtml(s.collection)}</strong></div>
             <div class="email-settings-row"><span>Model</span><strong>${escapeHtml(s.embed_model)}</strong></div>`
          : `<p class="email-settings-muted">Not configured: memory works, and search uses keywords. To search by meaning, add one of these to .env and restart:</p>
             <pre class="memory-env"># Cloud: Pinecone\nPINECONE_API_KEY=your key\n\n# Local: Qdrant, no account or Docker\nQDRANT_PATH=qdrant_data\n\n# Local: Qdrant in Docker (docker compose up -d qdrant)\nQDRANT_URL=http://localhost:6333</pre>`
      }
      <div class="email-settings-row"><span>Memory</span><strong>${s.items_indexed} of ${s.items_total} items indexed, ${s.items_failed} failed</strong></div>
      ${s.configured && s.last_error ? `<p class="email-track-error">Last error: ${escapeHtml(s.last_error)}</p>` : ""}
      <div class="slack-actions">
        ${button("backfill", "Index existing messages", "Indexing...", "btn-outline")}
        ${s.configured ? button("reindex", "Retry failed", "Retrying...", "btn-ghost") : ""}
      </div>
      ${this.result ? `<p class="email-settings-line" role="status">${escapeHtml(this.result)}</p>` : ""}
      <p class="email-settings-muted">${
        s.store === "pinecone"
          ? "Reply and note text is sent to Pinecone's hosted embedding model."
          : "With Qdrant, text is turned into vectors on the machine running Proscout and is never sent to Qdrant."
      } After switching stores or models, click Index existing messages.</p>
    `;
  },

  async run(action) {
    if (this.busy) return;
    this.busy = action;
    this.result = "";
    this.render();
    try {
      const r = await apiFetch(`/memory/${action}`, { method: "POST" });
      const added = action === "backfill" ? `${r.created} added, ` : "";
      this.result = this.status?.configured
        ? `Done: ${added}${r.indexed} indexed, ${r.failed} failed`
        : `Done: ${added}searchable by keyword`;
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
    this.busy = "";
    await this.load();
  },

  init() {
    $("#memorySettingsCard")?.addEventListener("click", (event) => {
      const action = event.target.closest("[data-memory-settings]")?.dataset.memorySettings;
      if (action) this.run(action);
    });
    $$('[data-section="settings"], [data-settings-panel="integrations"]').forEach((link) =>
      link.addEventListener("click", () => this.load()),
    );
    this.load();
  },
};

document.addEventListener("DOMContentLoaded", () => {
  LeadMemory.init();
  MemorySearch.init();
  MemoryModal.init();
  MemorySettings.init();
});
