(() => {
  "use strict";
  const tokenField = document.querySelector("[data-school-setup-token]");
  const form = document.querySelector("[data-school-setup-form]");
  if (!tokenField || !form) return;
  const token = window.location.hash.slice(1);
  if (token) window.history.replaceState(null, "", window.location.pathname);
  if (!/^[A-Za-z0-9_-]{43}$/.test(token)) return;
  tokenField.value = token;
  form.querySelector("[data-school-setup-submit]").disabled = false;
})();
