// Insights page and loss reports (Feature 19). Loaded after console.js and uses its helpers.

const LOSS_REASONS = {
  wrong_contact: ["Wrong contact", "warn"],
  poor_icp_fit: ["Poor fit", "warn"],
  timing: ["Timing", "info"],
  budget: ["Budget", "warn"],
  competitor: ["Competitor", "outcome"],
  no_need: ["No need", "bad"],
  message_relevance: ["Message not relevant", "warn"],
  deliverability: ["Deliverability", "bad"],
  no_engagement: ["No engagement", ""],
  unsubscribed: ["Unsubscribed", "bad"],
  unknown: ["Unknown", ""],
};
const LOSS_TYPES = {
  not_interested: ["Not interested", "bad"],
  unsubscribed: ["Unsubscribed", "bad"],
  no_response: ["No response", ""],
  other: ["Other", ""],
};
const LOSS_STAGES = {
  unsubscribed: "Unsubscribed",
  bounced: "Bounced",
  replied_not_interested: "Replied: not interested",
  replied_objection: "Replied: objection",
  replied_not_now: "Replied: not now",
  replied_other: "Replied: other",
  clicked_no_reply: "Clicked, no reply",
  opened_no_reply: "Opened, no reply",
  delivered_no_open: "Delivered, not opened",
  no_tracking_data: "No tracking data",
  sent_no_data: "Sent, no delivery data",
};
const LOSS_CONFIDENCE = { high: ["High confidence", "good"], medium: ["Medium confidence", "warn"], low: ["Low confidence", ""] };
const LOSS_KEYS = {
  ceo_founder: "CEO / founder",
  c_level: "C-level",
  vp: "VP",
  director_head: "Director / head",
  manager: "Manager",
  ic: "Individual contributor",
  ideal: "Ideal",
  acceptable: "Acceptable",
  fallback: "Low authority",
  unknown: "Not recorded",
};
const LOSS_SOURCE_TYPES = { email: "Email", reply: "Reply", note: "Note", event: "Tracking", fact: "Fact" };
const LOSS_POLL_MS = 8000;
const LOSS_POLL_TRIES = 25;

function lossWords(value) {
  return capitalize(String(value || "").replace(/_/g, " "));
}

function lossChip(map, key) {
  if (!key) return "";
  const [label, cls] = map[key] || [lossWords(key), ""];
  return `<span class="memory-chip ${cls}">${escapeHtml(label)}</span>`;
}

function lossStageChip(stage) {
  return stage ? `<span class="memory-chip sent">${escapeHtml(LOSS_STAGES[stage] || lossWords(stage))}</span>` : "";
}

const LOSS_SAMPLE_BADGE = '<span class="memory-chip info">Sample</span>';
const LOSS_FAILED_CHIP = '<span class="memory-chip bad">Analysis failed</span>';

function lossError(error) {
  showToast(error.message, null, { error: true });
}

// Analyze one lead while a button shows progress. Returns the report, or null after an error toast.
async function analyzeLoss(leadId, button) {
  const label = button?.innerHTML;
  const messages = ["Reading the conversation...", "Checking the facts...", "Writing the report..."];
  let step = 0;
  const show = () => {
    if (button) button.innerHTML = `<span class="btn-spinner"></span>${messages[step++ % messages.length]}`;
  };
  if (button) button.disabled = true;
  show();
  const timer = window.setInterval(show, 3500);
  try {
    const report = await apiFetch(`/leads/${leadId}/loss-analysis`, { method: "POST" });
    showToast("Loss report ready");
    if (leadId === LeadLoss.leadId) LeadLoss.setReport(report);
    Insights.refresh();
    return report;
  } catch (error) {
    lossError(error);
    return null;
  } finally {
    window.clearInterval(timer);
    if (button) {
      button.disabled = false;
      button.innerHTML = label;
    }
  }
}

async function sendLossToNotion(reportId, button) {
  const label = button.innerHTML;
  button.disabled = true;
  button.innerHTML = '<span class="btn-spinner"></span>Sending';
  try {
    const { notion_page_url: url } = await apiFetch(`/loss-reports/${reportId}/notion`, { method: "POST" });
    showToast("Sent to Notion", { label: "Open", onClick: () => window.open(safeExternalUrl(url), "_blank", "noopener") });
    Insights.refresh();
    return url;
  } catch (error) {
    lossError(error);
    return null;
  } finally {
    button.disabled = false;
    button.innerHTML = label;
  }
}

function lossNotionButton(report) {
  if (!report.primary_reason) return "";
  return report.notion_page_url
    ? `<a class="link-button" href="${escapeHtml(safeExternalUrl(report.notion_page_url))}" target="_blank" rel="noopener noreferrer">Open in Notion</a>`
    : `<button class="btn-ghost" type="button" data-loss-action="notion" data-id="${escapeHtml(report.id)}">Send to Notion</button>`;
}

// ------------------------------------------------------------------ Insights page

const Insights = {
  tab: "reports",
  items: [],
  total: 0,
  samples: 0,
  campaigns: [],
  patterns: null,
  includeSample: false,
  filters: { campaign_id: "", reason: "" },
  days: 90,
  devMode: false,
  error: "",
  loading: false,
  seq: 0,
  limit: 25,

  get visible() {
    return $("#section-insights")?.classList.contains("is-active");
  },

  async load() {
    const [campaigns, config] = await Promise.all([
      apiFetch("/campaigns", { method: "GET" }).catch(() => []),
      SequenceConfig.get(),
    ]);
    this.campaigns = campaigns;
    this.devMode = Boolean(config.dev_mode);
    await this.fetch();
  },

  refresh() {
    if (this.visible) this.fetch();
  },

  async fetch(append = false) {
    const seq = ++this.seq;
    this.loading = true;
    this.error = "";
    if (!append) this.render();
    const params = new URLSearchParams();
    if (this.filters.campaign_id) params.set("campaign_id", this.filters.campaign_id);
    if (this.includeSample) params.set("include_sample", "true");
    try {
      if (this.tab === "reports") {
        if (this.filters.reason) params.set("reason", this.filters.reason);
        params.set("limit", this.limit);
        params.set("offset", append ? this.items.length : 0);
        const result = await apiFetch(`/loss-reports?${params}`, { method: "GET" });
        if (seq !== this.seq) return;
        this.items = append ? this.items.concat(result.items) : result.items;
        this.total = result.total;
        this.samples = result.sample_reports;
      } else {
        params.set("days", this.days);
        const result = await apiFetch(`/insights/losses?${params}`, { method: "GET" });
        if (seq !== this.seq) return;
        this.patterns = result;
        this.samples = result.sample_reports;
      }
    } catch (error) {
      if (seq !== this.seq) return;
      this.error = error.message;
    }
    this.loading = false;
    this.render();
  },

  render() {
    $$("#insightTabs [data-insight-tab]").forEach((button) => {
      const active = button.dataset.insightTab === this.tab;
      button.classList.toggle("is-active", active);
      button.setAttribute("aria-selected", active ? "true" : "false");
    });
    $("#insightDev").hidden = !this.devMode;
    $("#insightDev [data-insight-action=remove-samples]").hidden = !this.samples;
    this.renderControls();
    const body = $("#insightBody");
    if (this.error) body.innerHTML = `<p class="msg-error">Could not load insights: ${escapeHtml(this.error)}</p>`;
    else if (this.tab === "reports") body.innerHTML = this.reportsTemplate();
    else body.innerHTML = this.patternsTemplate();
  },

  renderControls() {
    const option = (value, label, current) =>
      `<option value="${escapeHtml(value)}" ${String(current) === String(value) ? "selected" : ""}>${escapeHtml(label)}</option>`;
    const campaign = `<select data-insight-filter="campaign_id" aria-label="Campaign">${option("", "All campaigns", this.filters.campaign_id)}${this.campaigns
      .map((c) => option(c.id, c.name, this.filters.campaign_id))
      .join("")}</select>`;
    const second =
      this.tab === "reports"
        ? `<select data-insight-filter="reason" aria-label="Reason">${option("", "All reasons", this.filters.reason)}${Object.entries(LOSS_REASONS)
            .map(([key, [label]]) => option(key, label, this.filters.reason))
            .join("")}</select>`
        : `<select data-insight-filter="days" aria-label="Period">${[30, 90, 365].map((d) => option(d, `Last ${d} days`, this.days)).join("")}</select>`;
    const sample = this.samples
      ? `<label class="insight-sample"><input type="checkbox" data-insight-sample ${this.includeSample ? "checked" : ""} /> Include sample data</label>`
      : "";
    $("#insightControls").innerHTML = campaign + second + sample;
  },

  reportsTemplate() {
    if (this.loading && !this.items.length) return '<p class="email-settings-muted">Loading loss reports...</p>';
    if (!this.items.length) {
      const filtered = this.filters.campaign_id || this.filters.reason;
      return `<div class="empty-state page-empty">
        <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20V4M4 20h16M8 16v-5M12 16V8M16 16v-3" /></svg>
        <strong>${filtered ? "No loss reports match these filters" : "No loss reports yet."}</strong>
        ${filtered ? "" : "<span>Mark a lead Not interested or analyze one from its panel.</span>"}
      </div>`;
    }
    const rows = this.items
      .map((item) => {
        const id = escapeHtml(item.id);
        const again = item.lead_id
          ? `<button class="btn-ghost" type="button" data-loss-action="reanalyze" data-lead="${escapeHtml(item.lead_id)}">Re-analyze</button>`
          : "";
        return `<tr>
          <td><b>${escapeHtml(item.company_name)}</b>${item.sample ? LOSS_SAMPLE_BADGE : `<small>${escapeHtml(item.contact_name || "")}</small>`}</td>
          <td>${lossChip(LOSS_TYPES, item.loss_type)}</td>
          <td>${lossStageChip(item.stall_stage)}</td>
          <td>${item.primary_reason ? lossChip(LOSS_REASONS, item.primary_reason) : ""}${item.status === "failed" ? LOSS_FAILED_CHIP : ""}</td>
          <td>${lossChip(LOSS_CONFIDENCE, item.confidence)}</td>
          <td><time>${escapeHtml(formatDate(item.analyzed_at) || "-")}</time></td>
          <td><div class="insight-row-actions">
            <button class="btn-outline" type="button" data-loss-action="view" data-id="${id}">View</button>${again}${lossNotionButton(item)}
          </div></td>
        </tr>`;
      })
      .join("");
    const more =
      this.items.length < this.total
        ? `<div class="signal-more"><button class="btn-outline" type="button" data-insight-action="more">Load more</button></div>`
        : "";
    return `<div class="campaign-table-wrap insight-table-wrap"><table class="campaign-table insight-table">
      <thead><tr><th>Lead</th><th>Loss type</th><th>Stalled at</th><th>Main reason</th><th>Confidence</th><th>Date</th><th>Actions</th></tr></thead>
      <tbody>${rows}</tbody></table></div>${more}`;
  },

  barsTemplate(title, rows, label) {
    const bars = rows
      .map(
        (row) => `<li class="${row.low_sample ? "is-low" : ""}">
          <span class="insight-bar-label" title="${escapeHtml(label(row.key))}">${escapeHtml(label(row.key))}</span>
          <span class="insight-bar" aria-hidden="true"><span style="width:${Number(row.pct)}%"></span></span>
          <span class="insight-bar-value">${row.count} <small>(${Math.round(row.pct)}%)${row.low_sample ? " low sample" : ""}</small></span>
        </li>`,
      )
      .join("");
    return `<article class="insight-card"><h3>${title}</h3><ul class="insight-bars">${bars}</ul></article>`;
  },

  patternsTemplate() {
    const p = this.patterns;
    if (!p) return '<p class="email-settings-muted">Loading patterns...</p>';
    if (!p.total) {
      return `<div class="empty-state page-empty"><strong>No patterns yet</strong><span>Patterns appear once there are loss reports in this period.</span></div>`;
    }
    const stat = (value, label) => `<article class="stat-card"><strong>${value ?? "-"}</strong><span>${label}</span></article>`;
    const mapped = (map) => (key) => (Array.isArray(map[key]) ? map[key][0] : map[key]) || lossWords(key);
    const plain = mapped(LOSS_KEYS);
    const signal = (key) => (key === "unknown" ? "No signal" : lossWords(key));
    return `
      <div class="stat-grid insight-stats">
        ${stat(p.total, "Loss reports")}${stat(p.avg_days_active, "Average days active")}${stat(p.avg_followups_sent, "Average follow-ups sent")}
      </div>
      <div class="insight-caveat" role="note">${p.caveats.map((c) => `<p>${escapeHtml(c)}</p>`).join("")}</div>
      <div class="insight-grid">
        ${this.barsTemplate("Reasons", p.by_reason, mapped(LOSS_REASONS))}
        ${this.barsTemplate("Stall stage", p.by_stage, mapped(LOSS_STAGES))}
        ${this.barsTemplate("Contact authority", p.by_contact_relevance, plain)}
        ${this.barsTemplate("Title level", p.by_title_bucket, plain)}
        ${this.barsTemplate("Signal type", p.by_signal_type, signal)}
        ${this.barsTemplate("Message approach", p.by_variant_approach, plain)}
        ${this.barsTemplate("Channel", p.by_channel, plain)}
        ${this.barsTemplate("Top industries", p.top_industries, plain)}
      </div>`;
  },

  async analyzeStale(button) {
    const label = button.innerHTML;
    button.disabled = true;
    button.innerHTML = '<span class="btn-spinner"></span>Analyzing...';
    try {
      const r = await apiFetch("/loss-reports/analyze-stale", { method: "POST" });
      if (r.limit_reached && !r.analyzed) showToast("Daily analysis limit reached", null, { error: true });
      else if (!r.analyzed && !r.skipped && !r.remaining) showToast("No gone-cold leads to analyze");
      else {
        const failed = r.skipped ? `, ${r.skipped} failed` : "";
        const left = r.remaining ? `, ${r.remaining} remaining${r.limit_reached ? " (daily limit reached)" : ""}` : "";
        showToast(`Analyzed ${plural(r.analyzed, "lead")}${failed}${left}`);
      }
      await this.fetch();
    } catch (error) {
      lossError(error);
    } finally {
      button.disabled = false;
      button.innerHTML = label;
    }
  },

  async samplesAction(method) {
    try {
      const r = await apiFetch("/dev/loss-reports/sample", { method });
      this.includeSample = method === "POST";
      showToast(method === "POST" ? `Added ${plural(r.created, "sample report")}` : `Removed ${plural(r.deleted, "sample report")}`);
      await this.fetch();
    } catch (error) {
      lossError(error);
    }
  },

  init() {
    const section = $("#section-insights");
    if (!section) return;
    section.addEventListener("click", async (event) => {
      const tab = event.target.closest("[data-insight-tab]");
      if (tab) {
        this.tab = tab.dataset.insightTab;
        this.fetch();
        return;
      }
      const page = event.target.closest("[data-insight-action]");
      if (page) {
        const action = page.dataset.insightAction;
        if (action === "stale") this.analyzeStale(page);
        if (action === "more") this.fetch(true);
        if (action === "add-samples") this.samplesAction("POST");
        if (action === "remove-samples") this.samplesAction("DELETE");
        return;
      }
      const button = event.target.closest("[data-loss-action]");
      if (!button) return;
      const { lossAction: action, id, lead } = button.dataset;
      if (action === "view") LossReportView.openById(id);
      if (action === "notion") sendLossToNotion(id, button);
      if (action === "reanalyze") LossReportView.open(await analyzeLoss(lead, button));
    });
    section.addEventListener("change", (event) => {
      const key = event.target.dataset.insightFilter;
      if (key === "days") this.days = Number(event.target.value);
      else if (key) this.filters[key] = event.target.value;
      else if ("insightSample" in event.target.dataset) this.includeSample = event.target.checked;
      else return;
      this.fetch();
    });
  },
};

// ------------------------------------------------------------------ report dialog

const LossReportView = {
  report: null,

  async openById(id) {
    try {
      this.open(await apiFetch(`/loss-reports/${id}`, { method: "GET" }));
    } catch (error) {
      lossError(error);
    }
  },

  open(report) {
    if (!report) return;
    this.report = report;
    this.render();
    const modal = $("#lossReportModal");
    modal.removeAttribute("hidden");
    modal.querySelector(".modal-card").scrollTop = 0;
    modal.querySelector(".modal-close").focus();
  },

  close() {
    $("#lossReportModal")?.setAttribute("hidden", "");
    this.report = null;
  },

  factsTemplate(facts) {
    const tracked = (value) => (facts.tracking_data ? value : "Not tracked");
    const score = (value, of) => (value === null || value === undefined ? "Not recorded" : `${value} / ${of}`);
    const relevance = LOSS_KEYS[facts.contact_relevance] || "Not recorded";
    const reply = facts.reply_intent
      ? `${lossWords(facts.reply_intent)}${facts.reply_objection_type ? ` (${facts.reply_objection_type})` : ""}`
      : "No reply";
    const cells = [
      ["Emails sent", facts.emails_sent],
      ["Follow-ups", facts.followups_sent],
      ["Days active", facts.days_active],
      ["Delivered", tracked(facts.delivered)],
      ["Opens", tracked(facts.opens)],
      ["Clicks", tracked(facts.clicks)],
      ["Reply", reply],
      ["Contact authority", `${relevance}${facts.contact_fit_score === null ? "" : `, ${facts.contact_fit_score} / 100`}`],
      ["Persona fit", score(facts.persona_overall_fit, 10)],
      ["Signal", facts.signal_type ? lossWords(facts.signal_type) : "None"],
    ];
    const test = ["test", "mixed"].includes(facts.send_mode)
      ? '<p class="loss-note">Emails ran in test mode to your own inbox, so opens and clicks are not the contact\'s.</p>'
      : "";
    return `<dl class="loss-facts">${cells.map(([k, v]) => `<div><dt>${k}</dt><dd>${escapeHtml(v)}</dd></div>`).join("")}</dl>${test}`;
  },

  // One statement with its source badges; the excerpt opens underneath.
  citedTemplate(items, key = "text") {
    if (!items?.length) return '<p class="loss-none">Nothing recorded.</p>';
    const sources = Object.fromEntries((this.report.sources || []).map((s) => [s.id, s]));
    return `<ul class="loss-list">${items
      .map(
        (item) => `<li><p>${escapeHtml(item[key])}</p><div class="loss-badges">${item.source_ids
          .filter((id) => sources[id])
          .map(
            (id) =>
              `<button type="button" class="loss-badge" data-loss-source="${escapeHtml(id)}" aria-expanded="false">${escapeHtml(id)} ${LOSS_SOURCE_TYPES[sources[id].type] || ""}</button>`,
          )
          .join("")}</div><blockquote class="loss-excerpt" hidden></blockquote></li>`,
      )
      .join("")}</ul>`;
  },

  toggleSource(badge) {
    const box = badge.closest("li").querySelector(".loss-excerpt");
    const wasOpen = badge.getAttribute("aria-expanded") === "true";
    badge.parentElement.querySelectorAll(".loss-badge").forEach((b) => b.setAttribute("aria-expanded", "false"));
    box.hidden = wasOpen;
    if (wasOpen) return;
    const source = this.report.sources.find((s) => s.id === badge.dataset.lossSource);
    box.textContent = source.text;
    badge.setAttribute("aria-expanded", "true");
  },

  reengageTemplate(r) {
    if (!r?.worth_it) return '<div class="loss-reengage"><strong>Re-engaging is not recommended</strong></div>';
    const when = r.suggested_wait_days ? ` in about ${plural(r.suggested_wait_days, "day")}` : "";
    return `<div class="loss-reengage is-yes"><strong>Worth trying again${when}</strong>${r.angle ? `<p>${escapeHtml(r.angle)}</p>` : ""}</div>`;
  },

  render() {
    const r = this.report;
    const d = r.report || {};
    const section = (title, html, cls = "") => `<section class="loss-section ${cls}"><h3>${title}</h3>${html}</section>`;
    $("#lossReportTitle").textContent = r.company_name;
    const again = r.lead_id ? '<button class="btn-outline" type="button" data-loss-action="reanalyze">Re-analyze</button>' : "";
    const openLead = r.lead_id ? '<button class="btn-ghost" type="button" data-loss-action="lead">Open lead</button>' : "";
    $("#lossReportBody").innerHTML = `
      <div class="memory-head">
        ${r.sample ? LOSS_SAMPLE_BADGE : ""}${r.contact_name ? `<span class="loss-contact">${escapeHtml(r.contact_name)}</span>` : ""}
        ${lossChip(LOSS_TYPES, r.loss_type)}${lossStageChip(r.stall_stage)}
        ${r.analyzed_at ? `<time>${escapeHtml(formatDate(r.analyzed_at))}${r.version > 1 ? `, version ${r.version}` : ""}</time>` : ""}
      </div>
      ${r.status === "failed" ? `<p class="playbook-error" role="alert">The last analysis failed: ${escapeHtml(r.error || "unknown error")}</p>` : ""}
      ${r.summary ? `<p class="loss-summary">${escapeHtml(r.summary)}</p>` : ""}
      ${r.facts ? section("What the data shows", this.factsTemplate(r.facts)) : ""}
      ${
        r.primary_reason
          ? `
        ${section("Primary reason", `<div class="memory-head">${lossChip(LOSS_REASONS, r.primary_reason)}${lossChip(LOSS_CONFIDENCE, r.confidence)}</div>`)}
        ${section("Evidence", this.citedTemplate(d.evidence, "claim"))}
        ${section("What worked", this.citedTemplate(d.what_worked))}
        ${section("What did not", this.citedTemplate(d.what_didnt))}
        ${d.contributing_factors?.length ? section("Contributing factors", `<div class="memory-head">${d.contributing_factors.map((f) => lossChip(LOSS_REASONS, f)).join("")}</div>`) : ""}
        ${d.hypotheses?.length ? section("Hypotheses (unverified)", `<ul class="loss-hypotheses">${d.hypotheses.map((h) => `<li>${escapeHtml(h)}</li>`).join("")}</ul>`) : ""}
        ${section("Recommended actions", this.citedTemplate(d.recommended_actions))}
        ${section("Re-engage", this.reengageTemplate(d.reengage))}
        ${d.validation_notes?.length ? `<div class="loss-note">${d.validation_notes.map((n) => `<p>${escapeHtml(n)}</p>`).join("")}</div>` : ""}`
          : ""
      }
      <div class="modal-footer">${openLead}${lossNotionButton(r)}${again}</div>`;
  },

  init() {
    const modal = $("#lossReportModal");
    if (!modal) return;
    modal.addEventListener("click", async (event) => {
      if (event.target === modal) return this.close();
      const badge = event.target.closest("[data-loss-source]");
      if (badge) return this.toggleSource(badge);
      const button = event.target.closest("[data-loss-action]");
      if (!button) return undefined;
      const action = button.dataset.lossAction;
      const current = this.report;
      if (action === "close") this.close();
      if (action === "lead") {
        this.close();
        Signals.openLead(current.lead_id);
      }
      if (action === "reanalyze") {
        const report = await analyzeLoss(current.lead_id, button);
        if (report && this.report === current) this.open(report);
      }
      if (action === "notion") {
        const url = await sendLossToNotion(current.id, button);
        if (url) {
          current.notion_page_url = url;
          if (this.report === current) this.render();
        }
      }
      return undefined;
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

// --------------------------------------------------------------- lead panel block

const LeadLoss = {
  leadId: null,
  data: null,
  waiting: false,
  timer: null,

  async open(lead) {
    this.close();
    this.leadId = lead?.id || null;
    this.render();
    await this.load();
  },

  close() {
    window.clearTimeout(this.timer);
    this.leadId = null;
    this.data = null;
    this.waiting = false;
  },

  setReport(report) {
    window.clearTimeout(this.timer);
    this.waiting = false;
    this.data = { can_analyze: true, auto_enabled: true, ...this.data, report };
    this.render();
  },

  async load() {
    const leadId = this.leadId;
    if (!leadId) return;
    try {
      const data = await apiFetch(`/leads/${leadId}/loss-report`, { method: "GET" });
      if (leadId === this.leadId) this.data = data;
    } catch {
      // The block stays hidden.
    }
    this.render();
  },

  // After "Not interested" or a logged reply, the report is written in the background.
  watch(leadId) {
    if (leadId !== this.leadId || !this.data?.can_analyze || !this.data.auto_enabled) return;
    const stamp = (r) => `${r?.version}|${r?.status}|${r?.analyzed_at}`;
    const before = stamp(this.data.report);
    let tries = 0;
    const poll = async () => {
      if (leadId !== this.leadId || !this.waiting) return;
      await this.load();
      if (leadId !== this.leadId || !this.waiting) return;
      if (stamp(this.data?.report) !== before) {
        this.waiting = false;
        this.render();
        Insights.refresh();
        if (this.data.report?.status === "completed") {
          showToast("Loss report ready", { label: "View", onClick: () => LossReportView.open(this.data?.report) });
        }
      } else if (++tries < LOSS_POLL_TRIES) {
        this.timer = window.setTimeout(poll, LOSS_POLL_MS);
      } else {
        this.waiting = false;
        this.render();
      }
    };
    window.clearTimeout(this.timer);
    this.waiting = true;
    this.render();
    this.timer = window.setTimeout(poll, LOSS_POLL_MS);
  },

  // renderPanel() rebuilds the Overview tab; put the section back each time.
  mount() {
    const overview = $("#leadTabOverview");
    if (!overview) return;
    if (!$("#leadLossSection")) {
      const section = document.createElement("section");
      section.className = "panel-section lead-loss";
      section.id = "leadLossSection";
      section.hidden = true;
      overview.appendChild(section);
    }
    this.render();
  },

  render() {
    const section = $("#leadLossSection");
    if (!section) return;
    const report = this.data?.report;
    section.hidden = !(report || this.data?.can_analyze);
    if (section.hidden) return;
    let body;
    if (this.waiting) {
      body = '<p class="email-settings-muted"><span class="btn-spinner"></span>Writing a loss report...</p>';
    } else if (report) {
      body = `
        <div class="memory-head">${lossChip(LOSS_REASONS, report.primary_reason)}${lossStageChip(report.stall_stage)}${report.status === "failed" ? LOSS_FAILED_CHIP : ""}</div>
        <p class="loss-summary">${escapeHtml(report.primary_reason ? report.summary : report.error)}</p>
        ${
          report.primary_reason
            ? '<button class="btn-outline" type="button" data-lead-loss="view">View report</button>'
            : '<button class="btn-outline" type="button" data-lead-loss="analyze">Try again</button>'
        }`;
    } else {
      body = `<p class="email-settings-muted">Find out why this lead went quiet, based on what Proscout recorded.</p>
        <button class="btn-outline" type="button" data-lead-loss="analyze">Analyze loss</button>`;
    }
    section.innerHTML = `<h3>Loss report</h3>${body}`;
  },

  init() {
    $("#leadDetailPanel")?.addEventListener("click", async (event) => {
      const button = event.target.closest("[data-lead-loss]");
      if (!button) return;
      const leadId = this.leadId;
      if (button.dataset.leadLoss === "view") LossReportView.open(this.data.report);
      else {
        const report = await analyzeLoss(leadId, button);
        if (leadId === this.leadId) {
          if (report) LossReportView.open(report);
          else this.load();
        }
      }
    });
  },
};

// ----------------------------------------------- Settings > Notion: reports page

// Used by NotionSettings.render() in console.js.
function notionReportsRow(status) {
  const page = status.reports_page;
  return `
    <div class="email-settings-row"><span>Loss reports page</span><strong>${page ? escapeHtml(page.title) : "Not chosen"}</strong></div>
    <div class="slack-actions">
      <button class="btn-outline" type="button" data-reports-page="open">${page ? "Change page" : "Choose page"}</button>
      ${page ? '<button class="btn-ghost" type="button" data-reports-page="clear">Clear</button>' : ""}
    </div>
    <p class="email-settings-muted">Choose a page in Notion where reports will be created. Your integration must be added to it and have the Insert content capability.</p>`;
}

const ReportsPagePicker = {
  pages: [],
  cursor: null,
  searching: false,
  saving: "",
  error: "",
  seq: 0,
  timer: null,

  open() {
    $("#reportsPageSearch").value = "";
    $("#reportsPageModal").removeAttribute("hidden");
    $("#reportsPageSearch").focus();
    this.search(false);
  },

  close() {
    $("#reportsPageModal").setAttribute("hidden", "");
  },

  async search(more) {
    const seq = ++this.seq;
    const params = new URLSearchParams();
    const q = $("#reportsPageSearch").value.trim();
    if (q) params.set("q", q);
    if (more && this.cursor) params.set("cursor", this.cursor);
    this.searching = true;
    this.error = "";
    if (!more) this.pages = [];
    this.render();
    try {
      const result = await apiFetch(`/notion/pages?${params}`, { method: "GET" });
      if (seq !== this.seq) return;
      this.pages = this.pages.concat(result.items || []);
      this.cursor = result.next_cursor || null;
    } catch (error) {
      if (seq !== this.seq) return;
      this.error = error.message;
    }
    this.searching = false;
    this.render();
  },

  render() {
    const rows = this.pages
      .map(
        (page) => `<div class="playbook-page-row">
          <div><strong>${escapeHtml(page.title)}</strong><small>Edited ${escapeHtml(Leads.timeAgo(page.last_edited_time))}</small></div>
          <button class="btn-outline" type="button" data-reports-page="pick" data-id="${escapeHtml(page.id)}" ${this.saving ? "disabled" : ""}>${
            this.saving === page.id ? '<span class="btn-spinner"></span>Saving' : "Choose"
          }</button></div>`,
      )
      .join("");
    const empty =
      !rows && !this.searching && !this.error
        ? '<p class="playbook-empty-search">No pages found. Add your integration to a page in Notion (... &gt; Connections), then search again.</p>'
        : "";
    const footer = this.searching
      ? '<p class="email-settings-muted"><span class="btn-spinner"></span>Searching Notion...</p>'
      : this.cursor
        ? '<button class="btn-ghost" type="button" data-reports-page="more">Load more</button>'
        : "";
    $("#reportsPageList").innerHTML =
      (this.error ? `<p class="playbook-error" role="alert">${escapeHtml(this.error)}</p>` : "") + rows + empty + footer;
  },

  async save(pageId) {
    if (this.saving) return;
    this.saving = pageId || "clear";
    this.error = "";
    if (pageId) this.render();
    try {
      NotionSettings.status = await apiFetch("/integrations/notion/reports-page", {
        method: "PUT",
        body: JSON.stringify({ page_id: pageId }),
      });
      this.saving = "";
      NotionSettings.render();
      this.close();
      showToast(pageId ? "Loss reports page saved" : "Loss reports page cleared");
    } catch (error) {
      this.saving = "";
      if (pageId) {
        this.error = error.message;
        this.render();
      } else lossError(error);
    }
  },

  init() {
    const onClick = (event) => {
      const button = event.target.closest("[data-reports-page]");
      if (!button) return;
      const { reportsPage: action, id } = button.dataset;
      if (action === "open") this.open();
      if (action === "close") this.close();
      if (action === "clear") this.save(null);
      if (action === "more") this.search(true);
      if (action === "pick") this.save(id);
    };
    $("#notionSettingsCard")?.addEventListener("click", onClick);
    $("#reportsPageModal")?.addEventListener("click", onClick);
    $("#reportsPageSearch")?.addEventListener("input", () => {
      window.clearTimeout(this.timer);
      this.timer = window.setTimeout(() => this.search(false), 350);
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") this.close();
    });
  },
};

document.addEventListener("DOMContentLoaded", () => {
  Insights.init();
  LossReportView.init();
  LeadLoss.init();
  ReportsPagePicker.init();
});
