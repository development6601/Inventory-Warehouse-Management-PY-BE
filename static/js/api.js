function defaultApiBase() {
  try {
    if (typeof location !== "undefined" && /^https?:$/.test(location.protocol)) {
      const host = location.hostname || "";
      const path = location.pathname || "";
      // Live Render (or any non-local host): API is same origin.
      if (host && host !== "127.0.0.1" && host !== "localhost") {
        return location.origin;
      }
      // Served by the API itself under /static or /ui.
      if (path.includes("/static/") || path.includes("/ui/")) {
        return location.origin;
      }
      // Local static file server (e.g. :5500) → local API.
      if (location.port === "5500" || location.port === "5501") {
        return "http://127.0.0.1:8000";
      }
      if (location.port === "8000") {
        return location.origin;
      }
    }
  } catch (_) {
    /* ignore */
  }
  return "http://127.0.0.1:8000";
}

const DEFAULT_API = defaultApiBase();

function normalizeApiBase(value) {
  const cleaned = String(value || "").trim().replace(/\/$/, "");
  if (
    !cleaned ||
    cleaned === "http://127.0.0.1:8001" ||
    cleaned === "http://localhost:8001"
  ) {
    return DEFAULT_API;
  }
  // On Render, ignore a leftover local api_base from earlier testing.
  try {
    const host = typeof location !== "undefined" ? location.hostname : "";
    if (
      host &&
      host !== "127.0.0.1" &&
      host !== "localhost" &&
      (cleaned.includes("127.0.0.1") || cleaned.includes("localhost"))
    ) {
      return DEFAULT_API;
    }
  } catch (_) {
    /* ignore */
  }
  return cleaned;
}

const store = {
  get apiBase() {
    return normalizeApiBase(localStorage.getItem("api_base"));
  },
  set apiBase(v) {
    localStorage.setItem("api_base", normalizeApiBase(v));
  },
  get access() {
    return localStorage.getItem("access_token") || "";
  },
  set access(v) {
    if (v) localStorage.setItem("access_token", v);
    else localStorage.removeItem("access_token");
  },
  get refresh() {
    return localStorage.getItem("refresh_token") || "";
  },
  set refresh(v) {
    if (v) localStorage.setItem("refresh_token", v);
    else localStorage.removeItem("refresh_token");
  },
  get user() {
    try {
      return JSON.parse(localStorage.getItem("user_summary") || "null");
    } catch {
      return null;
    }
  },
  set user(v) {
    if (v) localStorage.setItem("user_summary", JSON.stringify(v));
    else localStorage.removeItem("user_summary");
  },
  clearSession() {
    this.access = "";
    this.refresh = "";
    this.user = null;
    if (typeof window.IW_disconnectSocket === "function") {
      window.IW_disconnectSocket();
    }
  },
};

// Persist migrated API base once so old 8001 values do not linger.
localStorage.setItem("api_base", store.apiBase);

function saveAuthPayload(data) {
  if (data?.access_token) store.access = data.access_token;
  if (data?.refresh_token) store.refresh = data.refresh_token;
  if (data?.user) store.user = data.user;
}

function syncUserFromMe(data) {
  store.user = {
    id: data.id,
    name: data.name,
    email: data.email,
    phone: data.phone,
    role: data.role,
    role_name: data.role_name,
    is_active: data.is_active,
    warehouse: data.warehouse || null,
  };
}

/** Assigned warehouse code from nested user.warehouse (login /users/me). */
function warehouseCode(user) {
  return user?.warehouse?.warehouse_code || null;
}

function errorMessage(data, fallback = "Something went wrong.") {
  if (!data) return fallback;
  if (typeof data.detail === "string") return data.detail;
  if (Array.isArray(data.errors) && data.errors.length) {
    return data.errors.map((e) => e.message).join(" ");
  }
  if (Array.isArray(data.detail)) {
    return data.detail.map((e) => e.msg || e.message || "").filter(Boolean).join(" ");
  }
  if (data.message) return data.message;
  return fallback;
}

async function api(method, path, { body, auth = true, retry = true, timeoutMs } = {}) {
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (auth && store.access) headers.Authorization = `Bearer ${store.access}`;

  // Session bootstrap (/users/me) gets a longer window for cold DB starts.
  const waitMs = timeoutMs ?? (path === "/api/v1/users/me" ? 30000 : 12000);
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), waitMs);

  let res;
  try {
    res = await fetch(`${store.apiBase}${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });
  } catch (err) {
    const aborted = err && err.name === "AbortError";
    return {
      ok: false,
      status: 0,
      data: {
        detail: aborted
          ? `API timed out at ${store.apiBase}. Is uvicorn running on port 8000?`
          : `Cannot reach API at ${store.apiBase}. Is uvicorn running on port 8000?`,
      },
    };
  } finally {
    clearTimeout(timer);
  }

  let data = null;
  const text = await res.text();
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text || "Unexpected server response." };
  }

  if (
    res.status === 401 &&
    auth &&
    retry &&
    store.refresh &&
    path !== "/api/v1/auth/refresh" &&
    path !== "/api/v1/auth/login"
  ) {
    const refreshed = await api("POST", "/api/v1/auth/refresh", {
      body: { refresh_token: store.refresh },
      auth: false,
      retry: false,
    });
    if (refreshed.ok && refreshed.data?.access_token) {
      // Refresh token rotation: always replace both tokens when the API returns them.
      store.access = refreshed.data.access_token;
      if (refreshed.data.refresh_token) {
        store.refresh = refreshed.data.refresh_token;
      }
      return api(method, path, { body, auth, retry: false, timeoutMs });
    }
    store.clearSession();
    location.href = "login.html";
    return { ok: false, status: 401, data: refreshed.data || data };
  }

  return { ok: res.ok, status: res.status, data };
}

/** Multipart/form-data request (product image uploads). Do not set Content-Type manually. */
async function apiForm(method, path, formData, { auth = true, retry = true, timeoutMs } = {}) {
  const headers = { Accept: "application/json" };
  if (auth && store.access) headers.Authorization = `Bearer ${store.access}`;

  const waitMs = timeoutMs ?? 60000;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), waitMs);

  let res;
  try {
    res = await fetch(`${store.apiBase}${path}`, {
      method,
      headers,
      body: formData,
      signal: controller.signal,
    });
  } catch (err) {
    const aborted = err && err.name === "AbortError";
    return {
      ok: false,
      status: 0,
      data: {
        detail: aborted
          ? `API timed out at ${store.apiBase}. Image upload may need a longer wait.`
          : `Cannot reach API at ${store.apiBase}. Is uvicorn running on port 8000?`,
      },
    };
  } finally {
    clearTimeout(timer);
  }

  let data = null;
  const text = await res.text();
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text || "Unexpected server response." };
  }

  if (
    res.status === 401 &&
    auth &&
    retry &&
    store.refresh &&
    path !== "/api/v1/auth/refresh" &&
    path !== "/api/v1/auth/login"
  ) {
    const refreshed = await api("POST", "/api/v1/auth/refresh", {
      body: { refresh_token: store.refresh },
      auth: false,
      retry: false,
    });
    if (refreshed.ok && refreshed.data?.access_token) {
      store.access = refreshed.data.access_token;
      if (refreshed.data.refresh_token) {
        store.refresh = refreshed.data.refresh_token;
      }
      return apiForm(method, path, formData, { auth, retry: false, timeoutMs });
    }
    store.clearSession();
    location.href = "login.html";
    return { ok: false, status: 401, data: refreshed.data || data };
  }

  return { ok: res.ok, status: res.status, data };
}

/** Format API timestamps in Indian Standard Time (Asia/Kolkata). */
function formatIST(value) {
  if (!value) return "—";
  const d = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(d.getTime())) return String(value);
  try {
    return (
      new Intl.DateTimeFormat("en-IN", {
        timeZone: "Asia/Kolkata",
        day: "2-digit",
        month: "short",
        year: "numeric",
        hour: "numeric",
        minute: "2-digit",
        hour12: true,
      }).format(d) + " IST"
    );
  } catch {
    return String(value);
  }
}

function toast(message, type = "info", durationMs = 4500) {
  let wrap = document.querySelector(".toast-wrap");
  if (!wrap) {
    wrap = document.createElement("div");
    wrap.className = "toast-wrap";
    document.body.appendChild(wrap);
  }
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  wrap.appendChild(el);
  setTimeout(() => el.remove(), durationMs);
}

function $(id) {
  const el = document.getElementById(id);
  if (!el) {
    console.error("Missing element #" + id);
  }
  return el;
}

function onClick(id, handler) {
  const el = $(id);
  if (!el) {
    toast("UI error: missing #" + id, "error");
    return;
  }
  el.onclick = handler;
}

function requireAuth() {
  if (!store.access) {
    location.href = "login.html";
    return false;
  }
  return true;
}

function isAdmin() {
  return store.user?.role === "ADMIN";
}

function isManager() {
  return store.user?.role === "MANAGER";
}

function isStaff() {
  return store.user?.role === "STAFF";
}

/** Shopper account (separate from warehouse staff). */
function isCustomer() {
  return store.user?.role === "CUSTOMER";
}

/** Staff / Admin ops UI (not the customer store). */
function isStaffSide() {
  const role = store.user?.role;
  return role === "ADMIN" || role === "MANAGER" || role === "STAFF";
}

/** Where to land after login / when CUSTOMER opens a staff-only page. */
/** Static pack only ships support chat — land everyone there after login. */
function homeHrefForRole(_role) {
  return "support-chat.html";
}

/** Format INR rupees from API Numeric strings/numbers. */
function formatInr(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 2,
  }).format(n);
}

/** Admin + Manager can mutate stock / create transfers. Staff is read-only. */
function canWriteStock() {
  const role = store.user?.role;
  return role === "ADMIN" || role === "MANAGER";
}

/** Staff customer management (Admin by seed; Manager/Staff if granted). */
function canManageCustomers() {
  // UI hint only — API still enforces customer.* permissions.
  return isAdmin() || isManager() || isStaff();
}

/** Notifications inbox — Admin/Manager/Staff/Customer (role-seeded receive perms). */
function canListNotifications() {
  const role = store.user?.role;
  return (
    role === "ADMIN" ||
    role === "MANAGER" ||
    role === "STAFF" ||
    role === "CUSTOMER"
  );
}

/** @deprecated use canListNotifications */
function canListAlerts() {
  return canListNotifications();
}

/** Deep-link for a notification (product × warehouse, transfer, order, or support). */
function notificationHref(n) {
  const payload = n?.payload || {};
  const target = payload.target || {};
  const screen = target.screen || (n?.event_type === "LOW_STOCK" ? "low_stock" : "inventory");
  if (
    screen === "support_chat" ||
    n?.event_type === "SUPPORT_CHAT_NEW" ||
    n?.event_type === "SUPPORT_MESSAGE"
  ) {
    const cid = target.chat_id || payload.chat_id || "";
    return cid
      ? `support-chat.html?chat_id=${encodeURIComponent(cid)}`
      : "support-chat.html";
  }
  if (
    screen === "orders" ||
    n?.event_type === "ORDER_STATUS" ||
    n?.event_type === "ORDER_NEW"
  ) {
    const oid = target.order_id || payload.order_id || "";
    return oid ? `orders.html?order_id=${encodeURIComponent(oid)}` : "orders.html";
  }
  if (screen === "transfer" || n?.event_type === "STOCK_TRANSFER") {
    const ref = payload.reference_number || "";
    return ref ? `transfers.html?q=${encodeURIComponent(ref)}` : "transfers.html";
  }
  const qs = new URLSearchParams();
  const sku = n?.product_sku || payload.sku || "";
  const wh = n?.warehouse_code || payload.warehouse_code || "";
  if (sku) qs.set("sku", sku);
  if (wh) qs.set("warehouse_code", wh);
  if (screen === "low_stock" || n?.event_type === "LOW_STOCK") qs.set("low", "1");
  qs.set("highlight", "1");
  const query = qs.toString();
  return query ? `inventory.html?${query}` : "inventory.html";
}

let _socket = null;
let _socketListeners = new Set();

function onNotificationCreated(handler) {
  _socketListeners.add(handler);
  return () => _socketListeners.delete(handler);
}

function _notifySocketListeners(payload) {
  _socketListeners.forEach((fn) => {
    try {
      fn(payload);
    } catch (err) {
      console.error(err);
    }
  });
}

async function ensureSocketIo() {
  if (window.io) return window.io;
  await new Promise((resolve, reject) => {
    const existing = document.querySelector("script[data-iw-socketio]");
    if (existing) {
      existing.addEventListener("load", () => resolve());
      existing.addEventListener("error", reject);
      return;
    }
    const s = document.createElement("script");
    s.src = "https://cdn.socket.io/4.7.5/socket.io.min.js";
    s.async = true;
    s.dataset.iwSocketio = "1";
    s.onload = () => resolve();
    s.onerror = () => reject(new Error("Failed to load Socket.IO client"));
    document.head.appendChild(s);
  });
  return window.io;
}

async function _ensureAuthSocket() {
  if (!store.access) return null;
  const io = await ensureSocketIo();
  if (_socket && _socket.connected) return _socket;
  if (_socket) {
    _socket.disconnect();
    _socket = null;
  }
  _socket = io(store.apiBase, {
    transports: ["websocket", "polling"],
    auth: { token: store.access },
    reconnection: true,
    reconnectionDelay: 1500,
  });
  _socket.on("connect_error", (err) => {
    console.warn("Socket connect error:", err?.message || err);
  });
  return _socket;
}

async function connectNotificationsSocket() {
  if (!canListNotifications() || !store.access) return null;
  try {
    const sock = await _ensureAuthSocket();
    if (!sock) return null;
    const onPush = (payload, kind) => {
      const title = payload?.title || (kind === "updated" ? "Notification updated" : "New notification");
      const isLow =
        payload?.event_type === "LOW_STOCK" &&
        (payload?.payload?.alert_status || "ACTIVE") !== "RESOLVED";
      const isSupport =
        payload?.event_type === "SUPPORT_CHAT_NEW" ||
        payload?.event_type === "SUPPORT_MESSAGE";
      // Longer toast so Admin notices without watching the badge count.
      toast(
        title,
        isLow ? "error" : isSupport || kind === "updated" ? "success" : "info",
        8000
      );
      _notifySocketListeners(payload);
      window.dispatchEvent(new CustomEvent("iw:notification", { detail: payload }));
    };
    sock.off("notification_created");
    sock.off("notification_updated");
    sock.on("notification_created", (payload) => onPush(payload, "created"));
    sock.on("notification_updated", (payload) => onPush(payload, "updated"));
    return sock;
  } catch (err) {
    console.warn("Socket.IO unavailable:", err?.message || err);
    return null;
  }
}

/** Customer + warehouse staff: live order status (prepare / dispatch / deliver). */
async function connectOrderStatusSocket(onUpdate) {
  if (!store.access) return null;
  try {
    const sock = await _ensureAuthSocket();
    if (!sock) return null;
    sock.off("order_status_updated");
    sock.on("order_status_updated", (payload) => {
      window.dispatchEvent(new CustomEvent("iw:order_status", { detail: payload }));
      if (typeof onUpdate === "function") onUpdate(payload);
    });
    return sock;
  } catch (err) {
    console.warn("Order status socket unavailable:", err?.message || err);
    return null;
  }
}

/** Customer ↔ warehouse support chat (join room via support_join). */
async function connectSupportChatSocket(onMessage) {
  if (!store.access) return null;
  try {
    const sock = await _ensureAuthSocket();
    if (!sock) return null;
    sock.off("support_message");
    sock.on("support_message", (payload) => {
      window.dispatchEvent(new CustomEvent("iw:support_message", { detail: payload }));
      if (typeof onMessage === "function") onMessage(payload);
    });
    return sock;
  } catch (err) {
    console.warn("Support chat socket unavailable:", err?.message || err);
    return null;
  }
}

function disconnectNotificationsSocket() {
  if (_socket) {
    _socket.disconnect();
    _socket = null;
  }
}

window.IW_disconnectSocket = disconnectNotificationsSocket;

/** Module 7 reports — Admin only. */
function canViewReports() {
  return store.user?.role === "ADMIN";
}

/** Role-permission admin screen — Admin only (backend: permission.manage). */
function canManagePermissions() {
  return store.user?.role === "ADMIN";
}

window.IW = {
  store,
  api,
  apiForm,
  saveAuthPayload,
  syncUserFromMe,
  warehouseCode,
  errorMessage,
  toast,
  formatIST,
  formatInr,
  $,
  onClick,
  requireAuth,
  isAdmin,
  isManager,
  isStaff,
  isCustomer,
  isStaffSide,
  homeHrefForRole,
  canWriteStock,
  canManageCustomers,
  canListAlerts,
  canListNotifications,
  notificationHref,
  onNotificationCreated,
  connectNotificationsSocket,
  connectOrderStatusSocket,
  connectSupportChatSocket,
  disconnectNotificationsSocket,
  canViewReports,
  canManagePermissions,
};
