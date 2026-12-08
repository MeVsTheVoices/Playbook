// Sends the session's CSRF token with every same-origin, state-changing request.
(() => {
  const token = document.currentScript?.dataset.csrfToken || "";
  if (!token || window.__playbookCsrf) return;
  window.__playbookCsrf = token;
  const HEADER = "X-CSRF-Token";
  const SAFE = new Set(["GET", "HEAD", "OPTIONS"]);
  const sameOrigin = url => new URL(url, location.href).origin === location.origin;

  const nativeFetch = window.fetch.bind(window);
  window.fetch = (input, init = {}) => {
    const request = input instanceof Request ? input : null;
    const method = String(init.method || request?.method || "GET").toUpperCase();
    const url = request ? request.url : String(input);
    if (SAFE.has(method) || !sameOrigin(url)) return nativeFetch(input, init);
    const headers = new Headers(init.headers || request?.headers || undefined);
    if (!headers.has(HEADER)) headers.set(HEADER, token);
    return nativeFetch(input, { ...init, headers });
  };

  document.addEventListener("htmx:configRequest", event => {
    const detail = event.detail;
    if (!SAFE.has(String(detail.verb || "").toUpperCase()) && sameOrigin(detail.path)) {
      detail.headers[HEADER] = token;
    }
  });
})();
