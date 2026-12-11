(() => {
  document.documentElement.classList.add("js");
  const $ = (s, root = document) => root.querySelector(s);
  const $$ = (s, root = document) => Array.from(root.querySelectorAll(s));
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------- Nav: solid background once the hero scrolls away ---------- */
  const nav = $("#nav");
  const onScroll = () => nav && nav.classList.toggle("is-scrolled", window.scrollY > 40);
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  /* ---------- Scroll reveal ---------- */
  const revealables = $$(".reveal");
  if ("IntersectionObserver" in window && !reducedMotion) {
    const io = new IntersectionObserver(
      (entries) => entries.forEach((e) => {
        if (e.isIntersecting) {
          e.target.classList.add("is-visible");
          io.unobserve(e.target);
        }
      }),
      { threshold: 0.15, rootMargin: "0px 0px -40px 0px" },
    );
    revealables.forEach((el) => io.observe(el));
  } else {
    revealables.forEach((el) => el.classList.add("is-visible"));
  }

  /* ---------- Auth dialog (Clerk is mounted inside by auth.js) ---------- */
  const overlay = $("#authOverlay");
  let lastFocus = null;

  function openAuth() {
    if (!overlay) return;
    lastFocus = document.activeElement;
    overlay.classList.add("is-open");
    overlay.setAttribute("aria-hidden", "false");
    document.body.classList.add("auth-open");
    window.setTimeout(() => {
      const field = $("input", overlay) || $(".auth-close", overlay);
      if (field) field.focus();
    }, 260);
  }

  function closeAuth() {
    if (!overlay) return;
    overlay.classList.remove("is-open");
    overlay.setAttribute("aria-hidden", "true");
    document.body.classList.remove("auth-open");
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  }

  $$("[data-open-auth]").forEach((b) => b.addEventListener("click", openAuth));
  $$("[data-close-auth]").forEach((b) => b.addEventListener("click", closeAuth));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && overlay && overlay.classList.contains("is-open")) closeAuth();
  });

  // Clerk uses hash routing for multi-step flows (#/factor-one, #/sso-callback ...).
  // If we land mid-flow, or with ?signin, open the dialog straight away.
  const params = new URLSearchParams(window.location.search);
  if (window.location.hash.startsWith("#/") || params.has("signin") || params.has("signup")) openAuth();
  window.addEventListener("hashchange", () => {
    if (window.location.hash.startsWith("#/")) openAuth();
  });

  // Only show the status chip when it says something other than the normal states.
  const status = $("#authStatus");
  if (status) {
    const sync = () => {
      const text = status.textContent.trim();
      status.classList.toggle("is-visible", Boolean(text) && text !== "Ready" && text !== "Loading");
    };
    new MutationObserver(sync).observe(status, { childList: true, characterData: true, subtree: true });
    sync();
  }

  /* ---------- Product demo: a scripted, looping walkthrough ---------- */
  const demo = $("#demo");
  if (!demo) return;

  const steps = $$("[data-step]", demo);
  const signals = $$(".sig", demo);
  const scoreEl = $("#demoScore");
  const typedEl = $("#demoTyped");
  const approve = $("#demoApprove");
  const sent = $("#demoSent");
  const progress = $("#demoProgress");
  const tlSteps = $$(".tl-step", demo);

  const EMAIL =
    "Hi Dana,\n\nCongrats on closing the Series B. Teams scaling sales this fast usually feel it first in pipeline coverage.\n\nWorth a quick look at how Northwind could book more first meetings without adding SDR headcount?";

  const LOOP_MS = 15000;
  const timers = [];
  const at = (ms, fn) => timers.push(window.setTimeout(fn, ms));
  const show = (n) => steps.filter((el) => Number(el.dataset.step) === n).forEach((el) => el.classList.add("is-on"));

  function reset() {
    timers.splice(0).forEach(clearTimeout);
    steps.forEach((el) => el.classList.remove("is-on"));
    signals.forEach((el) => el.classList.remove("is-picked"));
    scoreEl.textContent = "0";
    typedEl.textContent = "";
    approve.classList.remove("is-ready", "is-pressed");
    sent.classList.remove("is-on");
    tlSteps.forEach((el, i) => {
      el.classList.toggle("is-done", false);
      el.classList.toggle("is-sched", false);
      if (i === 0) el.classList.remove("is-done");
    });
  }

  function countTo(el, target, duration) {
    const start = performance.now();
    const tick = (now) => {
      const t = Math.min(1, (now - start) / duration);
      el.textContent = String(Math.round(target * (1 - Math.pow(1 - t, 3))));
      if (t < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  function typeOut(el, text, duration) {
    const start = performance.now();
    const tick = (now) => {
      const t = Math.min(1, (now - start) / duration);
      el.textContent = text.slice(0, Math.floor(text.length * t));
      if (t < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }

  function finalState() {
    [1, 2, 3, 4, 5, 7].forEach(show);
    signals[0].classList.add("is-picked");
    scoreEl.textContent = "92";
    typedEl.textContent = EMAIL;
    approve.classList.add("is-ready");
    sent.classList.add("is-on");
    tlSteps[0].classList.add("is-done");
    tlSteps.slice(1).forEach((el) => el.classList.add("is-sched"));
    progress.style.width = "100%";
  }

  function play() {
    reset();
    progress.style.transition = "none";
    progress.style.width = "0";
    void progress.offsetWidth;
    progress.style.transition = `width ${LOOP_MS}ms linear`;
    progress.style.width = "100%";

    at(300, () => show(1));
    at(900, () => show(2));
    at(1500, () => show(3));
    at(2500, () => signals[0].classList.add("is-picked"));
    at(3100, () => { show(4); countTo(scoreEl, 92, 1200); });
    at(5000, () => { show(5); typeOut(typedEl, EMAIL, 4200); });
    at(9500, () => approve.classList.add("is-ready"));
    at(10300, () => approve.classList.add("is-pressed"));
    at(10600, () => { approve.classList.remove("is-pressed"); sent.classList.add("is-on"); });
    at(11000, () => { show(7); tlSteps[0].classList.add("is-done"); });
    tlSteps.slice(1).forEach((el, i) => at(11500 + i * 350, () => el.classList.add("is-sched")));
    at(LOOP_MS, play);
  }

  if (reducedMotion) {
    finalState();
    return;
  }

  // Only run the demo while it is on screen.
  let playing = false;
  const startStop = (visible) => {
    if (visible && !playing) { playing = true; play(); }
    if (!visible && playing) { playing = false; reset(); }
  };
  if ("IntersectionObserver" in window) {
    new IntersectionObserver((entries) => startStop(entries[0].isIntersecting), { threshold: 0.2 }).observe(demo);
  } else {
    startStop(true);
  }
})();
