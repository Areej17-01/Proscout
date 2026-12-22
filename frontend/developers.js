// Settings -> Developers (Feature 23): API keys, outbound webhooks and the A2A server.
// Loaded after console.js; uses its helpers (apiFetch, escapeHtml, showToast, Leads.timeAgo, $, $$).
// Keys and webhook secrets are shown once, right after they are created or rotated.

const DEV_EXPIRY = [
  ["", "Never"],
  ["7", "7 days"],
  ["30", "30 days"],
  ["90", "90 days"],
  ["365", "1 year"],
];
const DEV_HEALTH = {
  healthy: ["Healthy", "good"],
  failing: ["Failing", "warn"],
  disabled: ["Disabled", "bad"],
};
const DEV_DELIVERY = {
  success: ["Delivered", "good"],
  pending: ["Retrying", "warn"],
  failed: ["Failed", "bad"],
  abandoned: ["Gave up", "bad"],
};
const DEV_TASK_STATES = {
  TASK_STATE_SUBMITTED: ["Submitted", "warn"],
  TASK_STATE_WORKING: ["Working", "warn"],
  TASK_STATE_INPUT_REQUIRED: ["Input required", "outcome"],
  TASK_STATE_COMPLETED: ["Completed", "good"],
  TASK_STATE_FAILED: ["Failed", "bad"],
  TASK_STATE_CANCELED: ["Canceled", "wa-none"],
};
const DEV_VERIFY_SNIPPET = `import hashlib, hmac, time

def verify(secret: str, header: str, raw_body: bytes, tolerance=300) -> bool:
    """header = X-Proscout-Signature, e.g. "t=1735689600,v1=5f2b..." """
    parts = dict(item.split("=", 1) for item in header.split(","))
    t = int(parts["t"])
    if abs(time.time() - t) > tolerance:
        return False  # too old: possible replay
    expected = hmac.new(secret.encode(), f"{t}.".encode() + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, parts["v1"])`;

function devChip(label, cls) {
  return `<span class="memory-chip ${cls}">${escapeHtml(label)}</span>`;
}

function devAgo(value) {
  return value ? escapeHtml(Leads.timeAgo(value)) : '<span class="dev-faint">Never</span>';
}

function devCode(text, copyLabel = "Copy") {
  return `<div class="dev-code"><button class="dev-copy" type="button" data-dev-copy="${escapeHtml(text)}">${copyLabel}</button><pre><code>${escapeHtml(text)}</code></pre></div>`;
}

async function devCopy(text) {
  try {
    await navigator.clipboard.writeText(text);
    showToast("Copied");
  } catch {
    showToast("Copy failed: select the text and copy it manually", null, { error: true });
  }
}

const DevelopersPage = {
  initialized: false,
  loading: false,
  tab: "keys",
  overview: null,
  keys: [],
  campaigns: [],
  endpoints: [],
  catalog: [],
  a2a: null,
  selectedEndpoint: null,
  deliveries: [],
  confirming: null, // "revoke:<id>" | "delete:<id>" | "rotate:<id>"
  testResults: {},
  addingEndpoint: false,
  endpointError: "",

  init() {
    if (this.initialized) return;
    const panel = $("#settings-developers");
    if (!panel) return;
    this.initialized = true;
    panel.addEventListener("click", (event) => this.onClick(event));
    panel.addEventListener("submit", (event) => {
      if (event.target.id === "devEndpointForm") {
        event.preventDefault();
        this.createEndpoint(event.target);
      }
    });
    $("#devModal")?.addEventListener("click", (event) => {
      if (event.target.id === "devModal" || event.target.closest("[data-dev-modal='close']")) this.closeModal();
      const copy = event.target.closest("[data-dev-copy]");
      if (copy) devCopy(copy.dataset.devCopy);
      if (event.target.closest("[data-dev-action='saved-key']")) {
        this.closeModal();
        this.loadKeys();
      }
    });
    $("#devModal")?.addEventListener("submit", (event) => {
      if (event.target.id === "devKeyForm") {
        event.preventDefault();
        this.createKey(event.target);
      }
    });
  },

  async load() {
    this.init();
    if (this.loading) return;
    this.loading = true;
    try {
      const [overview, catalog, campaigns] = await Promise.all([
        apiFetch("/developer/overview", { method: "GET" }),
        apiFetch("/developer/webhook-events", { method: "GET" }),
        apiFetch("/campaigns", { method: "GET" }).catch(() => []),
      ]);
      this.overview = overview;
      this.catalog = catalog;
      this.campaigns = Array.isArray(campaigns) ? campaigns : campaigns.items || campaigns.data || [];
      $("#devLocalBanner")?.toggleAttribute("hidden", !overview.base_url_is_local);
      await Promise.all([this.loadKeys(), this.loadEndpoints(), this.loadA2a()]);
    } catch (error) {
      $("#devPaneKeys").innerHTML = `<p class="email-settings-muted">Developer settings unavailable: ${escapeHtml(error.message)}</p>`;
    } finally {
      this.loading = false;
    }
  },

  setTab(tab) {
    this.tab = tab;
    $$("#settings-developers .dev-tab").forEach((b) => b.classList.toggle("is-active", b.dataset.devTab === tab));
    const ids = { keys: "devPaneKeys", webhooks: "devPaneWebhooks", a2a: "devPaneA2a" };
    Object.entries(ids).forEach(([key, id]) => $(`#${id}`)?.classList.toggle("is-active", key === tab));
    if (tab === "a2a") this.loadA2a();
    if (tab === "webhooks" && this.selectedEndpoint) this.loadDeliveries(this.selectedEndpoint);
  },

  onClick(event) {
    const tab = event.target.closest("[data-dev-tab]");
    if (tab) return this.setTab(tab.dataset.devTab);
    const copy = event.target.closest("[data-dev-copy]");
    if (copy) return devCopy(copy.dataset.devCopy);
    const el = event.target.closest("[data-dev-action]");
    if (!el) return;
    const { devAction: action, id } = el.dataset;
    const handlers = {
      "new-key": () => this.openKeyModal(),
      "ask-revoke": () => this.confirm(`revoke:${id}`),
      "cancel-confirm": () => this.confirm(null),
      revoke: () => this.revokeKey(id),
      "add-endpoint": () => { this.addingEndpoint = true; this.endpointError = ""; this.renderWebhooks(); },
      "cancel-endpoint": () => { this.addingEndpoint = false; this.renderWebhooks(); },
      "test-endpoint": () => this.testEndpoint(id),
      "toggle-endpoint": () => this.toggleEndpoint(id),
      "ask-rotate": () => this.confirm(`rotate:${id}`),
      rotate: () => this.rotateSecret(id),
      "ask-delete": () => this.confirm(`delete:${id}`),
      "delete-endpoint": () => this.deleteEndpoint(id),
      "select-endpoint": () => this.loadDeliveries(id),
      "view-payload": () => this.viewPayload(id),
      "retry-delivery": () => this.retryDelivery(id),
      "refresh-deliveries": () => this.loadDeliveries(this.selectedEndpoint),
      "view-card": () => this.openModal("Agent card", devCode(JSON.stringify(this.a2a?.card || {}, null, 2), "Copy JSON")),
      "refresh-a2a": () => this.loadA2a(),
    };
    handlers[action]?.();
  },

  confirm(value) {
    this.confirming = value;
    this.renderKeys();
    this.renderWebhooks();
  },

  // ------------------------------------------------------------ modal

  openModal(title, html) {
    $("#devModalTitle").textContent = title;
    $("#devModalBody").innerHTML = html;
    $("#devModal").removeAttribute("hidden");
  },

  closeModal() {
    $("#devModal")?.setAttribute("hidden", "");
    $("#devModalBody").innerHTML = "";
  },

  // ------------------------------------------------------------ API keys

  async loadKeys() {
    try {
      this.keys = await apiFetch("/developer/keys", { method: "GET" });
    } catch (error) {
      this.keys = [];
      showToast(error.message, null, { error: true });
    }
    this.renderKeys();
  },

  base() {
    return this.overview?.base_url || window.location.origin;
  },

  keySnippets() {
    const b = `${this.base()}/api/public/v1`;
    const auth = '-H "Authorization: Bearer psk_YOUR_KEY"';
    return [
      ["Check your key", `curl ${b}/me ${auth}`],
      ["Create a lead", `curl -X POST ${b}/leads ${auth} -H "Content-Type: application/json" -d '{"company_domain": "stripe.com"}'`],
      ["Start the pipeline", `curl -X POST ${b}/leads/LEAD_ID/pipeline ${auth}`],
      ["Read the drafts", `curl ${b}/leads/LEAD_ID/drafts ${auth}`],
    ];
  },

  renderKeys() {
    const pane = $("#devPaneKeys");
    if (!pane || !this.overview) return;
    const active = this.keys.filter((k) => k.status === "active").length;
    const rows = this.keys
      .map((k) => {
        const status = { active: ["Active", "good"], revoked: ["Revoked", "bad"], expired: ["Expired", "warn"] }[k.status] || [k.status, "wa-none"];
        const confirming = this.confirming === `revoke:${k.id}`;
        const action =
          k.status !== "active"
            ? ""
            : confirming
              ? `<span class="dev-confirm">Revoke? Apps using it stop at once.
                   <button class="link-button danger" type="button" data-dev-action="revoke" data-id="${escapeHtml(k.id)}">Revoke</button>
                   <button class="link-button" type="button" data-dev-action="cancel-confirm">Keep</button></span>`
              : `<button class="link-button" type="button" data-dev-action="ask-revoke" data-id="${escapeHtml(k.id)}">Revoke</button>`;
        return `<tr class="${k.status !== "active" ? "is-dim" : ""}">
          <td><strong>${escapeHtml(k.name)}</strong></td>
          <td><code>${escapeHtml(k.prefix)}...</code></td>
          <td><div class="dev-chips">${k.scopes.map((s) => devChip(s, "info")).join("")}</div></td>
          <td>${k.default_campaign_name ? escapeHtml(k.default_campaign_name) : '<span class="dev-faint">None</span>'}</td>
          <td>${devAgo(k.created_at)}${k.expires_at ? `<small>Expires ${escapeHtml(new Date(k.expires_at).toLocaleDateString())}</small>` : ""}</td>
          <td>${devAgo(k.last_used_at)}</td>
          <td>${Number(k.request_count || 0)}</td>
          <td>${devChip(status[0], status[1])}</td>
          <td>${action}</td>
        </tr>`;
      })
      .join("");
    pane.innerHTML = `
      <div class="dev-section-head">
        <div><h3>API keys</h3><p class="dev-muted">${active} of 10 active. Keys can create leads, start the pipeline and read drafts. <strong>These keys cannot send email or messages.</strong></p></div>
        <button class="btn-filled" type="button" data-dev-action="new-key">Create key</button>
      </div>
      ${
        this.keys.length
          ? `<div class="dev-table-wrap"><table class="dev-table">
              <thead><tr><th>Name</th><th>Key</th><th>Scopes</th><th>Default campaign</th><th>Created</th><th>Last used</th><th>Requests</th><th>Status</th><th></th></tr></thead>
              <tbody>${rows}</tbody></table></div>`
          : '<div class="panel-empty">No keys yet. Create one to use the Public API or A2A.</div>'
      }
      <h3 class="dev-subhead">Try it</h3>
      <p class="dev-muted">Replace psk_YOUR_KEY with your key. Full reference: <a href="/api/public/docs" target="_blank" rel="noopener">/api/public/docs</a></p>
      ${this.keySnippets().map(([label, cmd]) => `<p class="dev-snippet-label">${escapeHtml(label)}</p>${devCode(cmd)}`).join("")}
    `;
  },

  openKeyModal() {
    const scopes = this.overview?.scopes || [];
    const campaigns = this.campaigns
      .map((c) => `<option value="${escapeHtml(c.id)}">${escapeHtml(c.name)}</option>`)
      .join("");
    this.openModal(
      "Create API key",
      `<form id="devKeyForm" class="dev-form" novalidate>
        <label for="devKeyName">Name</label>
        <input id="devKeyName" name="name" maxlength="100" placeholder="e.g. Zapier, Google Sheets import" autocomplete="off" />
        <fieldset class="dev-checks"><legend>Scopes</legend>
          ${scopes
            .map(
              (s) => `<label class="dev-check"><input type="checkbox" name="scope" value="${escapeHtml(s.scope)}" ${s.scope === "a2a:invoke" ? "" : "checked"} />
                <span><code>${escapeHtml(s.scope)}</code><small>${escapeHtml(s.description)}</small></span></label>`
            )
            .join("")}
        </fieldset>
        <div class="dev-form-row">
          <div><label for="devKeyCampaign">Default campaign</label>
            <select id="devKeyCampaign" name="campaign"><option value="">None</option>${campaigns}</select>
            <small class="dev-muted">New leads from this key go here unless the request names a campaign.</small></div>
          <div><label for="devKeyExpiry">Expires</label>
            <select id="devKeyExpiry" name="expiry">${DEV_EXPIRY.map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</select></div>
        </div>
        <p class="dev-muted">Keys can read and prepare. They can never send, approve or delete.</p>
        <p class="field-error" id="devKeyError" role="alert"></p>
        <div class="modal-footer">
          <button class="btn-ghost" type="button" data-dev-modal="close">Cancel</button>
          <button class="btn-filled" type="submit" id="devKeySave">Create key</button>
        </div>
      </form>`
    );
    $("#devKeyName")?.focus();
  },

  async createKey(form) {
    const name = form.name.value.trim();
    const scopes = [...form.querySelectorAll("input[name='scope']:checked")].map((i) => i.value);
    const error = $("#devKeyError");
    if (!name) return (error.textContent = "Give the key a name.");
    if (!scopes.length) return (error.textContent = "Pick at least one scope.");
    const save = $("#devKeySave");
    save.disabled = true;
    save.textContent = "Creating...";
    try {
      const body = { name, scopes };
      if (form.campaign.value) body.default_campaign_id = form.campaign.value;
      if (form.expiry.value) body.expires_in_days = Number(form.expiry.value);
      const created = await apiFetch("/developer/keys", { method: "POST", body: JSON.stringify(body) });
      this.openModal(
        "Your new API key",
        `<p class="dev-once"><strong>You will not see this again.</strong> Copy it now and store it somewhere safe.</p>
        ${devCode(created.key, "Copy key")}
        <p class="dev-muted">Send it as <code>Authorization: Bearer ${escapeHtml(created.prefix)}...</code></p>
        <div class="modal-footer"><button class="btn-filled" type="button" data-dev-action="saved-key">I have saved it</button></div>`
      );
    } catch (err) {
      error.textContent = err.message;
      save.disabled = false;
      save.textContent = "Create key";
    }
  },

  async revokeKey(id) {
    try {
      await apiFetch(`/developer/keys/${id}`, { method: "DELETE" });
      showToast("Key revoked. It stops working immediately.");
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
    this.confirming = null;
    await this.loadKeys();
  },

  // ------------------------------------------------------------ webhooks

  async loadEndpoints() {
    try {
      this.endpoints = await apiFetch("/developer/webhooks", { method: "GET" });
    } catch (error) {
      this.endpoints = [];
      showToast(error.message, null, { error: true });
    }
    if (this.selectedEndpoint && !this.endpoints.some((e) => e.id === this.selectedEndpoint)) this.selectedEndpoint = null;
    this.renderWebhooks();
  },

  endpointForm() {
    const events = this.catalog.filter((e) => e.type !== "webhook.test");
    return `<form id="devEndpointForm" class="dev-form dev-card" novalidate>
      <label for="devEndpointUrl">Endpoint URL</label>
      <input id="devEndpointUrl" name="url" type="url" maxlength="2000" placeholder="https://hooks.zapier.com/hooks/catch/..." autocomplete="off" />
      <fieldset class="dev-checks dev-checks-grid"><legend>Events</legend>
        ${events
          .map(
            (e) => `<label class="dev-check"><input type="checkbox" name="event" value="${escapeHtml(e.type)}" ${["reply.received", "outcome.meeting_booked", "pipeline.completed"].includes(e.type) ? "checked" : ""} />
              <span><code>${escapeHtml(e.type)}</code><small>${escapeHtml(e.description)}</small></span></label>`
          )
          .join("")}
      </fieldset>
      <label for="devEndpointDesc">Description <small class="dev-muted">(optional)</small></label>
      <input id="devEndpointDesc" name="description" maxlength="200" placeholder="e.g. Zapier: replies to Slack" />
      <label class="dev-toggle"><input type="checkbox" name="contact" /> Include the contact's email address
        <small class="dev-muted">Only on email.sent and reply.received. Phone numbers are never sent.</small></label>
      <p class="field-error" role="alert">${escapeHtml(this.endpointError)}</p>
      <div class="modal-footer">
        <button class="btn-ghost" type="button" data-dev-action="cancel-endpoint">Cancel</button>
        <button class="btn-filled" type="submit" id="devEndpointSave">Add endpoint</button>
      </div>
    </form>`;
  },

  endpointCard(e) {
    const [label, cls] = DEV_HEALTH[e.health] || [e.health, "wa-none"];
    const id = escapeHtml(e.id);
    const test = this.testResults[e.id];
    const testLine = test
      ? test.busy
        ? '<p class="dev-muted">Sending test...</p>'
        : `<p class="dev-test-result ${test.error ? "bad" : "good"}">Test: ${test.status_code ?? "no response"}${test.ms != null ? ` in ${test.ms} ms` : ""}${test.error ? ` (${escapeHtml(test.error)})` : ""}</p>`
      : "";
    const confirmRotate = this.confirming === `rotate:${e.id}`;
    const confirmDelete = this.confirming === `delete:${e.id}`;
    const confirmLine = confirmRotate
      ? `<span class="dev-confirm">Rotate? The old secret stops working at once.
           <button class="link-button danger" type="button" data-dev-action="rotate" data-id="${id}">Rotate</button>
           <button class="link-button" type="button" data-dev-action="cancel-confirm">Keep</button></span>`
      : confirmDelete
        ? `<span class="dev-confirm">Delete this endpoint and its delivery log?
             <button class="link-button danger" type="button" data-dev-action="delete-endpoint" data-id="${id}">Delete</button>
             <button class="link-button" type="button" data-dev-action="cancel-confirm">Keep</button></span>`
        : "";
    return `<article class="dev-card dev-endpoint ${this.selectedEndpoint === e.id ? "is-selected" : ""}">
      <div class="dev-endpoint-head">
        <code class="dev-url">${escapeHtml(e.url)}</code>
        ${devChip(label, cls)}
      </div>
      ${e.description ? `<p class="dev-muted">${escapeHtml(e.description)}</p>` : ""}
      ${e.disabled_reason ? `<p class="dev-reason">${escapeHtml(e.disabled_reason)}</p>` : ""}
      <div class="dev-chips">${e.events.map((ev) => devChip(ev, "wa-none")).join("")}${e.include_contact_details ? devChip("includes contact email", "warn") : ""}</div>
      <p class="dev-muted">Last success ${devAgo(e.last_success_at)} &middot; last failure ${devAgo(e.last_failure_at)}${e.failure_streak ? ` &middot; ${e.failure_streak} failed in a row` : ""}</p>
      ${testLine}
      <div class="dev-actions">
        <button class="btn-ghost" type="button" data-dev-action="test-endpoint" data-id="${id}" ${e.enabled ? "" : "disabled"}>Send test</button>
        <button class="btn-ghost" type="button" data-dev-action="toggle-endpoint" data-id="${id}">${e.enabled ? "Disable" : "Enable"}</button>
        <button class="btn-ghost" type="button" data-dev-action="ask-rotate" data-id="${id}">Rotate secret</button>
        <button class="btn-ghost" type="button" data-dev-action="select-endpoint" data-id="${id}">Deliveries</button>
        <button class="link-button danger" type="button" data-dev-action="ask-delete" data-id="${id}">Delete</button>
      </div>
      ${confirmLine}
    </article>`;
  },

  deliveriesTable() {
    if (!this.selectedEndpoint) return "";
    const endpoint = this.endpoints.find((e) => e.id === this.selectedEndpoint);
    const rows = this.deliveries
      .map((d) => {
        const [label, cls] = DEV_DELIVERY[d.status] || [d.status, "wa-none"];
        const retryNote = d.status === "pending" && d.next_attempt_at ? `<small>Next try ${escapeHtml(new Date(d.next_attempt_at).toLocaleTimeString())}</small>` : "";
        return `<tr>
          <td>${devAgo(d.created_at)}</td>
          <td><code>${escapeHtml(d.event_type)}</code></td>
          <td>${devChip(label, cls)}${retryNote}</td>
          <td>${d.attempts}</td>
          <td>${d.response_status ?? "-"}${d.response_ms != null ? `<small>${d.response_ms} ms</small>` : ""}</td>
          <td class="dev-error-cell">${d.error ? escapeHtml(d.error) : ""}</td>
          <td><button class="link-button" type="button" data-dev-action="view-payload" data-id="${escapeHtml(d.id)}">View payload</button>
            ${d.status === "success" ? "" : `<button class="link-button" type="button" data-dev-action="retry-delivery" data-id="${escapeHtml(d.id)}">Retry</button>`}</td>
        </tr>`;
      })
      .join("");
    return `<div class="dev-section-head dev-subhead-row">
        <h3>Deliveries <small class="dev-muted">${escapeHtml(endpoint?.url || "")}</small></h3>
        <button class="link-button" type="button" data-dev-action="refresh-deliveries">Refresh</button>
      </div>
      ${
        this.deliveries.length
          ? `<div class="dev-table-wrap"><table class="dev-table"><thead><tr><th>Time</th><th>Event</th><th>Status</th><th>Attempts</th><th>Response</th><th>Error</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>`
          : '<div class="panel-empty">No deliveries yet. Send a test.</div>'
      }`;
  },

  renderWebhooks() {
    const pane = $("#devPaneWebhooks");
    if (!pane || !this.overview) return;
    const max = this.overview.max_endpoints || 5;
    const full = this.endpoints.length >= max;
    const base = this.base();
    pane.innerHTML = `
      <div class="dev-section-head">
        <div><h3>Webhooks</h3><p class="dev-muted">Proscout POSTs signed JSON to your URL when something happens. ${this.endpoints.length} of ${max} endpoints.${
          this.overview.delivery_enabled ? "" : " <strong>Delivery is off (WEBHOOK_DELIVERY_ENABLED=false): events queue but are not sent.</strong>"
        }</p></div>
        ${this.addingEndpoint ? "" : `<button class="btn-filled" type="button" data-dev-action="add-endpoint" ${full ? "disabled" : ""}>Add endpoint</button>`}
      </div>
      ${this.addingEndpoint ? this.endpointForm() : ""}
      <div class="dev-endpoints">${this.endpoints.length ? this.endpoints.map((e) => this.endpointCard(e)).join("") : this.addingEndpoint ? "" : '<div class="panel-empty">No endpoints yet. A free request inspector such as webhook.site is an easy way to try it.</div>'}</div>
      ${this.deliveriesTable()}
      <h3 class="dev-subhead">Verify signatures</h3>
      <p class="dev-muted">Each request has <code>X-Proscout-Signature: t=UNIX,v1=HEX</code>, an HMAC-SHA256 of <code>"{t}.{raw body}"</code> with your endpoint's secret. Also sent: <code>X-Proscout-Event</code> and <code>X-Proscout-Delivery</code> (use it to ignore duplicates). Failed deliveries retry after 1 min, 5 min, 30 min and 2 h; after 5 attempts they stop. A 410 response or 10 failures in a row disables the endpoint.</p>
      ${devCode(DEV_VERIFY_SNIPPET)}
      <h3 class="dev-subhead">Zapier recipes</h3>
      <ol class="dev-recipes">
        <li><strong>Proscout -> Zapier:</strong> create a Zap with the Catch Hook trigger, paste its URL here, pick reply.received, add any action.</li>
        <li><strong>Zapier -> Proscout:</strong> a new Google Sheets row triggers Webhooks by Zapier &gt; Custom Request that POSTs to <code>${escapeHtml(base)}/api/public/v1/leads</code> with the header <code>Authorization: Bearer &lt;key&gt;</code> and a body like <code>{"company_domain": "..."}</code>.</li>
        <li>Chain a second request to <code>${escapeHtml(base)}/api/public/v1/leads/{id}/pipeline</code> to start research and drafting.</li>
      </ol>
      <p class="dev-muted">Zapier's Webhooks app may need a paid plan; Make, n8n or Pipedream work with any URL.</p>
    `;
  },

  async createEndpoint(form) {
    const url = form.url.value.trim();
    const events = [...form.querySelectorAll("input[name='event']:checked")].map((i) => i.value);
    if (!url) return this.showEndpointError("Enter the URL to send events to.");
    if (!events.length) return this.showEndpointError("Pick at least one event.");
    const save = $("#devEndpointSave");
    save.disabled = true;
    save.textContent = "Checking URL...";
    try {
      const created = await apiFetch("/developer/webhooks", {
        method: "POST",
        body: JSON.stringify({ url, events, description: form.description.value.trim() || null, include_contact_details: form.contact.checked }),
      });
      this.addingEndpoint = false;
      this.selectedEndpoint = created.id;
      this.deliveries = [];
      await this.loadEndpoints();
      this.showSecret(created.secret, "Signing secret");
    } catch (error) {
      this.endpointError = error.message;
      save.disabled = false;
      save.textContent = "Add endpoint";
      form.querySelector(".field-error").textContent = error.message;
    }
  },

  showEndpointError(message) {
    const el = $("#devEndpointForm .field-error");
    if (el) el.textContent = message;
  },

  showSecret(secret, title) {
    this.openModal(
      title,
      `<p class="dev-once"><strong>You will not see this secret again.</strong> Use it to verify the X-Proscout-Signature header.</p>
      ${devCode(secret, "Copy secret")}
      <div class="modal-footer"><button class="btn-filled" type="button" data-dev-modal="close">I have saved it</button></div>`
    );
  },

  async testEndpoint(id) {
    this.testResults[id] = { busy: true };
    this.renderWebhooks();
    try {
      this.testResults[id] = await apiFetch(`/developer/webhooks/${id}/test`, { method: "POST" });
    } catch (error) {
      this.testResults[id] = { status_code: null, ms: null, error: error.message };
    }
    await this.loadEndpoints();
    if (this.selectedEndpoint === id) await this.loadDeliveries(id);
  },

  async toggleEndpoint(id) {
    const endpoint = this.endpoints.find((e) => e.id === id);
    if (!endpoint) return;
    try {
      await apiFetch(`/developer/webhooks/${id}`, { method: "PATCH", body: JSON.stringify({ enabled: !endpoint.enabled }) });
      showToast(endpoint.enabled ? "Endpoint disabled" : "Endpoint enabled");
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
    await this.loadEndpoints();
  },

  async rotateSecret(id) {
    this.confirming = null;
    try {
      const result = await apiFetch(`/developer/webhooks/${id}/rotate-secret`, { method: "POST" });
      this.renderWebhooks();
      this.showSecret(result.secret, "New signing secret");
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
  },

  async deleteEndpoint(id) {
    this.confirming = null;
    try {
      await apiFetch(`/developer/webhooks/${id}`, { method: "DELETE" });
      if (this.selectedEndpoint === id) this.selectedEndpoint = null;
      showToast("Endpoint deleted");
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
    await this.loadEndpoints();
  },

  async loadDeliveries(id) {
    if (!id) return;
    this.selectedEndpoint = id;
    try {
      this.deliveries = await apiFetch(`/developer/webhooks/${id}/deliveries?limit=50`, { method: "GET" });
    } catch (error) {
      this.deliveries = [];
      showToast(error.message, null, { error: true });
    }
    this.renderWebhooks();
  },

  viewPayload(id) {
    const delivery = this.deliveries.find((d) => d.id === id);
    if (!delivery) return;
    this.openModal(`Payload: ${delivery.event_type}`, devCode(JSON.stringify(delivery.payload, null, 2), "Copy JSON"));
  },

  async retryDelivery(id) {
    try {
      const result = await apiFetch(`/developer/webhooks/deliveries/${id}/retry`, { method: "POST" });
      showToast(result.error ? `Retry failed: ${result.error}` : `Delivered (${result.status_code} in ${result.ms} ms)`, null, { error: Boolean(result.error) });
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
    await this.loadEndpoints();
    await this.loadDeliveries(this.selectedEndpoint);
  },

  // ------------------------------------------------------------ A2A

  async loadA2a() {
    try {
      this.a2a = await apiFetch("/developer/a2a", { method: "GET" });
    } catch (error) {
      $("#devPaneA2a").innerHTML = `<p class="email-settings-muted">${escapeHtml(error.message)}</p>`;
      return;
    }
    this.renderA2a();
  },

  renderA2a() {
    const pane = $("#devPaneA2a");
    const a = this.a2a;
    if (!pane || !a) return;
    const sendExample = `curl -X POST ${a.endpoint_url} \\
  -H "Authorization: Bearer psk_YOUR_KEY" -H "A2A-Version: 1.0" -H "Content-Type: application/json" \\
  -d '{"jsonrpc": "2.0", "id": 1, "method": "SendMessage", "params": {"message": {"role": "ROLE_USER", "messageId": "msg-1", "parts": [{"text": "Prepare outreach drafts for stripe.com"}]}}}'`;
    const demo = `python scripts/a2a_demo_client.py --base-url ${this.base()} --key psk_YOUR_KEY --domain notion.so`;
    const rows = a.recent_tasks
      .map((t) => {
        const [label, cls] = DEV_TASK_STATES[t.state] || [t.state, "wa-none"];
        return `<tr><td><strong>${escapeHtml(t.company || "Lead")}</strong><small><code>${escapeHtml(t.task_id)}</code></small></td>
          <td>${devChip(label, cls)}</td><td>${devAgo(t.created_at)}</td><td>${escapeHtml(t.key_name || "Deleted key")}</td></tr>`;
      })
      .join("");
    pane.innerHTML = `
      <div class="dev-section-head">
        <div><h3>A2A server</h3><p class="dev-muted">Protocol: A2A ${escapeHtml(a.version)} (JSON-RPC). Other AI agents discover Proscout from the Agent Card and call it with an API key that has the <code>a2a:invoke</code> scope.</p></div>
        <button class="btn-ghost" type="button" data-dev-action="view-card">View agent card</button>
      </div>
      <div class="dev-urls">
        <p class="dev-snippet-label">Agent Card URL</p>${devCode(a.card_url)}
        <p class="dev-snippet-label">Endpoint URL</p>${devCode(a.endpoint_url)}
      </div>
      <div class="dev-card dev-skill">
        <strong>${escapeHtml(a.skill.name)}</strong> <code>${escapeHtml(a.skill.id)}</code>
        <p>${escapeHtml(a.skill.description)}</p>
        <div class="dev-chips">${a.skill.tags.map((t) => devChip(t, "wa-none")).join("")}</div>
      </div>
      <p class="dev-muted">Supported: SendMessage, GetTask, CancelTask. Streaming, push notifications and ListTasks are not supported. When a task pauses for input, reply with the task id and a data part <code>{"contact_index": 0}</code> or <code>{"continue": true}</code>.</p>
      <p class="dev-snippet-label">Example: SendMessage</p>${devCode(sendExample)}
      <p class="dev-snippet-label">Demo client (runs a whole conversation)</p>${devCode(demo)}
      <div class="dev-section-head dev-subhead-row"><h3>Recent A2A tasks</h3><button class="link-button" type="button" data-dev-action="refresh-a2a">Refresh</button></div>
      ${
        rows
          ? `<div class="dev-table-wrap"><table class="dev-table"><thead><tr><th>Company</th><th>State</th><th>Created</th><th>Key</th></tr></thead><tbody>${rows}</tbody></table></div>`
          : '<div class="panel-empty">No A2A tasks yet.</div>'
      }
    `;
  },
};

document.addEventListener("click", (event) => {
  if (event.target.closest("[data-settings-panel='developers']")) DevelopersPage.load();
});
