// Settings > Integrations: which AI provider writes and analyzes (OpenRouter, OpenAI, Gemini or Ollama).

const AiSettings = {
  status: null,
  busy: false,
  result: null,

  async load() {
    try {
      this.status = await apiFetch("/llm/status", { method: "GET" });
    } catch {
      this.status = null;
    }
    this.render();
  },

  render() {
    const card = $("#aiSettingsCard");
    if (!card) return;
    const s = this.status;
    if (!s) {
      card.innerHTML = '<p class="email-settings-muted">AI status unavailable. Is the API running?</p>';
      return;
    }
    const rows = s.providers
      .map((p) => {
        const using = p.name === s.provider && p.configured;
        const state = p.configured ? `${using ? "In use: " : "Ready: "}${p.model}` : `Not set (${p.env})`;
        return `<div class="email-settings-row"><span>${escapeHtml(p.label)}${p.local ? " (local)" : ""}</span><strong>${escapeHtml(state)}</strong></div>`;
      })
      .join("");
    const problem =
      s.error || (s.provider && !s.configured ? `LLM_PROVIDER is ${s.provider}, but it is not set up.` : "");
    card.innerHTML = `
      <div class="email-settings-head">
        <strong>AI model</strong>
        ${s.configured ? `<span class="email-mode-badge connected">${escapeHtml(s.label)}</span>` : "<small>Needed for research and writing</small>"}
      </div>
      ${rows}
      ${problem ? `<p class="email-track-error">${escapeHtml(problem)}</p>` : ""}
      ${
        s.configured
          ? `<div class="slack-actions"><button class="btn-outline" type="button" data-ai-test ${this.busy ? "disabled" : ""}>${
              this.busy ? '<span class="btn-spinner"></span>Testing...' : "Test connection"
            }</button></div>`
          : ""
      }
      ${this.result ? `<p class="${this.result.ok ? "email-settings-line" : "email-track-error"}" role="status">${escapeHtml(this.result.text)}</p>` : ""}
      <p class="email-settings-muted">Keys and models are set in .env. To switch, set LLM_PROVIDER to ${s.providers.map((p) => p.name).join(", ")} and restart.</p>
    `;
  },

  async test() {
    if (this.busy) return;
    this.busy = true;
    this.result = null;
    this.render();
    try {
      const r = await apiFetch("/llm/test", { method: "POST" });
      this.result = { ok: r.ok, text: r.ok ? `Working: answered in ${r.seconds}s` : r.error };
    } catch (error) {
      this.result = { ok: false, text: error.message };
    }
    this.busy = false;
    this.render();
  },

  init() {
    $("#aiSettingsCard")?.addEventListener("click", (event) => {
      if (event.target.closest("[data-ai-test]")) this.test();
    });
    $$('[data-section="settings"], [data-settings-panel="integrations"]').forEach((link) =>
      link.addEventListener("click", () => this.load()),
    );
    this.load();
  },
};

document.addEventListener("DOMContentLoaded", () => AiSettings.init());
