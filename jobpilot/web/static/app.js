// Small progressive enhancements; every page works without JavaScript.
(function () {
  "use strict";
  let dirty = false;
  document.addEventListener("input", (e) => {
    if (e.target.closest("form") && !e.target.closest(".filters, .quick-add")) dirty = true;
  });

  // Confirm before risky submits, then show the button as busy so it isn't clicked twice.
  document.addEventListener("submit", (e) => {
    const form = e.target;
    const btn = e.submitter;
    const message = (btn && btn.dataset.confirmClick) || form.dataset.confirm;
    if (message && !window.confirm(message)) {
      e.preventDefault();
      return;
    }
    dirty = false;
    if (btn && btn.dataset.busy) {
      // Disable after the browser has read the button's name/value into the submission.
      setTimeout(() => { btn.disabled = true; btn.textContent = btn.dataset.busy; }, 0);
    }
  });

  document.addEventListener("change", (e) => {
    const t = e.target;
    if (t.matches("[data-select-all]")) {
      t.closest("form").querySelectorAll('input[name="ids"]').forEach((box) => { box.checked = t.checked; });
    }
    if (t.matches("select[data-autosubmit]")) t.form.requestSubmit();
  });

  // Live status of background work (autopilot runs, scoring, an application window).
  const strip = document.querySelector("[data-live]");
  const text = document.querySelector("[data-live-text]");
  if (!strip) return;
  let last = null;
  async function poll() {
    let s;
    try {
      const r = await fetch("/api/status", { cache: "no-store" });
      if (!r.ok) return;
      s = await r.json();
    } catch (_) { return; }
    if (s.running) {
      strip.hidden = false;
      strip.classList.remove("done");
      text.textContent = s.step || s.task || "Working…";
    }
    if (last) {
      const finished = (last.running && !s.running) || (last.browser_busy && !s.browser_busy);
      if (finished) {
        if (!dirty) { window.location.reload(); return; }
        strip.hidden = false;
        strip.classList.add("done");
        text.textContent = (s.last_result || "Finished.") + " Refresh the page to see the results.";
      }
    }
    last = s;
  }
  poll();
  setInterval(poll, 3000);
})();
