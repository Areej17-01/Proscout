// Small inline-SVG charts for the Analytics page (Feature 20). No libraries.
// Series colors follow a fixed order (validated for color-vision deficiency); text always uses text colors.

const CHART_COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"];

const Charts = {
  colorFor(index) {
    return CHART_COLORS[index % CHART_COLORS.length];
  },

  esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  },

  niceMax(value) {
    if (value <= 4) return 4;
    const power = 10 ** Math.floor(Math.log10(value));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * power).find((s) => s * 4 >= value) || power * 10;
    return step * 4;
  },

  shortDate(iso) {
    const date = new Date(`${iso}T00:00:00`);
    return date.toLocaleDateString("en-US", { month: "short", day: "numeric" });
  },

  // Line chart with a crosshair tooltip. series: [{key, label, values, color}], days: ["YYYY-MM-DD"].
  line(el, { days, series }) {
    if (!el) return;
    const draw = () => {
      const width = Math.max(el.clientWidth || 600, 280);
      const height = 220;
      const pad = { top: 12, right: 12, bottom: 26, left: 34 };
      const plotW = width - pad.left - pad.right;
      const plotH = height - pad.top - pad.bottom;
      const max = this.niceMax(Math.max(0, ...series.flatMap((s) => s.values)));
      const x = (i) => pad.left + (days.length <= 1 ? plotW / 2 : (i / (days.length - 1)) * plotW);
      const y = (v) => pad.top + plotH - (v / max) * plotH;
      const ticks = [0, 1, 2, 3, 4].map((i) => (max / 4) * i);
      const labelEvery = Math.ceil(days.length / Math.max(2, Math.floor(plotW / 70)));
      const grid = ticks
        .map((t) => `<line x1="${pad.left}" x2="${width - pad.right}" y1="${y(t)}" y2="${y(t)}" class="chart-grid"/>
          <text x="${pad.left - 6}" y="${y(t) + 4}" text-anchor="end" class="chart-tick">${Math.round(t)}</text>`)
        .join("");
      const xLabels = days
        .map((d, i) => (i % labelEvery === 0 || i === days.length - 1
          ? `<text x="${x(i)}" y="${height - 6}" text-anchor="${i === 0 ? "start" : i === days.length - 1 ? "end" : "middle"}" class="chart-tick">${this.esc(this.shortDate(d))}</text>` : ""))
        .join("");
      const lines = series
        .map((s) => {
          const points = s.values.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
          return `<polyline points="${points}" fill="none" stroke="${s.color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;
        })
        .join("");
      el.innerHTML = `<div class="chart-line-wrap">
        <svg width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" role="img" aria-label="Daily activity chart">
          ${grid}${xLabels}${lines}
          <line class="chart-cross" y1="${pad.top}" y2="${pad.top + plotH}" x1="-10" x2="-10"/>
          <g class="chart-dots"></g>
          <rect x="${pad.left}" y="${pad.top}" width="${plotW}" height="${plotH}" fill="transparent" class="chart-hit"/>
        </svg>
        <div class="chart-tooltip" hidden></div>
      </div>`;
      const svg = el.querySelector("svg");
      const hit = el.querySelector(".chart-hit");
      const cross = el.querySelector(".chart-cross");
      const dots = el.querySelector(".chart-dots");
      const tip = el.querySelector(".chart-tooltip");
      const hide = () => {
        tip.hidden = true;
        cross.setAttribute("x1", -10);
        cross.setAttribute("x2", -10);
        dots.innerHTML = "";
      };
      hit.addEventListener("mouseleave", hide);
      hit.addEventListener("mousemove", (event) => {
        const box = svg.getBoundingClientRect();
        const px = event.clientX - box.left;
        const i = Math.max(0, Math.min(days.length - 1, Math.round(((px - pad.left) / plotW) * (days.length - 1))));
        cross.setAttribute("x1", x(i));
        cross.setAttribute("x2", x(i));
        dots.innerHTML = series
          .map((s) => `<circle cx="${x(i)}" cy="${y(s.values[i])}" r="4" fill="${s.color}" stroke="#fff" stroke-width="2"/>`)
          .join("");
        tip.innerHTML = `<strong>${this.esc(this.shortDate(days[i]))}</strong>${series
          .map((s) => `<span><i style="background:${s.color}"></i>${this.esc(s.label)}<b>${s.values[i]}</b></span>`)
          .join("")}`;
        tip.hidden = false;
        const left = x(i) + 12 + tip.offsetWidth > width ? x(i) - tip.offsetWidth - 12 : x(i) + 12;
        tip.style.left = `${left}px`;
        tip.style.top = `${pad.top}px`;
      });
    };
    draw();
    el._chartObserver?.disconnect();
    if (window.ResizeObserver) {
      let lastWidth = el.clientWidth;
      el._chartObserver = new ResizeObserver(() => {
        if (Math.abs(el.clientWidth - lastWidth) > 4) {
          lastWidth = el.clientWidth;
          draw();
        }
      });
      el._chartObserver.observe(el);
    }
  },

  // Horizontal bars. items: [{label, value, display, title}] ; value 0..max.
  bars(items, { max = null, empty = "No data" } = {}) {
    if (!items.length) return `<p class="email-settings-muted">${this.esc(empty)}</p>`;
    const top = max ?? Math.max(1, ...items.map((i) => i.value || 0));
    return `<div class="chart-bars">${items
      .map((item) => {
        const pct = item.value == null ? 0 : Math.max(0, Math.min(100, (item.value / top) * 100));
        return `<div class="chart-bar-row" title="${this.esc(item.title || "")}">
          <span class="chart-bar-label">${this.esc(item.label)}</span>
          <span class="chart-bar-track"><span class="chart-bar-fill${item.muted ? " is-muted" : ""}" style="width:${pct}%"></span></span>
          <span class="chart-bar-value">${item.display ?? this.esc(item.value)}</span>
        </div>`;
      })
      .join("")}</div>`;
  },

  // Funnel: stages [{label, count, sub, note}] ; count null = not tracked.
  funnel(stages) {
    const top = Math.max(1, ...stages.map((s) => s.count || 0));
    return `<div class="chart-funnel">${stages
      .map((stage) => {
        const tracked = stage.count != null;
        const pct = tracked ? Math.max(stage.count ? 2 : 0, (stage.count / top) * 100) : 0;
        return `<div class="chart-funnel-row${tracked ? "" : " is-untracked"}" title="${this.esc(stage.note || "")}">
          <span class="chart-bar-label">${this.esc(stage.label)}</span>
          <span class="chart-bar-track"><span class="chart-bar-fill" style="width:${pct}%"></span></span>
          <span class="chart-funnel-count">${tracked ? this.esc(stage.count) : "not tracked"}</span>
          <span class="chart-funnel-sub">${stage.sub || ""}</span>
        </div>`;
      })
      .join("")}</div>`;
  },

  sparkline(values, { width = 96, height = 26, color = CHART_COLORS[0] } = {}) {
    if (!values?.length) return "";
    const max = Math.max(1, ...values);
    const step = values.length > 1 ? width / (values.length - 1) : 0;
    const points = values.map((v, i) => `${(i * step).toFixed(1)},${(height - 2 - (v / max) * (height - 4)).toFixed(1)}`).join(" ");
    return `<svg class="chart-spark" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}" aria-hidden="true">
      <polyline points="${points}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/></svg>`;
  },

  // Usage meter: a limit bar only when a limit is known.
  meter(used, limit) {
    if (!limit) return "";
    const pct = Math.min(100, (used / limit) * 100);
    const state = pct >= 90 ? " is-high" : pct >= 70 ? " is-mid" : "";
    return `<div class="chart-meter${state}" role="meter" aria-valuemin="0" aria-valuemax="${limit}" aria-valuenow="${used}">
      <span style="width:${pct}%"></span></div>`;
  },
};

window.Charts = Charts;
