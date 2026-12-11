(() => {
const auth = {
  clerk: null,
  configured: false,
  loaded: false,
  mode: "sign-in",
  mountedGateMode: null,
};

const pageType = document.body.dataset.authPage || "public";
const $ = (selector) => document.querySelector(selector);
const $$ = (selector) => Array.from(document.querySelectorAll(selector));

function localPublishableKey() {
  return window.PROSCOUT_CLERK_PUBLISHABLE_KEY || "";
}

async function resolvePublishableKey() {
  if (localPublishableKey()) return localPublishableKey();

  try {
    const response = await fetch("/api/v1/auth/config", { cache: "no-store" });
    if (!response.ok) return "";
    const config = await response.json();
    return config.publishable_key || "";
  } catch {
    return "";
  }
}

function clerkDomainFromKey(key) {
  try {
    return atob(key.split("_")[2]).slice(0, -1);
  } catch {
    return "";
  }
}

function loadScript(src, attributes = {}) {
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = src;
    script.defer = true;
    script.crossOrigin = "anonymous";
    Object.entries(attributes).forEach(([key, value]) => script.setAttribute(key, value));
    script.onload = resolve;
    script.onerror = () => reject(new Error(`Failed to load ${src}`));
    document.head.appendChild(script);
  });
}

function setAuthStatus(text) {
  const status = $("#authStatus");
  if (status) status.textContent = text;
}

function showToast(message) {
  const toast = $("#toast");
  if (!toast) return;
  toast.textContent = message;
  toast.classList.add("is-visible");
  window.setTimeout(() => toast.classList.remove("is-visible"), 2800);
}

function showMissingKey() {
  const mount = $("#authMount");
  if (mount) {
    mount.innerHTML = `
      <div class="auth-placeholder is-error">
        <strong>Clerk key missing</strong>
        <span>Run the app through FastAPI so /api/v1/auth/config can provide the Publishable Key, or paste only the Publishable Key into frontend/clerk-config.js for direct file preview.</span>
      </div>
    `;
  }
  setAuthStatus("Not configured");
}

function urlFor(file) {
  return new URL(`./${file}`, window.location.href).href;
}

function authComponentProps() {
  const consoleUrl = urlFor("console.html");
  return {
    routing: "hash",
    forceRedirectUrl: consoleUrl,
    fallbackRedirectUrl: consoleUrl,
    signInForceRedirectUrl: consoleUrl,
    signUpForceRedirectUrl: consoleUrl,
    signInFallbackRedirectUrl: consoleUrl,
    signUpFallbackRedirectUrl: consoleUrl,
  };
}

function renderGate() {
  const mount = $("#authMount");
  if (!mount || !auth.loaded) return;
  if (auth.mountedGateMode === auth.mode) return;

  if (auth.mode === "sign-up") {
    auth.clerk.mountSignUp(mount, authComponentProps());
  } else {
    auth.clerk.mountSignIn(mount, authComponentProps());
  }
  auth.mountedGateMode = auth.mode;
}

function renderApp() {
  const loading = $("#appLoading");
  const app = $("#protectedApp");

  if (loading) loading.hidden = true;
  if (app) app.hidden = false;

  // Clerk's UserButton owns the sign-out flow. afterSignOutUrl is the ONLY
  // post-sign-out navigation; no manual redirect competes with it.
  $$("[data-clerk-user]").forEach((mount) => {
    mount.innerHTML = "";
    auth.clerk.mountUserButton(mount, { afterSignOutUrl: urlFor("index.html") });
  });
}

// One-shot gate decision, run once after Clerk has fully loaded and reported a
// definitive session state. No listener, so nothing can bounce the user
// mid-sign-in or mid-sign-out — Clerk's own redirect URLs handle those.
function applyGate() {
  if (pageType === "app") {
    if (auth.clerk.isSignedIn) {
      renderApp();
    } else {
      window.location.replace(urlFor("index.html"));
    }
    return;
  }

  if (pageType === "gate") {
    if (auth.clerk.isSignedIn) {
      window.location.replace(urlFor("console.html"));
    } else {
      setAuthStatus("Ready");
      renderGate();
    }
  }
}

async function bootClerk() {
  const publishableKey = await resolvePublishableKey();
  const domain = clerkDomainFromKey(publishableKey);
  auth.configured = Boolean(publishableKey && domain);

  if (!auth.configured) {
    showMissingKey();
    return;
  }

  setAuthStatus("Loading");
  await loadScript(`https://${domain}/npm/@clerk/ui@1/dist/ui.browser.js`);
  await loadScript(`https://${domain}/npm/@clerk/clerk-js@6/dist/clerk.browser.js`, {
    "data-clerk-publishable-key": publishableKey,
  });

  await window.Clerk.load({
    ui: { ClerkUI: window.__internal_ClerkUICtor },
    appearance: {
      variables: {
        colorPrimary: "#0b3b3c",
        colorText: "#14201f",
        colorTextSecondary: "#6b7774",
        colorBackground: "#ffffff",
        colorInputBackground: "#ffffff",
        colorDanger: "#c2412d",
        colorSuccess: "#1f8a5b",
        fontFamily: 'Geist, ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif',
        borderRadius: "8px",
      },
      elements: {
        rootBox: { width: "100%" },
        cardBox: { width: "100%", maxWidth: "100%", boxShadow: "none", border: "none", borderRadius: "0" },
        card: { boxShadow: "none", border: "none", padding: "4px 0 20px", background: "transparent" },
        header: { display: "none" },
        footer: { background: "transparent" },
      },
    },
  });

  auth.clerk = window.Clerk;
  auth.loaded = true;

  applyGate();
}

window.addEventListener("load", () => {
  bootClerk().catch(() => {
    setAuthStatus("Error");
    showMissingKey();
    showToast("Clerk could not load. Check your Publishable Key and allowed origins.");
  });
});
})();
