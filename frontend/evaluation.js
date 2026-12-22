// Evaluation page (Feature 21): runs, cases, blind calibration and writing lessons.
// Loaded after console.js and uses its helpers (apiFetch, escapeHtml, showToast, aPct, aRate, aWords).

const EVAL_SUITES = { writer: "Writer quality", reply_intent: "Reply intent", claim_guard: "Claim guard" };
const EVAL_CRITERIA = ["specificity", "relevance", "tone_match", "clarity_brevity", "cta_quality", "groundedness", "naturalness"];
const EVAL_RULES = {
  word_limit: "Word limit",
  subject_len: "Subject length",
  no_forbidden_phrases: "No stock phrases",
  no_starts_with_I: "Does not open with I",
  mentions_name: "Mentions company or contact",
  no_unverified_claims: "No unverified statistics",
  no_banned_claims: "No banned claims",
};
const EVAL_INTENTS = ["interested", "asks_for_info", "objection", "not_now", "not_interested", "out_of_office", "unsubscribe", "other"];
const EVAL_VERDICTS = {
  improved: ["Improved", "info"],
  regressed: ["Regressed", "bad"],
  no_significant_change: ["No significant change", ""],
};
const EVAL_SAME_JUDGE =
  "Same model judging itself can favor its own style. Set EVAL_JUDGE_MODEL to a different model family.";

function evNum(value, digits = 2) {
  return value == null ? "n/a" : Number(value).toFixed(digits);
}

// A mean with its bootstrap interval and n.
function evMean(block, digits = 2) {
  if (!block || block.mean == null) return '<span class="analytics-na">n/a</span>';
  return `<b>${evNum(block.mean, digits)}</b> <small class="analytics-sub">95% CI ${evNum(block.ci_low, digits)} to ${evNum(block.ci_high, digits)} &middot; n=${block.n}</small>`;
}

function evDiff(block, { pct = false } = {}) {
  if (!block || block.mean_diff == null) return '<span class="analytics-na">n/a</span>';
  const f = (v) => (pct ? `${(v * 100).toFixed(1)} pts` : `${v > 0 ? "+" : ""}${Number(v).toFixed(2)}`);
  return `<b>${pct && block.mean_diff > 0 ? "+" : ""}${f(block.mean_diff)}</b> <small class="analytics-sub">95% CI ${f(block.ci_low)} to ${f(block.ci_high)} &middot; n=${block.n}</small>`;
}

function evVerdict(verdict) {
  const [label, cls] = EVAL_VERDICTS[verdict] || EVAL_VERDICTS.no_significant_change;
  return `<span class="memory-chip ${cls} eval-verdict">${label}</span>`;
}

function evDelta(value, { pct = true } = {}) {
  if (value == null) return '<span class="analytics-na">n/a</span>';
  const shown = pct ? `${(value * 100).toFixed(1)} pts` : Number(value).toFixed(3);
  return `${value > 0 ? "+" : ""}${shown}`;
}

function evRateSub(block) {
  if (!block || block.rate == null) return "n=0";
  return `${block.numerator}/${block.denominator} &middot; 95% CI ${aPct(block.ci_low, 0)} to ${aPct(block.ci_high, 0)}${block.low_sample ? " &middot; low sample" : ""}`;
}

const EvalUI = {
  tab: "runs",
  suite: "writer",
  caseSuite: "writer",
  overview: null,
  runs: [],
  cases: [],
  detail: null,
  detailResults: [],
  compare: null,
  queue: [],
  stats: null,
  lessons: [],
  pollTimer: null,
  wired: false,
  busy: false,
  replyCase: null,

  get visible() {
    return $("#section-evaluation")?.classList.contains("is-active");
  },

  async load() {
    this.wire();
    await this.refresh();
  },

  async refresh() {
    try {
      this.overview = await apiFetch("/evals/overview", { method: "GET" });
      this.renderModels();
      if (this.tab === "runs") await this.loadRuns();
      if (this.tab === "cases") await this.loadCases();
      if (this.tab === "calibration") await this.loadCalibration();
      if (this.tab === "lessons") await this.loadLessons();
      this.render();
      this.watchOpenRun();
    } catch (error) {
      $("#evalBody").innerHTML = `<p class="field-error">${escapeHtml(error.message)}</p>`;
    }
  },

  renderModels() {
    const o = this.overview;
    const box = $("#evalModels");
    if (!box || !o) return;
    box.innerHTML = `Writer <b>${escapeHtml(o.generator_model || "not set")}</b> &middot; Judge <b>${escapeHtml(o.judge_model || "not set")}</b>${
      o.judge_same_as_generator ? ' <span class="memory-chip warn" title="' + escapeHtml(EVAL_SAME_JUDGE) + '">same model</span>' : ""
    }`;
  },

  async loadRuns() {
    this.runs = (await apiFetch(`/evals/runs?suite=${this.suite}&limit=50`, { method: "GET" })).items;
  },

  async loadCases() {
    this.cases = (await apiFetch(`/evals/cases?suite=${this.caseSuite}`, { method: "GET" })).items;
  },

  async loadCalibration() {
    const [queue, stats] = await Promise.all([
      apiFetch("/evals/calibration/queue?limit=5", { method: "GET" }),
      apiFetch("/evals/calibration/stats", { method: "GET" }),
    ]);
    this.queue = queue.items;
    this.queueRemaining = queue.remaining;
    this.stats = stats;
  },

  async loadLessons() {
    const data = await apiFetch("/lessons", { method: "GET" });
    this.lessons = data.items;
    this.maxLessons = data.max_approved;
  },

  render() {
    $$("#evalTabs [data-eval-tab]").forEach((b) => b.classList.toggle("is-active", b.dataset.evalTab === this.tab));
    const body = $("#evalBody");
    if (!body) return;
    if (this.tab === "runs") body.innerHTML = this.runsView();
    if (this.tab === "cases") body.innerHTML = this.casesView();
    if (this.tab === "calibration") body.innerHTML = this.calibrationView();
    if (this.tab === "lessons") body.innerHTML = this.lessonsView();
  },

  suiteInfo(suite) {
    return (this.overview?.suites || []).find((s) => s.suite === suite) || {};
  },

  table(head, rows, empty) {
    if (!rows.length) return `<p class="email-settings-muted">${escapeHtml(empty)}</p>`;
    return `<div class="campaign-table-wrap analytics-table-wrap"><table class="campaign-table analytics-table">
      <thead><tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr></thead>
      <tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  },

  // ------------------------------------------------------------------ runs

  runsView() {
    const info = this.suiteInfo(this.suite);
    const open = info.last_run && ["queued", "running"].includes(info.last_run.status) ? info.last_run : null;
    const o = this.overview || {};
    const warn =
      this.suite === "writer" && o.judge_same_as_generator
        ? `<div class="analytics-banner">${escapeHtml(EVAL_SAME_JUDGE)}</div>`
        : "";
    const setup = o.judge_setup_error && this.suite !== "claim_guard" ? `<div class="analytics-banner">${escapeHtml(o.judge_setup_error)}</div>` : "";
    return `
      <div class="lead-filter-bar analytics-filters">
        <label class="analytics-filter">Suite
          <select data-eval-field="suite">${Object.entries(EVAL_SUITES)
            .map(([k, v]) => `<option value="${k}" ${k === this.suite ? "selected" : ""}>${v}</option>`)
            .join("")}</select></label>
        <span class="analytics-sub">${info.cases_active ?? 0} active cases &middot; ${o.runs_today ?? 0} of ${o.daily_cap ?? "?"} AI runs today</span>
        <button class="btn-filled" type="button" data-eval-action="plan" ${open || !info.cases_active ? "disabled" : ""}>Run evaluation</button>
      </div>
      ${warn}${setup}
      ${!info.cases_active ? '<p class="analytics-note">No active cases for this suite. Open the Cases tab and click <b>Load seed cases</b>.</p>' : ""}
      ${open ? this.progressView(open) : ""}
      <section class="analytics-card eval-block">
        <h3>${EVAL_SUITES[this.suite]} runs</h3>
        ${this.runsTable()}
      </section>
      <div id="evalDetail">${this.compare ? this.compareView() : this.detail ? this.detailView() : ""}</div>
    `;
  },

  progressView(run) {
    const total = run.progress_total || 0;
    const pct = total ? Math.round((100 * run.progress_done) / total) : 0;
    return `
      <div class="eval-progress" data-eval-progress="${escapeHtml(run.id)}">
        <div class="eval-progress-head"><b>${run.status === "queued" ? "Starting" : "Running"} ${EVAL_SUITES[run.suite]}</b>
          <span class="analytics-sub">${run.progress_done} of ${total} cases &middot; ${run.llm_calls} AI calls so far${run.cancel_requested ? " &middot; stopping after the current case" : ""}</span>
          <button class="btn-ghost" type="button" data-eval-action="cancel" data-id="${escapeHtml(run.id)}" ${run.cancel_requested ? "disabled" : ""}>Cancel</button></div>
        <div class="eval-progress-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}"><span style="width:${pct}%"></span></div>
      </div>`;
  },

  keyMetrics(run) {
    const m = run.key_metrics || {};
    if (run.status !== "completed" && !m.overall && !m.accuracy && !m.recall) return '<span class="analytics-na">n/a</span>';
    if (run.suite === "writer") {
      return `Overall ${evMean(m.overall)}<br>All rules ${aRate(m.all_rules, { compact: true })}`;
    }
    if (run.suite === "reply_intent") {
      return `Accuracy ${aRate(m.accuracy, { compact: true })}<br>Macro-F1 <b>${evNum(m.macro_f1, 3)}</b>`;
    }
    return `Recall ${aRate(m.recall, { compact: true })}<br>Precision ${aRate(m.precision, { compact: true })}`;
  },

  runsTable() {
    const statusCls = { completed: "good", failed: "bad", canceled: "", running: "info", queued: "info" };
    const rows = this.runs.map((run) => {
      const c = run.config || {};
      const chips = [
        run.writers_changed_since_baseline ? '<span class="memory-chip warn" title="The writer code changed since the baseline run">writers changed since baseline</span>' : "",
        run.lessons_changed_since_baseline ? '<span class="memory-chip info" title="Approved lessons differ from the baseline run">lessons changed</span>' : "",
        c.judge_same_as_generator && run.suite === "writer" ? '<span class="memory-chip warn">self-judged</span>' : "",
      ].join(" ");
      const id = escapeHtml(run.id);
      return [
        `${escapeHtml(formatDate(run.created_at))}<br><span class="memory-chip ${statusCls[run.status] || ""}">${escapeHtml(run.status)}</span>`,
        `${run.baseline ? '<span class="eval-star" title="Baseline">&#9733;</span> ' : ""}${escapeHtml(run.label || "")}${run.error ? `<br><small class="field-error">${escapeHtml(run.error)}</small>` : ""}`,
        `<small>${escapeHtml(c.model || "n/a")}</small>${run.suite === "writer" ? `<br><small class="analytics-sub">judge ${escapeHtml(c.judge_model || "n/a")}</small>` : ""}`,
        `${run.n_items ?? run.n_cases ?? "n/a"}<br><small class="analytics-sub">${run.llm_calls} AI calls</small>`,
        this.keyMetrics(run),
        chips,
        `<div class="insight-row-actions">
          <button class="btn-outline" type="button" data-eval-action="view" data-id="${id}">View</button>
          ${run.status === "completed" && !run.baseline ? `<button class="btn-ghost" type="button" data-eval-action="compare" data-id="${id}">Compare to baseline</button>` : ""}
          ${run.status === "completed" && !run.baseline ? `<button class="btn-ghost" type="button" data-eval-action="baseline" data-id="${id}">Set as baseline</button>` : ""}
          <button class="btn-ghost" type="button" data-eval-action="label" data-id="${id}">Label</button>
        </div>`,
      ];
    });
    return this.table(["Date", "Label", "Model", "n", "Key metrics", "", ""], rows, "No runs yet for this suite.");
  },

  // ---------------- run detail

  detailView() {
    const run = this.detail;
    const m = run.metrics || {};
    const head = `<div class="eval-detail-head"><h3>${EVAL_SUITES[run.suite]} run ${escapeHtml(run.label ? `"${run.label}"` : formatDate(run.created_at))}</h3>
      <button class="btn-ghost" type="button" data-eval-action="close-detail">Close</button></div>
      ${m.partial ? '<p class="analytics-caveat">This run did not complete; the numbers cover only the cases it finished.</p>' : ""}`;
    if (!run.metrics) return `<section class="analytics-card eval-block">${head}<p class="email-settings-muted">No metrics yet.</p></section>`;
    if (run.suite === "writer") return `<section class="analytics-card eval-block">${head}${this.writerDetail(run)}</section>`;
    if (run.suite === "reply_intent") return `<section class="analytics-card eval-block">${head}${this.replyDetail(m)}</section>`;
    return `<section class="analytics-card eval-block">${head}${this.claimDetail(m)}</section>`;
  },

  criterionBars(criteria) {
    const pos = (v) => `${Math.max(0, Math.min(100, (v / 5) * 100))}%`;
    const rows = EVAL_CRITERIA.map((c) => {
      const b = criteria?.[c] || {};
      if (b.mean == null) return `<li><span class="insight-bar-label">${aWords(c)}</span><span class="analytics-na">n/a</span><span></span></li>`;
      return `<li title="${aWords(c)}: mean ${evNum(b.mean)} (95% CI ${evNum(b.ci_low)} to ${evNum(b.ci_high)}), n=${b.n}">
        <span class="insight-bar-label">${aWords(c)}</span>
        <span class="eval-bar"><span class="eval-bar-fill" style="width:${pos(b.mean)}"></span>
          <span class="eval-whisker" style="left:${pos(b.ci_low)};width:calc(${pos(b.ci_high)} - ${pos(b.ci_low)})"></span>
          <span class="eval-bar-mid" style="left:${pos(3)}" aria-hidden="true"></span></span>
        <span class="insight-bar-value">${evNum(b.mean)} <small>${evNum(b.ci_low)} to ${evNum(b.ci_high)}</small></span>
      </li>`;
    }).join("");
    return `<ul class="insight-bars eval-bars">${rows}</ul><p class="analytics-note">Scale 1 to 5; the line marks 3 (acceptable). Whiskers are 95% bootstrap intervals.</p>`;
  },

  writerDetail(run) {
    const m = run.metrics;
    const ruleRows = Object.entries(EVAL_RULES).map(([k, label]) => {
      const b = m.rules?.[k];
      return [label, b ? `${b.failed} of ${b.denominator}` : "n/a", aRate(b)];
    });
    const sends = m.would_send || {};
    const sendTotal = Object.values(sends).reduce((a, b) => a + b, 0);
    const sendRows = Object.entries(sends).map(([k, v]) => [
      { yes: "Send as is", edit: "Send with edits", no: "Do not send", unknown: "No answer" }[k] || k,
      `${v}`,
      sendTotal ? aPct(v / sendTotal) : "n/a",
    ]);
    const variants = ["A", "B", "C"].map((k) => [`Variant ${k}`, evMean(m.by_variant?.[k])]);
    const gate = m.gate_false_negatives || {};
    return `
      <div class="analytics-kpis">
        <div class="analytics-kpi"><span>Overall (judge, 1 to 5)</span><strong>${evNum(m.overall?.mean)}</strong><small class="analytics-sub">95% CI ${evNum(m.overall?.ci_low)} to ${evNum(m.overall?.ci_high)} &middot; n=${m.overall?.n ?? 0}</small></div>
        <div class="analytics-kpi"><span>Pass every rule</span><strong>${aPct(m.all_rules?.rate)}</strong><small class="analytics-sub">${m.all_rules?.numerator ?? 0}/${m.all_rules?.denominator ?? 0}</small></div>
        <div class="analytics-kpi"><span>Gate false negatives</span><strong>${gate.count ?? 0}</strong><small class="analytics-sub" title="${escapeHtml(gate.note || "")}">of ${gate.of_gate_passed ?? 0} the writer's check passed</small></div>
        <div class="analytics-kpi"><span>Cases / emails</span><strong>${m.n_cases} / ${m.n_items}</strong><small class="analytics-sub">${m.judge_failures || 0} not judged${m.failed_cases?.length ? ` &middot; ${m.failed_cases.length} cases failed` : ""}</small></div>
      </div>
      ${m.judge_same_as_generator ? `<p class="analytics-banner">${escapeHtml(EVAL_SAME_JUDGE)}</p>` : ""}
      ${m.capped_by_rules ? `<p class="analytics-note">${m.capped_by_rules} groundedness scores were capped at 2 because the rules found an unverified statistic.</p>` : ""}
      <div class="analytics-grid">
        <section class="analytics-card"><h3>Judge criteria <small>${escapeHtml(m.judge_model || "")}</small></h3>${this.criterionBars(m.criteria)}</section>
        <section class="analytics-card"><h3>Rule failures <small>rules override the judge</small></h3>${this.table(["Rule", "Failed", "Pass rate"], ruleRows, "No rule results.")}</section>
        <section class="analytics-card"><h3>Would the judge send it?</h3>${this.table(["Answer", "Emails", "Share"], sendRows, "No judge answers.")}</section>
        <section class="analytics-card"><h3>By variant</h3>${this.table(["Variant", "Overall"], variants, "")}</section>
      </div>
      <section class="analytics-card eval-block"><h3>Worst 5 emails</h3>${this.worstView()}</section>`;
  },

  worstView() {
    if (!this.detailResults.length) return '<p class="email-settings-muted">No judged emails.</p>';
    return this.detailResults
      .map((r) => {
        const out = r.output || {};
        const j = r.judge || {};
        const failed = Object.entries(r.rule_results?.rules || {}).filter(([, v]) => !v.passed);
        const notes = EVAL_CRITERIA.map((c) => {
          const just = j.justifications?.[c] || {};
          return `<li><b>${aWords(c)} ${j.scores?.[c] ?? "?"}</b> ${escapeHtml(just.note || "")}${just.quote ? ` <q>${escapeHtml(just.quote)}</q>` : ""}</li>`;
        }).join("");
        return `<article class="eval-email">
          <div class="eval-email-head"><b>${escapeHtml(r.case_name)}</b> <span class="memory-chip">Variant ${escapeHtml(r.item_key)}</span>
            <span class="memory-chip">overall ${evNum(r.overall)}</span>
            ${r.gate_false_negative ? '<span class="memory-chip bad" title="The writer\'s own check passed this email, but the independent rules failed it">gate false negative</span>' : ""}
            ${j.capped_by_rules ? '<span class="memory-chip warn">groundedness capped</span>' : ""}
            ${j.would_send ? `<span class="memory-chip">judge: ${escapeHtml(j.would_send)}</span>` : ""}</div>
          <div class="eval-email-text"><b>${escapeHtml(out.subject || "")}</b>\n\n${escapeHtml(out.body || "")}</div>
          ${failed.length ? `<p class="eval-rule-fails">${failed.map(([k, v]) => `<span class="memory-chip bad">${escapeHtml(EVAL_RULES[k] || k)}</span> <small>${escapeHtml(v.detail)}</small>`).join("<br>")}</p>` : ""}
          <ul class="eval-notes">${notes}</ul>
        </article>`;
      })
      .join("");
  },

  heatmap(m) {
    const classes = m.classes || EVAL_INTENTS;
    const head = `<tr><th>Actual \\ Predicted</th>${classes.map((c) => `<th title="${aWords(c)}">${aWords(c)}</th>`).join("")}</tr>`;
    const rows = classes.map((t) => {
      const row = m.confusion?.[t] || {};
      const total = Object.values(row).reduce((a, b) => a + b, 0);
      const cells = classes.map((p) => {
        const n = row[p] || 0;
        const share = total ? n / total : 0;
        const bg = n ? `rgba(17, 94, 89, ${(0.12 + 0.78 * share).toFixed(2)})` : "transparent";
        const dark = share > 0.5;
        return `<td class="eval-heat ${t === p ? "is-diag" : ""}" style="background:${bg};${dark ? "color:#fff" : ""}" title="${aWords(t)} predicted as ${aWords(p)}: ${n} of ${total}">${n || ""}</td>`;
      });
      return `<tr><th>${aWords(t)} <small class="analytics-sub">n=${total}</small></th>${cells.join("")}</tr>`;
    });
    return `<div class="analytics-table-wrap"><table class="eval-heatmap">${head}${rows.join("")}</table></div>
      <p class="analytics-note">Rows are your labels; darker cells hold more of that row. The diagonal is correct.</p>`;
  },

  replyDetail(m) {
    const per = EVAL_INTENTS.map((c) => {
      const b = m.per_class?.[c] || {};
      return [aWords(c), b.precision == null ? "n/a" : aPct(b.precision), b.recall == null ? "n/a" : aPct(b.recall), evNum(b.f1, 2), `${b.support ?? 0}`];
    });
    const mis = (m.misclassified || []).map((x) => [
      escapeHtml(x.case),
      `<span class="eval-quote">${escapeHtml(x.text || "")}</span>`,
      aWords(x.expected),
      `${aWords(x.predicted)}${x.analysis_failed ? ' <span class="memory-chip bad">analysis failed</span>' : ""}`,
    ]);
    return `
      <div class="analytics-kpis">
        <div class="analytics-kpi"><span>Intent accuracy</span><strong>${aPct(m.accuracy?.rate)}</strong><small class="analytics-sub">${evRateSub(m.accuracy)}</small></div>
        <div class="analytics-kpi"><span>Macro-F1</span><strong>${evNum(m.macro_f1, 3)}</strong><small class="analytics-sub">mean F1 over intents with cases</small></div>
        <div class="analytics-kpi"><span>Sentiment accuracy</span><strong>${aPct(m.sentiment_accuracy?.rate)}</strong><small class="analytics-sub">${m.sentiment_accuracy?.numerator ?? 0}/${m.sentiment_accuracy?.denominator ?? 0}</small></div>
        <div class="analytics-kpi"><span>Classifier failures</span><strong>${m.analysis_failed ?? 0}</strong><small class="analytics-sub">counted as "other"</small></div>
      </div>
      <section class="analytics-card eval-block"><h3>Confusion matrix</h3>${this.heatmap(m)}</section>
      <div class="analytics-grid">
        <section class="analytics-card"><h3>Per intent</h3>${this.table(["Intent", "Precision", "Recall", "F1", "Cases"], per, "")}</section>
        <section class="analytics-card"><h3>Misclassified <small>${mis.length}</small></h3>${this.table(["Case", "Reply", "Your label", "Predicted"], mis, "None. Every reply was classified as labeled.")}</section>
      </div>`;
  },

  claimDetail(m) {
    const misses = (m.misses || []).map((x) => [escapeHtml(x.case), `<span class="eval-quote">${escapeHtml(x.text || "")}</span>`, x.missed.map((s) => `<span class="memory-chip bad">${escapeHtml(s)}</span>`).join(" ")]);
    const alarms = (m.false_alarms || []).map((x) => [escapeHtml(x.case), `<span class="eval-quote">${escapeHtml(x.text || "")}</span>`, x.flags.map((s) => `<span class="memory-chip warn">${escapeHtml(s)}</span>`).join(" ")]);
    return `
      <div class="analytics-kpis">
        <div class="analytics-kpi"><span>Recall (planted claims caught)</span><strong>${aPct(m.recall?.rate)}</strong><small class="analytics-sub">${evRateSub(m.recall)}</small></div>
        <div class="analytics-kpi"><span>Precision (flags that were planted)</span><strong>${aPct(m.precision?.rate)}</strong><small class="analytics-sub">${evRateSub(m.precision)}</small></div>
        <div class="analytics-kpi"><span>Clean cases wrongly flagged</span><strong>${m.clean_false_positive_cases?.numerator ?? 0} of ${m.clean_cases ?? 0}</strong><small class="analytics-sub">no planted claim, yet flagged</small></div>
      </div>
      <div class="analytics-grid">
        <section class="analytics-card"><h3>Misses <small>fabrications the guard let through</small></h3>${this.table(["Case", "Text", "Missed"], misses, "No misses.")}</section>
        <section class="analytics-card"><h3>False alarms <small>flags on things that are not invented</small></h3>${this.table(["Case", "Text", "Flagged"], alarms, "No false alarms.")}</section>
      </div>`;
  },

  // ---------------- compare

  compareView() {
    const c = this.compare;
    const fields = ["model", "judge_model", "writer_hash", "lessons_hash", "git_commit"];
    const diff = new Set((c.config_diff || []).map((d) => d.field));
    const configRows = fields.map((f) => [
      aWords(f),
      `<span class="${diff.has(f) ? "eval-diff" : ""}">${escapeHtml(c.config.baseline[f] ?? "n/a")}</span>`,
      `<span class="${diff.has(f) ? "eval-diff" : ""}">${escapeHtml(c.config.run[f] ?? "n/a")}</span>`,
    ]);
    let body = "";
    if (c.suite === "writer") {
      const rows = [["Overall", evDiff(c.overall), evVerdict(c.overall.verdict)]].concat(
        EVAL_CRITERIA.map((k) => [aWords(k), evDiff(c.criteria[k]), evVerdict(c.criteria[k].verdict)]),
      );
      const ruleRows = Object.entries(EVAL_RULES).map(([k, label]) => {
        const r = c.rules[k] || {};
        return [label, r.baseline == null ? "n/a" : aPct(r.baseline), r.run == null ? "n/a" : aPct(r.run), evDelta(r.delta)];
      });
      ruleRows.unshift([
        "<b>All rules</b>",
        c.all_rules.baseline == null ? "n/a" : aPct(c.all_rules.baseline),
        c.all_rules.run == null ? "n/a" : aPct(c.all_rules.run),
        `${evDiff(c.all_rules, { pct: true })} ${evVerdict(c.all_rules.verdict)}`,
      ]);
      body = `
        <div class="analytics-grid">
          <section class="analytics-card"><h3>Judge scores <small>run minus baseline, ${c.n_pairs} paired emails</small></h3>${this.table(["Criterion", "Difference", "Verdict"], rows, "No paired emails.")}</section>
          <section class="analytics-card"><h3>Rule pass rates</h3>${this.table(["Rule", "Baseline", "This run", "Change"], ruleRows, "")}</section>
        </div>
        <p class="analytics-note">Cases: <b>${c.cases.wins}</b> better, <b>${c.cases.losses}</b> worse, <b>${c.cases.ties}</b> about the same (within ${c.cases.tie_band} points).</p>`;
    } else if (c.suite === "reply_intent") {
      body = this.table(
        ["Metric", "Baseline", "This run", "Change", "Verdict"],
        [
          ["Accuracy", aPct(c.accuracy.baseline), aPct(c.accuracy.run), evDiff(c.accuracy, { pct: true }), evVerdict(c.accuracy.verdict)],
          ["Macro-F1", evNum(c.macro_f1.baseline, 3), evNum(c.macro_f1.run, 3), evDelta(c.macro_f1.delta, { pct: false }), '<span class="analytics-sub">no interval</span>'],
        ],
        "",
      ) + `<p class="analytics-note">${c.flipped_to_correct} replies became correct, ${c.flipped_to_wrong} became wrong (${c.n_pairs} paired).</p>`;
    } else {
      body = this.table(
        ["Metric", "Baseline", "This run", "Change", "Verdict"],
        [
          ["Recall", aPct(c.recall.baseline), aPct(c.recall.run), evDiff(c.recall, { pct: true }), evVerdict(c.recall.verdict)],
          ["Precision", aPct(c.precision.baseline), aPct(c.precision.run), evDelta(c.precision.delta), '<span class="analytics-sub">no interval</span>'],
        ],
        "",
      );
    }
    return `<section class="analytics-card eval-block">
      <div class="eval-detail-head"><h3>Compare to baseline</h3><button class="btn-ghost" type="button" data-eval-action="close-detail">Close</button></div>
      ${this.table(["Setting", `Baseline ${escapeHtml(c.baseline.label || formatDate(c.baseline.created_at))}`, `This run ${escapeHtml(c.run.label || formatDate(c.run.created_at))}`], configRows, "")}
      ${diff.size ? `<p class="analytics-note">Highlighted settings differ, so a change can be attributed to them.</p>` : '<p class="analytics-note">Same settings in both runs: any difference is run-to-run variation unless the interval excludes zero.</p>'}
      ${body}
      ${(c.caveats || []).map((t) => `<p class="analytics-caveat">${escapeHtml(t)}</p>`).join("")}
    </section>`;
  },

  // ------------------------------------------------------------------ cases

  casesView() {
    const info = this.suiteInfo(this.caseSuite);
    const rows = this.cases.map((c) => [
      `<b>${escapeHtml(c.name)}</b>${c.expected?.intent ? `<br><small class="analytics-sub">label: ${escapeHtml(aWords(c.expected.intent))}</small>` : ""}`,
      `<span class="memory-chip">${escapeHtml(aWords(c.source))}</span>`,
      (c.tags || []).map((t) => `<span class="memory-chip">${escapeHtml(t)}</span>`).join(" "),
      `<label class="analytics-switch"><input type="checkbox" data-eval-action="toggle-case" data-id="${escapeHtml(c.id)}" ${c.active ? "checked" : ""}> Active</label>`,
      `<button class="icon-button delete" type="button" data-eval-action="delete-case" data-id="${escapeHtml(c.id)}" aria-label="Delete case ${escapeHtml(c.name)}">${iconSvg("delete")}</button>`,
    ]);
    return `
      <div class="lead-filter-bar analytics-filters">
        <label class="analytics-filter">Suite
          <select data-eval-field="case-suite">${Object.entries(EVAL_SUITES)
            .map(([k, v]) => `<option value="${k}" ${k === this.caseSuite ? "selected" : ""}>${v}</option>`)
            .join("")}</select></label>
        <span class="analytics-sub">${info.cases_active ?? 0} active</span>
        <button class="btn-outline" type="button" data-eval-action="seed">Load seed cases</button>
      </div>
      <p class="analytics-note">Grow your set with <b>Save as evaluation case</b> on leads and replies. More cases make comparisons more reliable. Seed cases are fictional.</p>
      ${this.table(["Name", "Source", "Tags", "Active", ""], rows, "No cases yet. Click Load seed cases.")}`;
  },

  // ------------------------------------------------------------------ calibration

  calibrationView() {
    const s = this.stats || {};
    const item = this.queue[0];
    const stats = `
      <div class="analytics-kpis">
        <div class="analytics-kpi"><span>Rated</span><strong>${s.n ?? 0}</strong><small class="analytics-sub">${this.queueRemaining ?? 0} waiting</small></div>
        <div class="analytics-kpi"><span>Judge vs you (Spearman rho)</span><strong>${evNum(s.spearman, 2)}</strong><small class="analytics-sub">${s.spearman_ci?.[0] == null ? "interval needs 3+ ratings" : `95% CI ${evNum(s.spearman_ci[0])} to ${evNum(s.spearman_ci[1])}`}</small></div>
        <div class="analytics-kpi"><span>Mean absolute difference</span><strong>${evNum(s.mae, 2)}</strong><small class="analytics-sub">points on the 1 to 5 scale</small></div>
        <div class="analytics-kpi"><span>Send decision agreement</span><strong>${aPct(s.send_agreement?.rate)}</strong><small class="analytics-sub">${s.send_agreement?.numerator ?? 0}/${s.send_agreement?.denominator ?? 0}</small></div>
      </div>
      ${s.calibrated ? "" : `<p class="analytics-banner">Judge not calibrated yet: rate at least ${s.min_ratings || 10} outputs.</p>`}
      <p class="analytics-note">${escapeHtml(s.caveat || "")} Judge: ${escapeHtml(s.judge_model || "n/a")}.</p>`;
    if (!item) {
      return `${stats}<section class="analytics-card eval-block"><h3>Rating queue</h3><p class="email-settings-muted">Nothing to rate. Run the Writer quality suite to get emails to rate.</p></section>`;
    }
    const b = item.brief || {};
    const facts = [
      ["Company", [b.company, b.industry, b.company_size && `${b.company_size} people`].filter(Boolean).join(", ")],
      ["Contact", b.contact_title],
      ["About", b.summary],
      ["Signal", b.signal],
      ["Persona tone", b.persona_tone],
      ["Their don'ts", (b.email_donts || []).join("; ")],
      ["We offer", b.offer],
    ].filter(([, v]) => v);
    return `${stats}
      <section class="analytics-card eval-block eval-rate" data-result="${escapeHtml(item.result_id)}">
        <h3>Rate this email <small>Ratings are blind: you never see the judge's scores here.</small></h3>
        <div class="eval-rate-grid">
          <dl class="eval-brief">${facts.map(([k, v]) => `<dt>${k}</dt><dd>${escapeHtml(v)}</dd>`).join("")}${b.has_playbook ? "<dt>Playbook</dt><dd>yes</dd>" : ""}</dl>
          <div class="eval-email-text"><b>${escapeHtml(item.subject || "")}</b>\n\n${escapeHtml(item.body || "")}</div>
        </div>
        <form data-eval-form="rating">
          <fieldset class="eval-stars"><legend>Overall quality (1 poor, 3 acceptable, 5 excellent)</legend>
            ${[1, 2, 3, 4, 5].map((n) => `<label><input type="radio" name="overall" value="${n}" required> ${"&#9733;".repeat(n)}</label>`).join("")}
          </fieldset>
          <fieldset class="eval-send"><legend>Would you send it?</legend>
            <label><input type="radio" name="would_send" value="yes" required> Yes</label>
            <label><input type="radio" name="would_send" value="edit"> With edits</label>
            <label><input type="radio" name="would_send" value="no"> No</label>
          </fieldset>
          <label class="eval-notes-field">Notes (optional)<textarea name="notes" rows="2" maxlength="1000"></textarea></label>
          <div class="modal-footer"><button class="btn-filled" type="submit">Save and next</button></div>
        </form>
      </section>`;
  },

  // ------------------------------------------------------------------ lessons

  lessonsView() {
    const suggested = this.lessons.filter((l) => l.status === "suggested");
    const approved = this.lessons.filter((l) => l.status === "approved");
    const max = this.maxLessons || 8;
    const kindSel = (value, attrs) =>
      `<select ${attrs}>${["do", "dont", "tone"].map((k) => `<option value="${k}" ${k === value ? "selected" : ""}>${{ do: "Do", dont: "Don't", tone: "Tone" }[k]}</option>`).join("")}</select>`;
    const sugCards = suggested
      .map(
        (l) => `<article class="insight-card eval-lesson" data-lesson="${escapeHtml(l.id)}">
          <div class="eval-lesson-head"><span class="memory-chip">${escapeHtml({ do: "Do", dont: "Don't", tone: "Tone" }[l.kind] || l.kind)}</span>
            <span class="memory-chip">${escapeHtml(l.source === "loss_report" ? "loss reports" : "evaluation")}</span></div>
          <input class="eval-lesson-text" type="text" maxlength="160" value="${escapeHtml(l.text)}" aria-label="Lesson text">
          <p class="analytics-note">Evidence: ${escapeHtml(l.evidence?.detail || "")}</p>
          <div class="insight-row-actions">
            <button class="btn-filled" type="button" data-eval-action="approve-lesson" data-id="${escapeHtml(l.id)}" ${approved.length >= max ? 'disabled title="Retire a lesson first"' : ""}>Approve</button>
            <button class="btn-ghost" type="button" data-eval-action="reject-lesson" data-id="${escapeHtml(l.id)}">Reject</button>
          </div>
        </article>`,
      )
      .join("");
    const approvedRows = approved.map((l) => [
      `<span class="memory-chip">${escapeHtml({ do: "Do", dont: "Don't", tone: "Tone" }[l.kind] || l.kind)}</span>`,
      escapeHtml(l.text),
      `<small class="analytics-sub">${escapeHtml(l.evidence?.detail || "")}</small>`,
      `<button class="btn-ghost" type="button" data-eval-action="retire-lesson" data-id="${escapeHtml(l.id)}">Retire</button>`,
    ]);
    return `
      <p class="analytics-caveat">Approved lessons are added to the writers' prompts for all campaigns. After approving, run the Writer evaluation and compare to your baseline.</p>
      <div class="lead-filter-bar analytics-filters">
        <button class="btn-outline" type="button" data-eval-action="suggest">Suggest lessons</button>
        <span class="analytics-sub">Suggestions come from fixed rules: a rule failing in 25%+ of emails, a criterion averaging under 3.5, or a loss reason that dominates. No AI writes them.</span>
      </div>
      <section class="eval-block"><h3 class="eval-h3">Suggested <small class="analytics-sub">${suggested.length}</small></h3>
        ${sugCards ? `<div class="insight-grid">${sugCards}</div>` : '<p class="email-settings-muted">No suggestions. A writer run with at least 24 emails, or 5+ loss reports, is needed.</p>'}</section>
      <section class="analytics-card eval-block"><h3>Approved <small>${approved.length}/${max}</small></h3>
        ${this.table(["Kind", "Lesson", "Evidence", ""], approvedRows, "No approved lessons. The writers use only your playbooks.")}
        <form class="eval-add-lesson" data-eval-form="lesson">
          ${kindSel("do", 'name="kind" aria-label="Kind"')}
          <input type="text" name="text" maxlength="160" required placeholder="Add your own lesson, e.g. Mention their city when we have an office there" aria-label="New lesson">
          <button class="btn-outline" type="submit" ${approved.length >= max ? 'disabled title="Retire a lesson first"' : ""}>Add</button>
        </form>
      </section>`;
  },

  // ------------------------------------------------------------------ actions

  async openPlan() {
    this.showModal("Run evaluation?", '<div class="panel-empty">Loading plan...</div>');
    try {
      const p = await apiFetch(`/evals/plan?suite=${this.suite}`, { method: "GET" });
      const over = p.counts_toward_cap && p.runs_today >= p.daily_cap;
      $("#evalModalBody").innerHTML = `
        <dl class="eval-brief">
          <dt>Suite</dt><dd>${EVAL_SUITES[p.suite]}</dd>
          <dt>Cases</dt><dd>${p.n_cases}</dd>
          <dt>Estimated AI calls</dt><dd>${p.est_llm_calls}${p.suite === "writer" ? " (one writer call and three judge calls per case; retries add more)" : ""}</dd>
          <dt>Runs today</dt><dd>${p.counts_toward_cap ? `${p.runs_today} of ${p.daily_cap} runs today` : "Free: does not count toward the daily limit"}</dd>
          <dt>Writer model</dt><dd>${escapeHtml(p.generator_model || "n/a")}</dd>
          ${p.suite === "writer" ? `<dt>Judge model</dt><dd>${escapeHtml(p.judge_model || "n/a")}</dd>` : ""}
        </dl>
        ${p.judge_same_as_generator ? `<p class="analytics-banner">${escapeHtml(EVAL_SAME_JUDGE)}</p>` : ""}
        ${p.setup_error ? `<p class="field-error">${escapeHtml(p.setup_error)}</p>` : ""}
        <p class="analytics-note">Runs on temporary fictional leads, never sends email, and removes everything it created when it finishes.</p>
        <label class="eval-notes-field">Label (optional)<input type="text" id="evalRunLabel" maxlength="120" placeholder="e.g. after lesson: shorter emails"></label>
        <div class="modal-footer">
          <button class="btn-ghost" type="button" data-eval-modal="close">Cancel</button>
          <button class="btn-filled" type="button" data-eval-action="start" ${over || p.setup_error || !p.n_cases ? "disabled" : ""}>Run</button>
        </div>`;
    } catch (error) {
      $("#evalModalBody").innerHTML = `<p class="field-error">${escapeHtml(error.message)}</p>`;
    }
  },

  async start(button) {
    button.disabled = true;
    try {
      const label = $("#evalRunLabel")?.value || null;
      await apiFetch("/evals/runs", { method: "POST", body: JSON.stringify({ suite: this.suite, label }) });
      this.closeModal();
      showToast("Evaluation started");
      this.detail = null;
      this.compare = null;
      await this.refresh();
    } catch (error) {
      button.disabled = false;
      showToast(error.message, null, { error: true });
    }
  },

  watchOpenRun() {
    const open = (this.overview?.suites || []).find((s) => s.last_run && ["queued", "running"].includes(s.last_run.status));
    if (!open) return this.stopPolling();
    if (this.pollTimer) return;
    const runId = open.last_run.id;
    this.pollTimer = window.setInterval(async () => {
      if (!this.visible) return this.stopPolling();
      try {
        const run = await apiFetch(`/evals/runs/${runId}`, { method: "GET" });
        const info = this.suiteInfo(run.suite);
        info.last_run = run;
        const box = document.querySelector(`[data-eval-progress="${run.id}"]`);
        if (box && ["queued", "running"].includes(run.status)) {
          box.outerHTML = this.progressView(run);
          return;
        }
        if (!["queued", "running"].includes(run.status)) {
          this.stopPolling();
          showToast(`${EVAL_SUITES[run.suite]} run ${run.status}`, null, { error: run.status === "failed" });
          await this.refresh();
        }
      } catch {
        // keep polling; a transient error should not stop the progress bar
      }
    }, 2000);
  },

  stopPolling() {
    if (this.pollTimer) window.clearInterval(this.pollTimer);
    this.pollTimer = null;
  },

  async view(id) {
    try {
      // Fetch both before assigning, so a refresh in between never shows the run without its results.
      const detail = await apiFetch(`/evals/runs/${id}`, { method: "GET" });
      const results =
        detail.suite === "writer" ? (await apiFetch(`/evals/runs/${id}/results?worst=5`, { method: "GET" })).items : [];
      this.compare = null;
      this.detail = detail;
      this.detailResults = results;
      this.render();
      $("#evalDetail")?.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
  },

  async compareRun(id) {
    try {
      this.detail = null;
      this.compare = await apiFetch(`/evals/compare?run=${id}`, { method: "GET" });
      this.render();
      $("#evalDetail")?.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
  },

  async act(path, options, message) {
    try {
      const out = await apiFetch(path, options);
      if (message) showToast(typeof message === "function" ? message(out) : message);
      await this.refresh();
      return out;
    } catch (error) {
      showToast(error.message, null, { error: true });
      return null;
    }
  },

  async saveRating(form) {
    const card = form.closest("[data-result]");
    const data = new FormData(form);
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    try {
      await apiFetch("/evals/calibration/ratings", {
        method: "POST",
        body: JSON.stringify({
          result_id: card.dataset.result,
          overall: Number(data.get("overall")),
          would_send: data.get("would_send"),
          notes: data.get("notes") || null,
        }),
      });
      await this.loadCalibration();
      this.render();
    } catch (error) {
      button.disabled = false;
      showToast(error.message, null, { error: true });
    }
  },

  // ---------------- lead and reply hooks (lead panel, memory timeline)

  async saveLeadCase(leadId, button) {
    if (button) button.disabled = true;
    try {
      const out = await apiFetch(`/leads/${leadId}/eval-case`, { method: "POST" });
      showToast(`Saved as writer evaluation case "${out.name}"`);
    } catch (error) {
      showToast(error.message, null, { error: true });
    } finally {
      if (button) button.disabled = false;
    }
  },

  openReplyCase(itemId, modelIntent) {
    this.replyCase = itemId;
    const options = EVAL_INTENTS.map((i) => `<option value="${i}" ${i === modelIntent ? "selected" : ""}>${aWords(i)}</option>`).join("");
    this.showModal(
      "Save as eval case",
      `<form data-eval-form="reply-case">
        <p class="analytics-note">Your label is the ground truth the reply classifier is tested against. ${modelIntent ? `The classifier said <b>${escapeHtml(aWords(modelIntent))}</b>; change it if that was wrong.` : ""}</p>
        <label class="eval-notes-field">What the reply really means<select name="intent" required>${options}</select></label>
        <label class="eval-notes-field">Sentiment (optional)<select name="sentiment"><option value="">Not labeled</option>
          <option value="positive">Positive</option><option value="neutral">Neutral</option><option value="negative">Negative</option></select></label>
        <div class="modal-footer">
          <button class="btn-ghost" type="button" data-eval-modal="close">Cancel</button>
          <button class="btn-filled" type="submit">Save case</button>
        </div>
      </form>`,
    );
  },

  async saveReplyCase(form) {
    const data = new FormData(form);
    try {
      await apiFetch(`/memory/${this.replyCase}/eval-case`, {
        method: "POST",
        body: JSON.stringify({ label_intent: data.get("intent"), label_sentiment: data.get("sentiment") || null }),
      });
      this.closeModal();
      showToast("Saved as reply intent evaluation case");
    } catch (error) {
      showToast(error.message, null, { error: true });
    }
  },

  showModal(title, body) {
    $("#evalModalTitle").textContent = title;
    $("#evalModalBody").innerHTML = body;
    $("#evalModal").removeAttribute("hidden");
  },

  closeModal() {
    $("#evalModal")?.setAttribute("hidden", "");
  },

  wire() {
    if (this.wired) return;
    this.wired = true;
    $("#evalTabs")?.addEventListener("click", async (event) => {
      const tab = event.target.closest("[data-eval-tab]")?.dataset.evalTab;
      if (!tab || tab === this.tab) return;
      this.tab = tab;
      this.render();
      $("#evalBody").innerHTML = '<div class="panel-empty">Loading...</div>';
      await this.refresh();
    });
    const section = $("#section-evaluation");
    section?.addEventListener("change", async (event) => {
      const field = event.target.dataset.evalField;
      if (field === "suite") {
        this.suite = event.target.value;
        this.detail = null;
        this.compare = null;
        await this.refresh();
      }
      if (field === "case-suite") {
        this.caseSuite = event.target.value;
        this.cases = [];
        $("#evalBody").innerHTML = '<div class="panel-empty">Loading...</div>';
        await this.refresh();
      }
      if (event.target.dataset.evalAction === "toggle-case") {
        await this.act(`/evals/cases/${event.target.dataset.id}`, { method: "PATCH", body: JSON.stringify({ active: event.target.checked }) });
      }
    });
    section?.addEventListener("submit", async (event) => {
      const form = event.target.closest("[data-eval-form]");
      if (!form) return;
      event.preventDefault();
      if (form.dataset.evalForm === "rating") await this.saveRating(form);
      if (form.dataset.evalForm === "lesson") {
        const data = new FormData(form);
        await this.act("/lessons", { method: "POST", body: JSON.stringify({ text: data.get("text"), kind: data.get("kind") }) }, "Lesson added and approved");
      }
    });
    section?.addEventListener("click", async (event) => {
      const button = event.target.closest("button[data-eval-action]");
      if (!button) return;
      const { evalAction: action, id } = button.dataset;
      if (action === "plan") return this.openPlan();
      if (action === "cancel") return this.act(`/evals/runs/${id}/cancel`, { method: "POST" }, "Stopping after the current case");
      if (action === "view") return this.view(id);
      if (action === "compare") return this.compareRun(id);
      if (action === "close-detail") {
        this.detail = null;
        this.compare = null;
        return this.render();
      }
      if (action === "baseline") return this.act(`/evals/runs/${id}/baseline`, { method: "POST" }, "Baseline set");
      if (action === "label") {
        const run = this.runs.find((r) => r.id === id);
        const label = window.prompt("Label for this run", run?.label || "");
        if (label === null) return;
        return this.act(`/evals/runs/${id}`, { method: "PATCH", body: JSON.stringify({ label }) }, "Label saved");
      }
      if (action === "seed") {
        return this.act("/evals/seed", { method: "POST" }, (out) => (out.total_added ? `Loaded ${out.total_added} seed cases` : "Seed cases already loaded"));
      }
      if (action === "delete-case") {
        if (!window.confirm("Delete this case? Past runs keep their results but it will no longer be paired in comparisons.")) return;
        return this.act(`/evals/cases/${id}`, { method: "DELETE" }, "Case deleted");
      }
      if (action === "suggest") {
        return this.act("/lessons/suggest", { method: "POST" }, (out) => (out.created ? `${out.created} new suggestions` : "No new suggestions: nothing crossed a threshold"));
      }
      if (action === "approve-lesson") {
        const text = button.closest("[data-lesson]")?.querySelector(".eval-lesson-text")?.value;
        return this.act(`/lessons/${id}`, { method: "PATCH", body: JSON.stringify({ text, status: "approved" }) }, "Lesson approved");
      }
      if (action === "reject-lesson") return this.act(`/lessons/${id}`, { method: "PATCH", body: JSON.stringify({ status: "rejected" }) }, "Lesson rejected");
      if (action === "retire-lesson") return this.act(`/lessons/${id}`, { method: "PATCH", body: JSON.stringify({ status: "retired" }) }, "Lesson retired");
    });
  },
};

document.addEventListener("DOMContentLoaded", () => {
  const modal = $("#evalModal");
  modal?.addEventListener("click", (event) => {
    if (event.target === modal || event.target.closest("[data-eval-modal=close]")) EvalUI.closeModal();
    const start = event.target.closest("[data-eval-action=start]");
    if (start) EvalUI.start(start);
  });
  modal?.addEventListener("submit", (event) => {
    const form = event.target.closest("[data-eval-form=reply-case]");
    if (!form) return;
    event.preventDefault();
    EvalUI.saveReplyCase(form);
  });
});
