(() => {
  "use strict";
  const config = window.RF983_CLOUD_CONFIG || {};
  const workspace = document.getElementById("workspace-link");
  const status = document.getElementById("platform-status");
  const env = document.getElementById("environment-label");
  if (env && typeof config.environment === "string") env.textContent = config.environment;
  const safeUrl = (value) => {
    try { const parsed = new URL(value); return parsed.protocol === "https:" ? parsed.href : ""; }
    catch (_) { return ""; }
  };
  const nextcloud = safeUrl(config.nextcloudUrl);
  if (nextcloud && workspace) {
    workspace.href = nextcloud;
    workspace.textContent = "Open file workspace";
    workspace.removeAttribute("aria-disabled");
    workspace.target = "_blank";
    workspace.rel = "noopener noreferrer";
    if (status) status.innerHTML = '<span class="status-dot"></span><span>Workspace URL configured · service not health-checked</span>';
  } else if (workspace) {
    workspace.addEventListener("click", (event) => event.preventDefault());
  }
  // No arbitrary API fetch or browser-embedded bearer token. Authenticated
  // integration belongs behind the RF983 same-origin policy gateway.
})();
