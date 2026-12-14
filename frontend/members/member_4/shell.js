/* Member 4 (Shishir): shared page shell.
   Draws the same dark sidebar the driver and host panels use (driver.css),
   checks the signed-in role and gives each page small helpers. */

(() => {
  "use strict";

  const ROOT = "../../";
  const NAV = {
    driver: [
      ["Dashboard", "driver.html"], ["Profile", "profile.html"],
      ["My Vehicles", "members/member_1/vehicles.html"],
      ["My Bookings", "members/member_3/my-bookings.html"],
      ["Pre-book a Slot", "members/member_1/prebook.html"],
      ["Live Availability", "members/member_3/availability.html"],
      ["Auto-assign Slot", "members/member_2/auto-assign.html"],
      ["Parking History", "members/member_4/vehicle-history.html"],
      ["Vouchers", "members/member_2/driver-vouchers.html"], // Member 2 (Humaira)'s part
      ["Fines", "members/member_4/fines.html"],
      ["Payments", "members/member_4/payments.html"],
      ["Invoices", "members/member_1/invoices.html"], // Member 1 (Nora)'s part
      ["Reviews", "members/member_4/reviews.html"],
      ["Support", "members/member_4/support.html"],
    ],
    host: [
      // Changed by Member 2 (Humaira): Dashboard and Attendants pages moved to the frontend root (common pages).
      ["Dashboard", "host-dashboard.html"], ["Profile", "profile.html"],
      ["Parking Slots", "members/member_2/host-slots.html"],
      ["Attendants", "host-attendants.html"],
      ["Rates & Fines", "members/member_4/fines.html"],
      ["Reviews", "members/member_4/reviews.html"],
      ["Support", "members/member_4/support.html"],
      ["Vouchers", "members/member_2/host-vouchers.html"],
      ["Analytics", "members/member_2/host-analytics.html"], // Vouchers and Analytics links: Member 2 (Humaira)'s part
    ],
    admin: [
      ["Home", "index.html"], ["Profile", "profile.html"],
      ["Vehicle Approvals", "admin/vehicle-requests.html"], ["Users", "admin/users.html"],
      ["Support Tickets", "admin/support-tickets.html"],
    ],
  };
  const PANEL = { driver: "Driver Panel", host: "Host Panel", admin: "System Admin" };
  const HOME = { driver: "driver.html", host: "host-dashboard.html", admin: "index.html" };

  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
  const toDate = (iso) => new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  const when = (iso) => (iso ? toDate(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "—");
  const day = (iso) => (iso ? toDate(iso).toLocaleDateString([], { dateStyle: "medium" }) : "—");
  const money = (n, cur = "BDT") => (n == null ? "—" : `${cur} ${Number(n).toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: 2 })}`);
  const minutes = (m) => {
    if (m == null) return "—";
    const h = Math.floor(m / 60);
    return h ? `${h}h ${m % 60}m` : `${m}m`;
  };
  const stars = (value) => {
    const n = Math.round(Number(value) || 0);
    return `<span class="stars" aria-label="${n} out of 5 stars">${"★".repeat(n)}<span class="stars-off">${"★".repeat(5 - n)}</span></span>`;
  };
  const ratingBadge = (r) => (r && r.count
    ? `<span class="rating-badge">★ ${Number(r.average).toFixed(1)} <small>(${r.count})</small></span>`
    : '<span class="rating-badge is-new">No ratings yet</span>');

  async function call(path, options = {}) {
    const init = { cache: "no-store", ...options };
    if (init.body && typeof init.body !== "string") {
      init.body = JSON.stringify(init.body);
      init.headers = { "Content-Type": "application/json", ...(init.headers || {}) };
    }
    let response;
    try {
      response = await ParkingLagbeAPI.request(path, init);
    } catch {
      throw new Error("Cannot reach the server. Is the API running?");
    }
    if (response.status === 401) {
      location.replace(`${ROOT}auth.html?mode=login&next=${encodeURIComponent(location.pathname)}`);
      throw new Error("Sign in to continue.");
    }
    const data = response.status === 204 ? null : await response.json().catch(() => null);
    if (!response.ok) {
      const detail = data && data.detail;
      const text = Array.isArray(detail)
        ? detail.map((d) => String(d.msg || "").replace(/^Value error, /, "")).join(" ")
        : detail;
      throw new Error(text || `Request failed (${response.status})`);
    }
    return data;
  }

  function toast(text) {
    let node = $("m4-toast");
    if (!node) {
      node = document.createElement("div");
      node.id = "m4-toast";
      node.className = "m4-toast";
      node.setAttribute("role", "status");
      document.body.append(node);
    }
    node.textContent = text;
    node.classList.add("is-on");
    clearTimeout(node._t);
    node._t = setTimeout(() => node.classList.remove("is-on"), 2800);
  }

  function drawSidebar(role, user, activeHref) {
    $("brand-link").href = ROOT + HOME[role];
    $("side-nav").innerHTML = NAV[role].map(([label, href]) => {
      if (!href) return `<a class="nav-item is-disabled" aria-disabled="true">${esc(label)}</a>`;
      const active = href === activeHref;
      const extra = href === "profile.html" ? " data-profile-link" : "";
      return `<a class="nav-item${active ? " is-active" : ""}" href="${ROOT}${href}"${active ? ' aria-current="page"' : ""}${extra}>${esc(label)}</a>`;
    }).join("");
    $("signed-in-user").textContent = `Signed in as ${user.full_name}`;
    $("panel-name").textContent = PANEL[role];
    $("logout-button").addEventListener("click", async () => {
      await ParkingLagbeAPI.request("/api/v1/auth/logout", { method: "POST" }).catch(() => {});
      location.assign(`${ROOT}auth.html?mode=login`);
    });
  }

  /* start({ roles: ["driver"], active: "members/member_4/fines.html" }) -> user */
  async function start({ roles, active }) {
    const { user } = await call("/api/v1/auth/me");
    if (!roles.includes(user.role)) {
      location.replace(`${ROOT}index.html`);
      throw new Error("This page is not for your account.");
    }
    drawSidebar(user.role, user, active);
    document.body.dataset.role = user.role;
    return user;
  }

  window.M4 = { $, esc, when, day, money, minutes, stars, ratingBadge, call, toast, start, toDate };
})();
