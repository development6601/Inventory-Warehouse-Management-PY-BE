(async function () {
  if (!window.IW || !IW.requireAuth()) return;

  const {
    store,
    api,
    toast,
    errorMessage,
    syncUserFromMe,
    isCustomer,
    isStaffSide,
    homeHrefForRole,
    canListNotifications,
    connectNotificationsSocket,
    disconnectNotificationsSocket,
  } = IW;

  // Retry once on network/timeout (status 0) — do NOT wipe a valid refresh token.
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
    location.href = "login.html?next=support-chat.html";
    return;
  }
  syncUserFromMe(me.data);
  if (!store.user || !store.user.name) {
    toast("Could not load your profile. Please sign in again.", "error");
    store.clearSession();
    location.href = "login.html?next=support-chat.html";
    return;
  }

  const page = document.body.dataset.page || "dashboard";
  const user = store.user;
  const role = user.role;
  const customer = isCustomer();
  const staffSide = isStaffSide();

  // Keep shoppers out of ops pages (and staff out of customer-only pages if needed).
  const staffOnlyPages = new Set([
    "dashboard",
    "warehouses",
    "users",
    "permissions",
    "categories",
    "products",
    "units",
    "inventory",
    "transfers",
    "transactions",
    "reports",
    "customers",
  ]);
  const customerOnlyPages = new Set(["store", "cart", "order-success", "order-cancel"]);

  if (customer && staffOnlyPages.has(page)) {
    location.href = homeHrefForRole("CUSTOMER");
    return;
  }
  if (staffSide && customerOnlyPages.has(page)) {
    location.href = homeHrefForRole(role);
    return;
  }
  // Orders + notifications + support chat are shared pages (role-filtered content).

  const showNotifs = canListNotifications();

  const staffLinks = [
    { href: "index.html", label: "Dashboard", key: "dashboard" },
    { href: "warehouses.html", label: "Warehouses", key: "warehouses" },
    { href: "users.html", label: "Users", key: "users", adminOnly: true },
    // Admin creates/manages shoppers here (no public register).
    { href: "customers.html", label: "Customers", key: "customers", adminOnly: true },
    { href: "permissions.html", label: "Permissions", key: "permissions", adminOnly: true },
    { href: "categories.html", label: "Categories", key: "categories" },
    { href: "products.html", label: "Products", key: "products" },
    { href: "units.html", label: "Units", key: "units" },
    { href: "inventory.html", label: "Inventory", key: "inventory" },
    { href: "transfers.html", label: "Transfers", key: "transfers" },
    { href: "transactions.html", label: "History", key: "transactions" },
    { href: "orders.html", label: "Orders", key: "orders" },
    { href: "support-chat.html", label: "Support chat", key: "support-chat" },
    {
      href: "notifications.html",
      label: "Notifications",
      key: "notifications",
      notifOnly: true,
      badgeId: "navNotifBadge",
    },
    { href: "reports.html", label: "Reports", key: "reports", adminOnly: true },
    { href: "profile.html", label: "My profile", key: "profile" },
  ];

  const customerLinks = [
    { href: "store.html", label: "Store", key: "store" },
    { href: "cart.html", label: "Cart", key: "cart", badgeId: "navCartBadge" },
    { href: "orders.html", label: "My orders", key: "orders" },
    { href: "support-chat.html", label: "Support chat", key: "support-chat" },
    {
      href: "notifications.html",
      label: "Notifications",
      key: "notifications",
      notifOnly: true,
      badgeId: "navNotifBadge",
    },
    { href: "profile.html", label: "My profile", key: "profile" },
  ];

  const links = (customer ? customerLinks : staffLinks).filter((l) => {
    if (l.adminOnly && role !== "ADMIN") return false;
    if (l.notifOnly && !showNotifs) return false;
    // Customers nav is always shown for Admin; Manager/Staff may 403 until permission granted.
    if (l.staffCustomers && !(role === "ADMIN" || role === "MANAGER" || role === "STAFF")) {
      return false;
    }
    return true;
  });

  const shell = document.createElement("div");
  shell.className = "app";
  const warehouseLine = customer
    ? "Shop by warehouse"
    : user.warehouse?.warehouse_code
      ? "WH " + user.warehouse.warehouse_code
      : "No warehouse";
  shell.innerHTML = `
    <div class="mobile-bar">
      <div class="brand">Inventory Works</div>
      <button type="button" class="menu-btn" id="shellMenuBtn" aria-label="Open menu">Menu</button>
    </div>
    <div class="sidebar-backdrop" id="shellBackdrop"></div>
    <aside class="sidebar" id="shellSidebar">
      <div class="logo">Inventory Works</div>
      <nav>
        ${links
          .map((l) => {
            const badge = l.badgeId
              ? `<span class="nav-badge hidden" id="${l.badgeId}">0</span>`
              : "";
            return `<a class="nav-link ${page === l.key ? "active" : ""}" href="${l.href}"><span>${l.label}</span>${badge}</a>`;
          })
          .join("")}
      </nav>
      <div class="user-box">
        <strong>${user.name || "User"}</strong>
        <span>${user.role_name || user.role}</span>
        <span>${warehouseLine}</span>
        <div style="margin-top:0.7rem;display:grid;gap:0.35rem">
          <button type="button" class="danger sm" id="shellLogout">Sign out</button>
        </div>
      </div>
    </aside>
    <div class="content" id="appContent"></div>
  `;

  const pageContent = document.getElementById("page");
  document.body.prepend(shell);
  if (pageContent) document.getElementById("appContent").appendChild(pageContent);

  const sidebar = document.getElementById("shellSidebar");
  const backdrop = document.getElementById("shellBackdrop");
  function closeMenu() {
    sidebar.classList.remove("open");
    backdrop.classList.remove("open");
  }
  function openMenu() {
    sidebar.classList.add("open");
    backdrop.classList.add("open");
  }
  document.getElementById("shellMenuBtn").onclick = () => {
    if (sidebar.classList.contains("open")) closeMenu();
    else openMenu();
  };
  backdrop.onclick = closeMenu;
  sidebar.querySelectorAll("a.nav-link").forEach((a) => {
    a.addEventListener("click", closeMenu);
  });

  async function refreshNotifBadge() {
    if (!showNotifs) return;
    const badge = document.getElementById("navNotifBadge");
    if (!badge) return;
    const r = await api("GET", "/api/v1/notifications?page_size=1&unread_only=true");
    if (!r.ok) {
      badge.classList.add("hidden");
      return;
    }
    const count = r.data.unread_count ?? r.data.total ?? 0;
    if (count > 0) {
      badge.textContent = count > 99 ? "99+" : String(count);
      badge.classList.remove("hidden");
    } else {
      badge.classList.add("hidden");
    }
  }

  async function refreshCartBadge() {
    if (!customer) return;
    const badge = document.getElementById("navCartBadge");
    if (!badge) return;
    const r = await api("GET", "/api/v1/cart");
    if (!r.ok) {
      badge.classList.add("hidden");
      return;
    }
    const count = Number(r.data.items_count ?? (r.data.items || []).length);
    if (count > 0) {
      badge.textContent = count > 99 ? "99+" : String(Math.round(count));
      badge.classList.remove("hidden");
    } else {
      badge.classList.add("hidden");
    }
  }

  window.IW_refreshNotifBadge = refreshNotifBadge;
  window.IW_refreshCartBadge = refreshCartBadge;

  document.getElementById("shellLogout").onclick = async () => {
    disconnectNotificationsSocket();
    if (store.refresh) {
      await api("POST", "/api/v1/auth/logout", {
        body: { refresh_token: store.refresh },
      });
    }
    store.clearSession();
    location.href = "login.html";
  };

  if (showNotifs) {
    await refreshNotifBadge();
    await connectNotificationsSocket();
    window.addEventListener("iw:notification", () => {
      refreshNotifBadge();
    });
  }
  if (customer) {
    await refreshCartBadge();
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
