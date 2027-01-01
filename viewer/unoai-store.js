(function () {
  function safe(fn, fallback) {
    try { return fn(); } catch (e) { return fallback; }
  }

  // Small, dependency-free persistence adapter used by the viewer's preflight
  // checklist.  It deliberately degrades to a no-op when storage is disabled
  // (private browsing, file:// restrictions, or a locked-down webview).
  window.unoStore = {
    async load(key) {
      return safe(() => {
        const raw = localStorage.getItem(key);
        return raw ? JSON.parse(raw) : null;
      }, null);
    },
    async save(key, value) {
      return safe(() => {
        localStorage.setItem(key, JSON.stringify(value));
        return true;
      }, false);
    }
  };
})();
