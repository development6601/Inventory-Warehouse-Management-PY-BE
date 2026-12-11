/**
 * Render static pack shell — slim top bar only (no ops sidebar).
 * Full warehouse UI lives in local frontend/ (/ui), not on GitHub/Render.
 */
(async function () {
  if (!window.IW || !IW.requireAuth()) return;

  const {
    store,
    api,
    toast,
    errorMessage,
    syncUserFromMe,
    disconnectNotificationsSocket,
  } = IW;

  let me = await api("GET", "/api/v1/users/me");
  if (!me.ok && me.status === 0) {
    toast("API slow or unreachable — retrying…", "info");
    me = await api("GET", "/api/v1/users/me");
  }
  if (!me.ok) {
    if (me.status === 0) {
      toast(
        errorMessage(me.data, "Cannot reach API. Your session was kept — try again shortly."),
        "error"
      );
      return;
    }
    toast(errorMessage(me.data, "Session expired. Please sign in again."), "error");
    store.clearSession();
    location.href = "login.html";
    return;
  }
  syncUserFromMe(me.data);
  if (!store.user || !store.user.name) {
    toast("Could not load your profile. Please sign in again.", "error");
    store.clearSession();
    location.href = "login.html";
    return;
  }

  const user = store.user;
  const roleLabel = user.role_name || user.role || "";
  const whLine = user.warehouse?.warehouse_code
    ? "WH " + user.warehouse.warehouse_code
    : user.role === "CUSTOMER"
      ? "Customer"
      : "Admin";

  const bar = document.createElement("header");
  bar.className = "rw-bar";
  bar.innerHTML = `
    <div class="rw-brand">
      <strong>Inventory Works</strong>
      <span>Support</span>
    </div>
    <div class="rw-meta">
      <div class="rw-user">
        <span class="rw-name">${escapeHtml(user.name || "User")}</span>
        <span class="rw-role">${escapeHtml(roleLabel)} · ${escapeHtml(whLine)}</span>
      </div>
      <button type="button" class="rw-logout" id="rwLogout">Sign out</button>
    </div>
  `;
  document.body.prepend(bar);

  document.getElementById("rwLogout").onclick = async () => {
    disconnectNotificationsSocket();
    if (store.refresh) {
      await api("POST", "/api/v1/auth/logout", {
        body: { refresh_token: store.refresh },
      });
    }
    store.clearSession();
    location.href = "login.html";
  };

  function escapeHtml(s) {
    return String(s || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  window.IW_READY = true;
  if (typeof window.onIwReady === "function") {
    try {
      window.onIwReady();
    } catch (err) {
      console.error(err);
      toast("Page script error: " + err.message, "error");
    }
  }
})();
