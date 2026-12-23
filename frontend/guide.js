/* Guide: an interactive getting-started checklist.
   Each step's "done" state comes from your real data, so the guide always shows
   where you are and what to do next. Buttons take you straight to the right place. */

const GUIDE_SENT_STATUSES = ["sent", "delivered", "opened", "clicked", "replied"];

const GUIDE_STEPS = [
  {
    key: "campaign",
    title: "Create a campaign",
    summary: "Tell Proscout what you sell and who you sell to.",
    body: `A campaign holds your offer and your <b>Ideal Customer Profile (ICP)</b>: the industries, company sizes,
      regions and job titles you want to reach. Paste a few of your best customers' websites and Proscout writes
      the ICP for you, or answer a short form instead.`,
    action: { label: "New campaign", run: () => { setSection("campaigns"); window.setTimeout(() => Campaigns.openNewModal(), 0); } },
    done: (d) => d.campaigns > 0,
    doneText: (d) => `${plural(d.campaigns, "campaign")} created`,
  },
  {
    key: "lead",
    title: "Add a company to target",
    summary: "One company name or website is enough.",
    body: `Add a lead by name or website, or import a CSV. You don't need contact details: Proscout finds the
      decision maker during research. Leads can also come from approved buying signals (see Signals below).`,
    action: { label: "Add lead", run: () => { setSection("leads"); window.setTimeout(() => Leads.openAddModal(), 0); } },
    done: (d) => d.leads > 0,
    doneText: (d) => `${plural(d.leads, "lead")} added`,
  },
  {
    key: "research",
    title: "Research the company",
    summary: "Real facts about the company and the right person to contact.",
    body: `Open the lead and click <b>Research</b>. Proscout gathers company facts, a decision maker and recent
      news (hiring, funding, leadership changes) from Apollo, Prospeo, Clearbit and Tavily, then summarizes
      <b>only that evidence</b>. Anything inferred is labeled as inferred. Results are cached for 30 days, so
      researching the same company again costs nothing.`,
    tip: `Short on time? <b>Run pipeline</b> on a lead does research, persona and drafts in one click, and you can
      watch every step under Agents.`,
    action: { label: "Open leads", run: () => setSection("leads") },
    done: (d) => d.researched > 0,
    doneText: (d) => `${plural(d.researched, "lead")} researched`,
  },
  {
    key: "persona",
    title: "Understand the buyer",
    summary: "How this person likes to be written to, and what they care about.",
    body: `Click <b>Build Persona</b>. You get the contact's likely priorities, pain points and objections,
      email do's and don'ts, a good time to send, and a fit score out of 10.`,
    action: { label: "Open leads", run: () => setSection("leads") },
    done: (d) => d.personas > 0,
    doneText: (d) => `${plural(d.personas, "persona")} built`,
  },
  {
    key: "drafts",
    title: "Get three email drafts",
    summary: "Three versions, each with a different angle.",
    body: `Click <b>Write Message</b>. Proscout drafts three emails using the research, the persona and your
      campaign. It never invents numbers, customers or events: any statistic it can't back up is flagged so
      you can check it before sending.`,
    action: { label: "Open leads", run: () => setSection("leads") },
    done: (d) => d.drafts > 0,
    doneText: (d) => `${plural(d.drafts, "draft")} written`,
  },
  {
    key: "send",
    title: "Approve and send",
    summary: "Nothing is ever sent without you.",
    body: `Pick a version, edit it if you like, approve it, then click <b>Send</b>. Before sending, Proscout checks
      that the campaign isn't paused, the contact hasn't unsubscribed, they weren't emailed in the last 7 days,
      and you're under your daily limit. Every email includes an unsubscribe link.`,
    status: (d) => guideEmailStatus(d.email),
    action: { label: "Open messages", run: () => setSection("messages") },
    done: (d) => d.sent > 0,
    doneText: (d) => `${plural(d.sent, "email")} sent`,
  },
  {
    key: "followups",
    title: "Follow up and track replies",
    summary: "Follow-ups are drafted for you; you still approve each one.",
    body: `After the first email, follow-ups are drafted on a schedule and wait in <b>Messages</b> for your approval.
      Opens, clicks and bounces are tracked automatically. When someone replies, books a meeting or says no,
      record it on the lead and the follow-ups stop.`,
    action: { label: "Open messages", run: () => setSection("messages") },
    done: (d) => d.followups > 0,
    doneText: (d) => `${plural(d.followups, "follow-up")} drafted`,
  },
  {
    key: "signals",
    title: "Find companies ready to buy",
    summary: "Let Proscout spot buying signals for you.",
    body: `The Signal Watcher searches recent news for companies matching your ICP that are hiring, raising money
      or changing leadership. Every signal links to its source and quotes it word for word. Approve a signal to
      add the company as a lead and start research automatically. Scan from a campaign, or turn on automatic
      scans in its signal settings.`,
    action: { label: "Open signals", run: () => setSection("signals") },
    done: (d) => d.signals > 0,
    doneText: (d) => `${plural(d.signals, "signal")} found`,
  },
  {
    key: "learn",
    title: "Learn from lost deals",
    summary: "Find out why deals were lost, with evidence.",
    body: `Mark a lead <b>Not interested</b> (or it unsubscribes) and the Lost Deal Analyzer explains why, citing what
      Proscout recorded: emails, opens, replies and your notes. Reasons the data doesn't support are thrown out.
      <b>Insights</b> shows the patterns across all your lost deals.`,
    action: { label: "Open insights", run: () => setSection("insights") },
    done: (d) => d.losses > 0,
    doneText: (d) => `${plural(d.losses, "loss report")}`,
  },
];

const GUIDE_EXTRAS = [
  { key: "slack", title: "Slack alerts", text: "Get notified when an email is sent, a follow-up is ready or someone replies.", settings: "integrations" },
  { key: "hubspot", title: "HubSpot", text: "Log leads, emails and outcomes to your CRM automatically.", settings: "integrations" },
  { key: "notion", title: "Notion playbooks", text: "Give the writer your sales playbook, and save loss reports to Notion.", settings: "integrations" },
  { key: "whatsapp", title: "WhatsApp", text: "Talk to leads who opted in, with suggested replies. Never sent without you.", settings: "integrations" },
  { key: "agents", title: "Agents", text: "Watch each pipeline run step by step and see what every agent did.", section: "agents" },
  { key: "analytics", title: "Analytics", text: "Activity, reply rates, your funnel and data-credit usage.", section: "analytics" },
  { key: "evaluation", title: "Evaluation", text: "Test the writer's quality and accuracy before you trust it with real leads.", section: "evaluation" },
  { key: "developers", title: "API and webhooks", text: "Let other apps add leads and read drafts. They can never send.", settings: "developers" },
];

const GUIDE_FAQ = [
  ["Will Proscout ever send something without me?",
    "No. Every email, follow-up and WhatsApp message waits for you to approve it and click Send. Follow-ups are drafted on a schedule but never sent automatically, and outside apps using the API cannot send anything."],
  ["What is test mode?",
    "Test mode is the default. Every email goes to your own test inbox (TEST_EMAIL_RECIPIENT) instead of the lead, so you can try everything safely. Live mode needs a sending domain you own, verified in Resend, plus your physical address for the email footer."],
  ["What do I need to get started?",
    "An AI provider (an OpenRouter, OpenAI or Gemini key, or Ollama running locally), research keys (Apollo, Prospeo, Tavily) and a Resend key for email. Slack, HubSpot, Notion and WhatsApp are optional; connect them in Settings, then Integrations."],
  ["Does it make things up?",
    "It is built not to. Research is summarized only from what the data providers returned, inferred details are labeled, signals must quote their source word for word, and any number in a draft that the research doesn't support is flagged for you."],
  ["How does memory work?",
    "Research and personas are cached for 30 days so you don't pay twice for the same company. Every email, reply and note is saved and searchable by meaning (Pinecone, or Qdrant on your machine), so later drafts remember what was already said."],
  ["What does it cost?",
    "Proscout itself is free and open source. You pay the AI and data providers directly, at their prices. Analytics shows how many credits you've used."],
];

function guideEmailStatus(email) {
  if (!email) return "";
  if (!email.configured) {
    return `<div class="guide-status is-warn">Email isn't set up yet: add <code>RESEND_API_KEY</code> to <code>.env</code> and restart.</div>`;
  }
  const where = email.mode === "live"
    ? "<b>Live mode</b>: emails go to the real lead."
    : `<b>Test mode</b>: every email goes to ${email.test_recipient ? escapeHtml(email.test_recipient) : "your test inbox"}, not the lead.`;
  return `<div class="guide-status ${email.mode === "live" ? "is-live" : ""}">${where} Sent today: ${email.sent_today} of ${email.daily_limit}.</div>`;
}

const GuidePage = {
  data: null,
  open: null,
  loading: false,

  async load() {
    const root = $("#guideRoot");
    if (!root || this.loading) return;
    this.loading = true;
    if (!this.data) root.innerHTML = `<div class="guide-loading">Checking your progress…</div>`;
    try {
      this.data = await this.fetchProgress();
    } catch {
      this.data = this.data || this.empty();
    } finally {
      this.loading = false;
    }
    this.render();
  },

  empty() {
    return { campaigns: 0, leads: 0, researched: 0, personas: 0, drafts: 0, sent: 0, followups: 0, signals: 0, losses: 0, email: null, connected: {}, apiKeys: 0 };
  },

  async fetchProgress() {
    const safe = (promise) => promise.catch(() => null);
    // Campaigns first: it also creates your user record on a brand-new account.
    const campaigns = await safe(apiFetch("/campaigns"));
    const [leads, messages, email, signals, losses, slack, hubspot, notion, whatsapp, dev] = await Promise.all([
      safe(apiFetch("/leads?limit=200")),
      safe(apiFetch("/messages?limit=500")),
      safe(apiFetch("/email/status")),
      safe(apiFetch("/signals?limit=1")),
      safe(apiFetch("/loss-reports?limit=1")),
      safe(apiFetch("/integrations/slack")),
      safe(apiFetch("/integrations/hubspot")),
      safe(apiFetch("/integrations/notion")),
      safe(apiFetch("/integrations/whatsapp")),
      safe(apiFetch("/developer/overview")),
    ]);
    const leadItems = leads?.items || [];
    const msgItems = (messages?.items || []).filter((m) => m.direction !== "inbound");
    return {
      campaigns: Array.isArray(campaigns) ? campaigns.length : 0,
      leads: leads?.total ?? leadItems.length,
      researched: leadItems.filter((l) => l.has_profile).length,
      personas: leadItems.filter((l) => l.has_persona).length,
      drafts: msgItems.filter((m) => m.channel === "email" && (m.step || 0) === 0).length,
      sent: msgItems.filter((m) => m.sent_at || GUIDE_SENT_STATUSES.includes(m.status)).length,
      followups: msgItems.filter((m) => (m.step || 0) > 0).length,
      signals: signals?.total ?? 0,
      losses: losses?.total ?? 0,
      email,
      connected: {
        slack: !!slack?.connected,
        hubspot: !!hubspot?.connected,
        notion: !!notion?.connected,
        whatsapp: !!whatsapp?.connected,
        developers: (dev?.key_count || 0) > 0,
      },
    };
  },

  render() {
    const root = $("#guideRoot");
    if (!root) return;
    const d = this.data || this.empty();
    const states = GUIDE_STEPS.map((step) => !!step.done(d));
    const doneCount = states.filter(Boolean).length;
    const nextIndex = states.indexOf(false);
    if (this.open === null) this.open = nextIndex === -1 ? null : GUIDE_STEPS[nextIndex].key;
    const pct = Math.round((doneCount / GUIDE_STEPS.length) * 100);
    const next = nextIndex === -1 ? null : GUIDE_STEPS[nextIndex];

    root.innerHTML = `
      <article class="guide-hero">
        <div class="guide-hero-text">
          <h3>${doneCount === GUIDE_STEPS.length ? "You've tried everything. Nice work." : doneCount === 0 ? "Welcome to Proscout" : "Keep going"}</h3>
          <p>${next
            ? `Up next: <b>${escapeHtml(next.title)}</b>. ${escapeHtml(next.summary)}`
            : "Every step is done. Explore the extras below, or start another campaign."}</p>
          ${next ? `<button class="btn-filled" type="button" data-guide-action="${next.key}">${escapeHtml(next.action.label)}</button>` : ""}
        </div>
        <div class="guide-progress" role="img" aria-label="${doneCount} of ${GUIDE_STEPS.length} steps done">
          <div class="guide-progress-num">${doneCount}<span>/${GUIDE_STEPS.length}</span></div>
          <div class="guide-progress-bar"><i style="width:${pct}%"></i></div>
          <div class="guide-progress-label">steps done</div>
        </div>
      </article>

      <div class="guide-head-row">
        <h3 class="guide-group-title">Your first outreach, step by step</h3>
        <button class="link-button" type="button" id="guideRefresh">Refresh progress</button>
      </div>
      <ol class="guide-list">
        ${GUIDE_STEPS.map((step, i) => this.stepHtml(step, i, states[i], i === nextIndex, d)).join("")}
      </ol>

      <h3 class="guide-group-title">Go further</h3>
      <div class="guide-extras">
        ${GUIDE_EXTRAS.map((x) => this.extraHtml(x, d)).join("")}
      </div>

      <h3 class="guide-group-title">Questions</h3>
      <div class="guide-faq">
        ${GUIDE_FAQ.map(([q, a]) => `<details class="guide-faq-item"><summary>${escapeHtml(q)}</summary><p>${escapeHtml(a)}</p></details>`).join("")}
      </div>`;
    this.wire(root);
  },

  stepHtml(step, i, done, isNext, d) {
    const open = this.open === step.key;
    const chip = done
      ? `<span class="guide-chip is-done">${escapeHtml(step.doneText(d))}</span>`
      : isNext ? `<span class="guide-chip is-next">Up next</span>` : "";
    return `
      <li class="guide-item ${done ? "is-done" : ""} ${isNext ? "is-next" : ""} ${open ? "is-open" : ""}">
        <button class="guide-item-head" type="button" data-guide-toggle="${step.key}" aria-expanded="${open}">
          <span class="guide-dot" aria-hidden="true">${done ? "&#10003;" : i + 1}</span>
          <span class="guide-item-title">
            <b>${escapeHtml(step.title)}</b>
            <small>${escapeHtml(step.summary)}</small>
          </span>
          ${chip}
          <span class="guide-caret" aria-hidden="true"></span>
        </button>
        <div class="guide-item-body" ${open ? "" : "hidden"}>
          <p>${step.body}</p>
          ${step.status ? step.status(d) : ""}
          ${step.tip ? `<div class="guide-tip">${step.tip}</div>` : ""}
          <div class="guide-item-actions">
            <button class="${done ? "btn-ghost" : "btn-filled"}" type="button" data-guide-action="${step.key}">${escapeHtml(step.action.label)}</button>
            ${done ? `<span class="guide-faint">Done. You can come back any time.</span>` : ""}
          </div>
        </div>
      </li>`;
  },

  extraHtml(x, d) {
    const connectable = x.settings === "integrations";
    const on = d.connected?.[x.key];
    const chip = connectable || x.key === "developers"
      ? `<span class="guide-chip ${on ? "is-done" : ""}">${on ? (x.key === "developers" ? "Key created" : "Connected") : (x.key === "developers" ? "No keys yet" : "Not connected")}</span>`
      : "";
    const label = connectable ? (on ? "Manage" : "Connect") : "Open";
    return `
      <article class="guide-extra">
        <div class="guide-extra-top"><b>${escapeHtml(x.title)}</b>${chip}</div>
        <p>${escapeHtml(x.text)}</p>
        <button class="btn-ghost" type="button" data-guide-extra="${x.key}">${label}</button>
      </article>`;
  },

  wire(root) {
    root.querySelectorAll("[data-guide-toggle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.guideToggle;
        this.open = this.open === key ? "" : key;
        this.render();
      });
    });
    root.querySelectorAll("[data-guide-action]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const step = GUIDE_STEPS.find((s) => s.key === btn.dataset.guideAction);
        step?.action.run();
      });
    });
    root.querySelectorAll("[data-guide-extra]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const extra = GUIDE_EXTRAS.find((x) => x.key === btn.dataset.guideExtra);
        if (!extra) return;
        if (extra.section) return setSection(extra.section);
        setSection("settings");
        $(`.settings-link[data-settings-panel='${extra.settings}']`)?.click();
      });
    });
    $("#guideRefresh")?.addEventListener("click", () => this.load());
  },
};
