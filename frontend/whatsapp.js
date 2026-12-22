// WhatsApp (Feature 22): consent-based, user-triggered conversations via Twilio.
// Loaded after console.js and memory.js; uses their helpers (apiFetch, escapeHtml, showToast,
// trackingTime, Leads.timeAgo, memoryIntentChip, SequenceConfig).

const WA_TEXT_MAX = 1000;
const WA_POLL_MS = 8000;
const WA_MODES = {
  dry_run: { label: "DRY RUN", cls: "wa-dry", line: "Dry run: no Twilio calls are made" },
  sandbox: { label: "SANDBOX", cls: "test", line: "Sandbox: only numbers listed in WHATSAPP_TEST_NUMBERS" },
  live: { label: "LIVE", cls: "live", line: "Live: messages go to real WhatsApp contacts" },
};
const WA_CONSENT = {
  none: ["No consent", "wa-none"],
  opted_in: ["Opted in", "info"],
  opted_out: ["Opted out", "bad"],
};
const WA_SOURCES = {
  contact_asked: "They asked me to WhatsApp them",
  opt_in_form: "They opted in via a form",
  self_test: "My own number (test)",
  inbound_message: "They messaged you first",
};
const WA_FLAGS = {
  unverified_claim: ["Check the claims: a number is not in your playbook or lead data", "warn"],
  over_word_limit: ["Over 60 words", "warn"],
  no_reply_needed: ["No reply needed", "wa-none"],
};
const WA_OPT_IN_NOTE =
  "WhatsApp requires the contact's opt-in. Proscout only messages contacts who opted in or messaged you first.";

function waModeBadge(mode) {
  const info = WA_MODES[mode] || { label: String(mode || "?").toUpperCase(), cls: "test" };
  return `<span class="email-mode-badge ${info.cls}">${escapeHtml(info.label)}</span>`;
}

function waTicks(item) {
  if (item.status === "failed") return '<span class="wa-ticks failed" title="Failed">!</span>';
  if (item.status === "opened") return '<span class="wa-ticks read" title="Read">&#10003;&#10003;</span>';
  if (item.status === "delivered") return '<span class="wa-ticks" title="Delivered">&#10003;&#10003;</span>';
  return '<span class="wa-ticks" title="Sent">&#10003;</span>';
}

// Row for the sidebar Messages page (called from MessagesPage.render).
function whatsappMessageRow(m) {
  const inbound = m.direction === "inbound";
  const intent = m.meta?.reply_analysis?.intent;
  const status = inbound
    ? m.meta?.opt_out
      ? memoryChip("Opted out", "bad")
      : memoryIntentChip(intent) || '<span class="msg-status sent">Reply</span>'
    : m.status === "failed"
      ? '<span class="msg-status wa-failed">Failed</span>'
      : `<span class="msg-status sent">${{ opened: "Read", delivered: "Delivered" }[m.status] || "Sent"}</span>`;
  const when = inbound ? m.replied_at || m.created_at : m.sent_at || m.created_at;
  return `
    <tr>
      <td><b>${escapeHtml(m.company_name || "Lead")}</b><small>${escapeHtml(m.contact_name || "")}</small></td>
      <td><span class="wa-pill">WhatsApp</span><small>${inbound ? "Received" : m.send_mode === "test" ? "Sent (test)" : "Sent"}</small></td>
      <td>${escapeHtml(truncate(m.body || "", 70))}</td>
      <td>${status}${m.send_error ? `<small class="wa-error-text">${escapeHtml(m.send_error)}</small>` : ""}</td>
      <td>-</td>
      <td>${escapeHtml(Leads.timeAgo(when))}</td>
      <td></td>
    </tr>
  `;
}

// ---------------------------------------------------------------- Settings card

const WhatsAppSettings = {
  status: null,
  loadFailed: false,
  draft: { account_sid: "", auth_token: "", from_number: "whatsapp:+14155238886" },
  connectError: "",
  connecting: false,
  testing: false,
  confirmingDisconnect: false,
  initialized: false,

  async load() {
    this.init();
    try {
      this.status = await apiFetch("/integrations/whatsapp", { method: "GET" });
      this.loadFailed = false;
      window.setIntegrationConnected("whatsapp", this.status.connected);
    } catch {
      this.status = null;
      this.loadFailed = true;
    }
    this.render();
  },

  init() {
    if (this.initialized) return;
    const card = $("#whatsappSettingsCard");
    if (!card) return;
    this.initialized = true;
    card.addEventListener("input", (event) => {
      const field = event.target.dataset.waField;
      if (field) this.draft[field] = event.target.value;
    });
    card.addEventListener("keydown", (event) => {
      if (event.target.dataset.waField && event.key === "Enter") {
        event.preventDefault();
        this.connect();
      }
    });
    card.addEventListener("click", (event) => {
      const action = event.target.closest("[data-wa-action]")?.dataset.waAction;
      if (action === "connect") this.connect();
      if (action === "test") this.test();
      if (action === "ask-disconnect") { this.confirmingDisconnect = true; this.render(); }
      if (action === "cancel-disconnect") { this.confirmingDisconnect = false; this.render(); }
      if (action === "disconnect") this.disconnect();
    });
  },

  async connect() {
    const d = this.draft;
    if (!d.account_sid.trim() || !d.auth_token.trim()) {
      this.connectError = "Paste your Account SID and Auth Token first.";
      this.render();
      return;
    }
    this.connecting = true;
    this.connectError = "";
    this.render();
    try {
      this.status = await apiFetch("/integrations/whatsapp", {
        method: "PUT",
        body: JSON.stringify({ account_sid: d.account_sid.trim(), auth_token: d.auth_token.trim(), from_number: d.from_number.trim() }),
      });
      this.draft = { account_sid: "", auth_token: "", from_number: "whatsapp:+14155238886" };
      window.setIntegrationConnected("whatsapp", this.status.connected);
      showToast("Twilio connected");
      LeadWhatsAppTab.refresh();
    } catch (error) {
      this.connectError = error.message;
    } finally {
      this.connecting = false;
      this.render();
    }
  },

  async test() {
    this.testing = true;
    this.render();
    try {
      const result = await apiFetch("/integrations/whatsapp/test", { method: "POST" });
      showToast(result.dry_run ? "Dry run: nothing was sent" : "Test message sent. Check your phone");
    } catch (error) {
      showToast(error.message, null, { error: true });
    } finally {
      this.testing = false;
      this.render();
    }
  },

  async disconnect() {
    try {
      await apiFetch("/integrations/whatsapp", { method: "DELETE" });
      showToast("Twilio disconnected");
      await this.load();
      LeadWhatsAppTab.refresh();
    } catch (error) {
      showToast(error.message, null, { error: true });
    } finally {
      this.confirmingDisconnect = false;
      this.render();
    }
  },

  webhookLine(webhook) {
    if (webhook?.last_event_at) {
      return `<p class="wa-webhook ok">Receiving events, last ${escapeHtml(Leads.timeAgo(webhook.last_event_at))} (${Number(webhook.events_24h || 0)} in 24h)</p>`;
    }
    return '<p class="wa-webhook warn">No events yet</p>';
  },

  render() {
    const card = $("#whatsappSettingsCard");
    if (!card) return;
    if (this.loadFailed) {
      card.innerHTML = '<p class="email-settings-muted">WhatsApp status unavailable. Is the API running?</p>';
      return;
    }
    const s = this.status;
    if (!s) return;
    const mode = WA_MODES[s.mode] || { line: `Unknown WHATSAPP_MODE "${s.mode}": sending is blocked` };
    const head = `
      <div class="email-settings-head">
        <strong>WhatsApp</strong>
        ${waModeBadge(s.mode)}
        ${s.connected ? '<span class="email-mode-badge connected">Connected</span>' : ""}
      </div>
      <p class="wa-mode-line">${escapeHtml(mode.line)}</p>
      <p class="wa-optin-note">${escapeHtml(WA_OPT_IN_NOTE)}</p>
    `;
    const blockers = (s.live_blockers || []).length
      ? `<ul class="wa-live-blockers">${s.live_blockers.map((b) => `<li>${escapeHtml(b)}</li>`).join("")}</ul>`
      : "";
    const urls = `
      <div class="wa-urls">
        <div><span>Inbound URL</span><code>${escapeHtml(s.webhook.inbound_url)}</code></div>
        <div><span>Status callback</span><code>${escapeHtml(s.webhook.status_url)}</code></div>
      </div>
    `;

    if (!s.connected) {
      const d = this.draft;
      card.innerHTML = `
        ${head}
        <ol class="slack-steps">
          <li>In the Twilio console open <strong>Messaging &gt; Try it out &gt; Send a WhatsApp message</strong> and activate the sandbox.</li>
          <li>From your phone send <code>join &lt;your code&gt;</code> to the sandbox number (it expires after 3 days).</li>
          <li>Set the sandbox <strong>When a message comes in</strong> URL to <code>${escapeHtml(s.webhook.inbound_url)}</code> and the <strong>Status callback URL</strong> to <code>${escapeHtml(s.webhook.status_url)}</code> (needs a public URL such as an ngrok tunnel via APP_BASE_URL).</li>
          <li>Paste your Account SID, Auth Token and the sandbox sender below.</li>
        </ol>
        <div class="slack-connect wa-connect">
          <label for="waSid">Account SID</label>
          <input id="waSid" data-wa-field="account_sid" type="text" autocomplete="off" spellcheck="false" placeholder="AC..." value="${escapeHtml(d.account_sid)}" ${this.connecting ? "disabled" : ""} />
          <label for="waToken">Auth Token</label>
          <input id="waToken" data-wa-field="auth_token" type="password" autocomplete="off" spellcheck="false" value="${escapeHtml(d.auth_token)}" ${this.connecting ? "disabled" : ""} />
          <label for="waSender">Sender</label>
          <div class="slack-connect-row">
            <input id="waSender" data-wa-field="from_number" type="text" autocomplete="off" spellcheck="false" value="${escapeHtml(d.from_number)}" ${this.connecting ? "disabled" : ""} aria-describedby="waConnectError" />
            <button class="btn-filled" type="button" data-wa-action="connect" ${this.connecting ? "disabled" : ""}>
              ${this.connecting ? '<span class="btn-spinner"></span>Connecting' : "Connect"}
            </button>
          </div>
          <p class="field-error" id="waConnectError" role="alert">${escapeHtml(this.connectError)}</p>
        </div>
        <p class="email-settings-muted">Daily cap: ${Number(s.daily_cap)} messages. Sandbox and dry-run sends count as test in Analytics.</p>
        ${blockers ? `<p class="email-settings-muted">Live mode is blocked until:</p>${blockers}` : ""}
      `;
      return;
    }

    card.innerHTML = `
      ${head}
      <div class="email-settings-row"><span>Account</span><strong>${escapeHtml(s.account_name || "Twilio")} (${escapeHtml(s.account_sid_masked || "")})</strong></div>
      <div class="email-settings-row"><span>Sender</span><strong>${escapeHtml(s.from_number || "")}</strong></div>
      <div class="email-settings-row"><span>Daily cap</span><strong>${Number(s.daily_cap)} messages</strong></div>
      ${s.mode === "sandbox" ? `<div class="email-settings-row"><span>Test numbers</span><strong>${Number(s.test_numbers_count)}</strong></div>` : ""}
      ${this.webhookLine(s.webhook)}
      ${urls}
      ${blockers ? `<p class="email-settings-muted">Live mode is blocked until:</p>${blockers}` : ""}
      ${
        this.confirmingDisconnect
          ? `<div class="slack-confirm" role="group" aria-label="Confirm disconnect">
              <span>Disconnect Twilio? Sending and inbound matching will stop.</span>
              <button class="btn-danger" type="button" data-wa-action="disconnect">Disconnect</button>
              <button class="btn-ghost" type="button" data-wa-action="cancel-disconnect">Cancel</button>
            </div>`
          : `<div class="slack-actions">
              <button class="btn-outline" type="button" data-wa-action="test" ${this.testing ? "disabled" : ""}>
                ${this.testing ? '<span class="btn-spinner"></span>Sending' : "Send test message"}
              </button>
              <button class="btn-ghost" type="button" data-wa-action="ask-disconnect">Disconnect</button>
            </div>`
      }
    `;
  },
};

// ------------------------------------------------------------------ Lead panel tab

const LeadWhatsAppTab = {
  leadId: null,
  state: null,
  error: "",
  active: false,
  timer: null,
  draftText: "",
  fromAI: false,
  suggestion: null,
  suggesting: false,
  sending: false,
  devMode: false,
  initialized: false,

  async open(lead) {
    this.init();
    this.stop();
    this.leadId = lead?.id || null;
    this.state = null;
    this.error = "";
    this.draftText = "";
    this.fromAI = false;
    this.suggestion = null;
    this.renderShell();
    SequenceConfig.get().then((config) => {
      this.devMode = Boolean(config?.dev_mode);
      this.renderDynamic();
    });
    await this.refresh();
  },

  tabChanged(active) {
    this.active = active;
    if (active) {
      this.refresh();
      this.schedule();
    } else {
      window.clearTimeout(this.timer);
    }
  },

  stop() {
    this.active = false;
    window.clearTimeout(this.timer);
  },

  schedule() {
    window.clearTimeout(this.timer);
    if (!this.active || !this.leadId) return;
    this.timer = window.setTimeout(async () => {
      if (!document.hidden) await this.refresh();
      this.schedule();
    }, WA_POLL_MS);
  },

  async refresh() {
    const leadId = this.leadId;
    if (!leadId) return;
    try {
      const state = await apiFetch(`/leads/${leadId}/whatsapp`, { method: "GET" });
      if (leadId !== this.leadId) return;
      const firstLoad = !this.state;
      this.state = state;
      this.error = "";
      if (firstLoad) this.renderShell();
      else this.renderDynamic();
    } catch (error) {
      if (leadId !== this.leadId) return;
      this.error = error.message;
      this.renderShell();
    }
  },

  apply(state) {
    if (state) this.state = state;
    this.renderDynamic();
  },

  // Static parts (phone input, composer textarea) are only rebuilt here, so polling never
  // wipes what the user is typing.
  renderShell() {
    const panel = $("#leadTabWhatsApp");
    if (!panel) return;
    if (this.error && !this.state) {
      panel.innerHTML = `<div class="panel-empty">Could not load WhatsApp: ${escapeHtml(this.error)}</div>`;
      return;
    }
    if (!this.state) {
      panel.innerHTML = '<div class="panel-empty">Loading WhatsApp...</div>';
      return;
    }
    const s = this.state;
    panel.innerHTML = `
      <div class="wa-tab">
        <div class="wa-topline">${waModeBadge(s.mode)}<small>${escapeHtml((WA_MODES[s.mode] || {}).line || "")}</small></div>
        <section class="wa-section">
          <label class="wa-label" for="waPhone">WhatsApp number</label>
          <div class="wa-row">
            <input id="waPhone" type="tel" inputmode="tel" autocomplete="off" placeholder="+923001234567" value="${escapeHtml(s.phone || "")}" />
            <button class="btn-outline" type="button" data-wa-lead="save-phone">Save</button>
          </div>
          <small class="wa-hint">International format with + and country code, e.g. +923001234567. Only numbers you enter or that message you are used.</small>
        </section>
        <section class="wa-section" id="waConsentBox"></section>
        <div id="waWindowLine"></div>
        <section class="wa-thread" id="waThread" aria-live="polite"></section>
        <section class="wa-composer">
          <textarea id="waText" rows="3" maxlength="${WA_TEXT_MAX}" placeholder="Write a reply...">${escapeHtml(this.draftText)}</textarea>
          <div class="wa-composer-row">
            <small id="waCounter"></small>
            <div class="wa-composer-actions">
              <button class="btn-ghost" type="button" data-wa-lead="suggest" id="waSuggestBtn">Suggest reply</button>
              <button class="btn-filled" type="button" data-wa-lead="send" id="waSendBtn">Send</button>
            </div>
          </div>
          <div id="waSuggestion"></div>
          <div id="waComposeMeta"></div>
        </section>
        <div id="waDev"></div>
      </div>
    `;
    this.renderDynamic();
  },

  renderDynamic() {
    const s = this.state;
    if (!s || !$("#waConsentBox")) return;
    const [label, cls] = WA_CONSENT[s.consent_status] || WA_CONSENT.none;
    const since = s.consent_status === "opted_out" ? s.opted_out_at : s.consent_at;
    const source = s.consent_status === "opted_in" && s.consent_source ? WA_SOURCES[s.consent_source] || s.consent_source : "";
    $("#waConsentBox").innerHTML = `
      <div class="wa-consent">
        <span class="wa-label">Consent</span>
        ${memoryChip(label, cls)}
        ${source ? `<small>${escapeHtml(source)}</small>` : ""}
        ${since ? `<small>${escapeHtml(formatShortDate(since))}</small>` : ""}
        <span class="wa-consent-actions">
          ${s.phone && s.consent_status !== "opted_in" ? '<button class="btn-outline" type="button" data-wa-lead="consent">Record consent</button>' : ""}
          ${s.consent_status === "opted_in" ? '<button class="link-button" type="button" data-wa-lead="opt-out">Opt out</button>' : ""}
        </span>
      </div>
      ${s.consent_note ? `<p class="wa-consent-note">${escapeHtml(s.consent_note)}</p>` : ""}
    `;
    $("#waWindowLine").innerHTML = this.windowLine(s.window);
    this.renderThread();
    this.renderComposeMeta();
    this.renderDev();
  },

  windowLine(window_) {
    if (window_?.open && window_.expires_at) {
      const left = Math.max(0, new Date(window_.expires_at).getTime() - Date.now());
      const h = Math.floor(left / 3600000);
      const m = Math.floor((left % 3600000) / 60000);
      return `<p class="wa-window open">Window open, ${h}h ${m}m left</p>`;
    }
    return '<p class="wa-window closed">Window closed: wait for them to message you</p>';
  },

  renderThread() {
    const box = $("#waThread");
    if (!box) return;
    const thread = this.state.thread || [];
    if (!thread.length) {
      box.innerHTML = '<p class="wa-empty">No WhatsApp messages yet. The conversation starts when they message you.</p>';
      return;
    }
    const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
    box.innerHTML = thread
      .map((item) => {
        const inbound = item.direction === "inbound";
        const chips = inbound
          ? item.opt_out
            ? memoryChip("Opted out", "bad")
            : memoryIntentChip(item.intent)
          : item.suggested_from_ai
            ? '<span class="wa-ai-tag">AI draft</span>'
            : "";
        return `
          <div class="wa-bubble ${inbound ? "in" : "out"}${item.status === "failed" ? " failed" : ""}">
            <p>${escapeHtml(item.body)}</p>
            <div class="wa-bubble-meta">
              ${chips}
              <time title="${escapeHtml(new Date(item.sent_at).toLocaleString())}">${escapeHtml(trackingTime(item.sent_at))}</time>
              ${inbound ? "" : waTicks(item)}
            </div>
            ${item.status === "failed" && item.error ? `<p class="wa-bubble-error">${escapeHtml(item.error)}</p>` : ""}
          </div>
        `;
      })
      .join("");
    if (atBottom || !this.threadSeen) box.scrollTop = box.scrollHeight;
    this.threadSeen = true;
  },

  renderComposeMeta() {
    const s = this.state;
    const text = $("#waText")?.value || "";
    const counter = $("#waCounter");
    if (counter) {
      counter.textContent = `${text.length} / ${WA_TEXT_MAX}`;
      counter.classList.toggle("over", text.length > WA_TEXT_MAX);
    }
    const send = $("#waSendBtn");
    const blocker = (s.blockers || [])[0];
    if (send) {
      send.disabled = this.sending || !s.can_send || !text.trim();
      send.innerHTML = this.sending ? '<span class="btn-spinner"></span>Sending' : "Send";
      send.title = blocker || "";
    }
    const suggest = $("#waSuggestBtn");
    if (suggest) {
      suggest.disabled = this.suggesting || !s.phone;
      suggest.innerHTML = this.suggesting ? '<span class="btn-spinner"></span>Drafting...' : "Suggest reply";
    }
    const meta = $("#waComposeMeta");
    if (meta) {
      meta.innerHTML = `
        ${blocker ? `<p class="wa-blocker">${escapeHtml(blocker)}</p>` : ""}
        <small class="wa-daily">${Number(s.daily.used)} of ${Number(s.daily.cap)} sent today</small>
      `;
    }
    const box = $("#waSuggestion");
    if (box) {
      const sg = this.suggestion;
      box.innerHTML = sg
        ? `<div class="wa-suggestion${sg.text ? "" : " none"}">
            ${sg.rationale ? `<p>${escapeHtml(sg.rationale)}</p>` : ""}
            ${(sg.flags || []).map((f) => { const [l, c] = WA_FLAGS[f] || [f, "wa-none"]; return memoryChip(l, c); }).join(" ")}
            ${(sg.claim_issues || []).map((i) => `<small>${escapeHtml(i)}</small>`).join("")}
            ${sg.text ? "<small>Draft only: edit it, then click Send.</small>" : ""}
          </div>`
        : "";
    }
  },

  renderDev() {
    const box = $("#waDev");
    if (!box) return;
    if (!this.devMode) {
      box.innerHTML = "";
      return;
    }
    const lastOut = [...(this.state.thread || [])].reverse().find((m) => m.direction === "outbound");
    const open = box.querySelector("details")?.open ? "open" : "";
    box.innerHTML = `
      <details class="wa-dev" ${open}>
        <summary>Simulate (dev)</summary>
        <div class="wa-dev-actions">
          <button class="btn-ghost" type="button" data-wa-lead="sim-inbound" ${this.state.phone ? "" : "disabled"}>Inbound message</button>
          <button class="btn-ghost" type="button" data-wa-lead="sim-status" data-status="delivered" ${lastOut ? `data-id="${escapeHtml(lastOut.id)}"` : "disabled"}>Delivered</button>
          <button class="btn-ghost" type="button" data-wa-lead="sim-status" data-status="read" ${lastOut ? `data-id="${escapeHtml(lastOut.id)}"` : "disabled"}>Read</button>
          <button class="btn-ghost" type="button" data-wa-lead="sim-expire" ${this.state.phone ? "" : "disabled"}>Expire window</button>
        </div>
        <small>No Twilio calls. Delivered and Read apply to the latest sent message.</small>
      </details>
    `;
  },

  init() {
    if (this.initialized) return;
    const panel = $("#leadTabWhatsApp");
    if (!panel) return;
    this.initialized = true;
    panel.addEventListener("input", (event) => {
      if (event.target.id !== "waText") return;
      this.draftText = event.target.value;
      if (!this.draftText.trim()) this.fromAI = false;
      if (this.state) this.renderComposeMeta();
    });
    panel.addEventListener("keydown", (event) => {
      if (event.target.id === "waPhone" && event.key === "Enter") {
        event.preventDefault();
        this.savePhone();
      }
    });
    panel.addEventListener("click", (event) => {
      const button = event.target.closest("[data-wa-lead]");
      if (!button) return;
      const action = button.dataset.waLead;
      if (action === "save-phone") this.savePhone(button);
      if (action === "consent") this.openConsent();
      if (action === "opt-out") this.optOut();
      if (action === "suggest") this.suggest();
      if (action === "send") this.send();
      if (action === "sim-inbound") this.simInbound(button);
      if (action === "sim-status") this.simStatus(button);
      if (action === "sim-expire") this.simExpire(button);
    });

    const modal = $("#waConsentModal");
    modal?.addEventListener("click", (event) => {
      if (event.target === modal || event.target.closest("[data-wa-modal='close']")) this.closeConsent();
    });
    $("#waConsentSource")?.addEventListener("change", () => this.syncConsentForm());
    $("#waConsentForm")?.addEventListener("submit", (event) => {
      event.preventDefault();
      this.saveConsent();
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && modal && !modal.hidden) this.closeConsent();
    });
  },

  async call(path, options, button) {
    if (button) button.disabled = true;
    try {
      return await apiFetch(path, options);
    } catch (error) {
      showToast(error.message, null, { error: true });
      return null;
    } finally {
      if (button) button.disabled = false;
    }
  },

  async savePhone(button) {
    const phone = $("#waPhone")?.value.trim();
    if (!phone) {
      showToast("Enter a WhatsApp number first", null, { error: true });
      return;
    }
    const state = await this.call(`/leads/${this.leadId}/whatsapp/contact`, { method: "PUT", body: JSON.stringify({ phone }) }, button);
    if (state) {
      this.state = state;
      const input = $("#waPhone");
      if (input) input.value = state.phone || "";
      this.renderDynamic();
      showToast("WhatsApp number saved");
    }
  },

  syncConsentForm() {
    const source = $("#waConsentSource")?.value;
    const required = source === "contact_asked" || source === "opt_in_form";
    const hint = $("#waConsentNoteHint");
    if (hint) hint.textContent = required ? "(required: when and how they agreed)" : "(optional)";
  },

  openConsent() {
    $("#waConsentSource").value = "contact_asked";
    $("#waConsentNote").value = "";
    $("#waConsentAttest").checked = false;
    $("#waConsentError").textContent = "";
    this.syncConsentForm();
    $("#waConsentModal").removeAttribute("hidden");
    $("#waConsentSource").focus();
  },

  closeConsent() {
    $("#waConsentModal")?.setAttribute("hidden", "");
  },

  async saveConsent() {
    const source = $("#waConsentSource").value;
    const note = $("#waConsentNote").value.trim();
    const error = $("#waConsentError");
    if ((source === "contact_asked" || source === "opt_in_form") && note.length < 10) {
      error.textContent = "Add a note of at least 10 characters saying how they gave consent.";
      return;
    }
    if (!$("#waConsentAttest").checked) {
      error.textContent = "Tick the box to confirm you have their permission.";
      return;
    }
    const button = $("#waConsentSave");
    button.disabled = true;
    try {
      this.state = await apiFetch(`/leads/${this.leadId}/whatsapp/consent`, {
        method: "POST",
        body: JSON.stringify({ source, note: note || null }),
      });
      this.closeConsent();
      this.renderDynamic();
      showToast("Consent recorded");
    } catch (err) {
      error.textContent = err.message;
    } finally {
      button.disabled = false;
    }
  },

  async optOut() {
    if (!window.confirm("Mark this contact as opted out of WhatsApp? Proscout will stop messaging them.")) return;
    const state = await this.call(`/leads/${this.leadId}/whatsapp/consent`, { method: "DELETE" });
    if (state) {
      this.apply(state);
      showToast("Marked as opted out");
    }
  },

  async suggest() {
    this.suggesting = true;
    this.suggestion = null;
    this.renderComposeMeta();
    const leadId = this.leadId;
    const result = await this.call(`/leads/${leadId}/whatsapp/suggest`, { method: "POST" });
    this.suggesting = false;
    if (leadId !== this.leadId) return;
    if (result) {
      this.suggestion = result;
      if (result.text) {
        const box = $("#waText");
        if (box) box.value = result.text;
        this.draftText = result.text;
        this.fromAI = true;
      }
    }
    this.renderComposeMeta();
  },

  async send() {
    const text = ($("#waText")?.value || "").trim();
    if (!text || !this.state?.can_send) return;
    this.sending = true;
    this.renderComposeMeta();
    const result = await this.call(`/leads/${this.leadId}/whatsapp/send`, {
      method: "POST",
      body: JSON.stringify({ text, suggested_from_ai: this.fromAI }),
    });
    this.sending = false;
    if (result) {
      const box = $("#waText");
      if (box) box.value = "";
      this.draftText = "";
      this.fromAI = false;
      this.suggestion = null;
      this.threadSeen = false;
      this.apply(result.state);
      showToast(result.mode === "dry_run" ? "Recorded as sent (dry run, nothing left Proscout)" : "WhatsApp message sent");
    } else {
      await this.refresh();
    }
    this.renderComposeMeta();
  },

  async simInbound(button) {
    const text = window.prompt("Simulated inbound WhatsApp message:", "Hi, can you tell me more?");
    if (!text || !text.trim()) return;
    const result = await this.call("/dev/whatsapp/simulate-inbound", { method: "POST", body: JSON.stringify({ lead_id: this.leadId, text: text.trim() }) }, button);
    if (result) {
      this.threadSeen = false;
      this.apply(result.state);
      showToast(result.join ? "Join message: window opened, nothing logged" : result.opt_out ? "Contact opted out" : "Inbound message received");
      if (result.marked_replied && typeof Leads !== "undefined") {
        if (Leads.selectedLead?.id === this.leadId) {
          Leads.selectedLead.status = "replied";
          const pill = $("#leadPanelStatus");
          if (pill) pill.innerHTML = Leads.statusPill("replied");
        }
        Leads.load?.();
      }
      // The intent arrives a few seconds later (the LLM runs in the background).
      window.setTimeout(() => this.refresh(), 6000);
      if (typeof LeadMemory !== "undefined") window.setTimeout(() => LeadMemory.load(), 8000);
    }
  },

  async simStatus(button) {
    const result = await this.call("/dev/whatsapp/simulate-status", {
      method: "POST",
      body: JSON.stringify({ message_id: button.dataset.id, status: button.dataset.status }),
    }, button);
    if (result) this.apply(result.state);
  },

  async simExpire(button) {
    const result = await this.call("/dev/whatsapp/expire-window", { method: "POST", body: JSON.stringify({ lead_id: this.leadId }) }, button);
    if (result) {
      this.apply(result.state);
      showToast("Window expired (last inbound set to 25 hours ago)");
    }
  },
};
