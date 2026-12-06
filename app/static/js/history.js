/* Vehicle Parking History page logic (plain JS, talks to /api/history/*). */
(() => {
  const $ = (id) => document.getElementById(id);
  const TOKEN_KEY = "pl_token";
  const USER_KEY = "pl_user";
  const PAGE_SIZE = 20;

  const state = { vehicleId: null, kind: "all", offset: 0, total: 0 };

  // ---------- helpers ----------
  const esc = (s) =>
    String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const taka = (n) => "৳" + Number(n || 0).toLocaleString("en-US", { maximumFractionDigits: 2 });
  const fmtDT = (iso) =>
    iso ? new Date(iso).toLocaleString("en-GB", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "—";
  const fmtTime = (iso) => (iso ? new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }) : "—");
  const fmtMonth = (ym) => {
    const [y, m] = ym.split("-");
    return new Date(+y, +m - 1, 1).toLocaleString("en-GB", { month: "short", year: "numeric" });
  };
  const fmtDur = (min) => {
    if (min == null) return "—";
    const h = Math.floor(min / 60), m = min % 60;
    return h ? `${h}h ${m}m` : `${m}m`;
  };
  const ymd = (d) => {
    const p = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
  };

  const BADGE = {
    Confirmed: "bg-green-100 text-green-700", Paid: "bg-green-100 text-green-700", Completed: "bg-green-100 text-green-700",
    Pending: "bg-amber-100 text-amber-700", Active: "bg-blue-100 text-blue-700",
    Cancelled: "bg-slate-200 text-slate-600", Waived: "bg-purple-100 text-purple-700",
    Failed: "bg-red-100 text-red-700", Refunded: "bg-sky-100 text-sky-700",
  };
  const badge = (s) => `<span class="text-xs px-2 py-0.5 rounded-full font-medium ${BADGE[s] || "bg-slate-100 text-slate-600"}">${esc(s)}</span>`;

  const token = () => localStorage.getItem(TOKEN_KEY);

  async function api(path, opts = {}) {
    const res = await fetch(path, { ...opts, headers: { ...(opts.headers || {}), ...(token() ? { Authorization: `Bearer ${token()}` } : {}) } });
    if (res.status === 401) { logout(false); throw new Error("Session expired. Please login again."); }
    if (!res.ok) {
      let msg = `Request failed (${res.status})`;
      try { const j = await res.json(); if (typeof j.detail === "string") msg = j.detail; } catch (_) {}
      throw new Error(msg);
    }
    return res;
  }

  function show(view) {
    ["loginView", "listView", "detailView"].forEach((v) => $(v).classList.toggle("hidden", v !== view));
  }
  function showError(msg) {
    const el = $("globalError");
    el.textContent = msg || "";
    el.classList.toggle("hidden", !msg);
  }

  // ---------- auth ----------
  function logout(callServer = true) {
    if (callServer) fetch("/api/auth/logout", { method: "POST" }).catch(() => {});   // clears the cookie login too
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
    $("userBox").classList.add("hidden");
    $("userBox").classList.remove("flex");
    show("loginView");
  }

  async function login() {
    const err = $("loginError");
    err.classList.add("hidden");
    const body = new URLSearchParams({ username: $("email").value.trim(), password: $("password").value });
    try {
      const res = await fetch("/api/auth/login", { method: "POST", body });
      const data = await res.json();
      if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Login failed");
      localStorage.setItem(TOKEN_KEY, data.access_token);
      localStorage.setItem(USER_KEY, JSON.stringify(data.user));
      boot();
    } catch (e) {
      err.textContent = e.message;
      err.classList.remove("hidden");
    }
  }

  // ---------- vehicle list ----------
  async function loadVehicles() {
    showError("");
    show("listView");
    const grid = $("vehicleGrid");
    grid.innerHTML = '<p class="text-slate-400">Loading…</p>';
    try {
      const vehicles = await (await api("/api/history/vehicles")).json();
      if (!vehicles.length) {
        grid.innerHTML = '<p class="text-slate-500">You have no registered vehicles yet.</p>';
        return;
      }
      grid.innerHTML = vehicles.map((v) => `
        <button data-id="${v.id}" class="vehicle-card text-left bg-white border border-slate-200 rounded-xl p-4 hover:border-indigo-400 hover:shadow-sm transition">
          <div class="flex items-center justify-between">
            <span class="font-semibold">${esc(v.plate_number)}</span>
            <span class="text-xs bg-indigo-50 text-indigo-600 px-2 py-0.5 rounded-full">${esc(v.vehicle_type)}</span>
          </div>
          <div class="grid grid-cols-3 gap-2 mt-3 text-sm">
            <div><div class="text-slate-400 text-xs">Bookings</div><div class="font-medium">${v.bookings_total}</div></div>
            <div><div class="text-slate-400 text-xs">Total spent</div><div class="font-medium">${taka(v.net_spent)}</div></div>
            <div><div class="text-slate-400 text-xs">Unpaid fines</div><div class="font-medium ${v.pending_fines_amount > 0 ? "text-red-600" : ""}">${taka(v.pending_fines_amount)}</div></div>
          </div>
          <div class="text-xs text-slate-400 mt-3">Last parked: ${v.last_parked_at ? fmtDT(v.last_parked_at) : "never"}</div>
        </button>`).join("");
    } catch (e) {
      grid.innerHTML = "";
      showError(e.message);
    }
  }

  // ---------- vehicle history ----------
  function filterQuery(extra = {}) {
    const p = new URLSearchParams();
    if ($("dateFrom").value) p.set("date_from", $("dateFrom").value);
    if ($("dateTo").value) p.set("date_to", $("dateTo").value);
    Object.entries(extra).forEach(([k, v]) => p.set(k, v));
    return p.toString();
  }

  function openVehicle(id) {
    state.vehicleId = id;
    state.kind = "all";
    $("dateFrom").value = "";
    $("dateTo").value = "";
    location.hash = `#/vehicle/${id}`;
    show("detailView");
    loadHistory(true);
  }

  function setTabs() {
    document.querySelectorAll(".kind-tab").forEach((b) => {
      const on = b.dataset.kind === state.kind;
      b.className = "kind-tab px-3 py-1 rounded-md " + (on ? "bg-white shadow-sm font-medium" : "text-slate-600");
    });
  }

  async function loadHistory(reset) {
    showError("");
    $("filterError").classList.add("hidden");
    if (reset) { state.offset = 0; $("timeline").innerHTML = ""; }
    setTabs();

    const f = $("dateFrom").value, t = $("dateTo").value;
    if (f && t && f > t) {
      $("filterError").textContent = "'From' date must not be after 'To' date.";
      $("filterError").classList.remove("hidden");
      return;
    }
    try {
      const q = filterQuery({ kind: state.kind, limit: PAGE_SIZE, offset: state.offset });
      const data = await (await api(`/api/history/vehicles/${state.vehicleId}?${q}`)).json();
      $("plate").textContent = data.vehicle.plate_number;
      $("vtype").textContent = data.vehicle.vehicle_type;
      state.total = data.total;
      renderSummary(data.summary);
      renderMonthly(data.summary.monthly);
      renderTimeline(data.items, reset);
      state.offset += data.items.length;
      $("moreBtn").classList.toggle("hidden", state.offset >= state.total);
    } catch (e) {
      showError(e.message);
    }
  }

  function renderSummary(s) {
    const card = (label, value, sub, cls = "") => `
      <div class="bg-white border border-slate-200 rounded-xl p-4">
        <div class="text-xs text-slate-400">${label}</div>
        <div class="text-xl font-semibold mt-1 ${cls}">${value}</div>
        <div class="text-xs text-slate-500 mt-1">${sub}</div>
      </div>`;
    $("summary").innerHTML =
      card("Total spent", taka(s.net_spent), `Bookings ${taka(s.paid_for_bookings)} · Fines ${taka(s.paid_for_fines)}` + (s.refunded ? ` · Refunded ${taka(s.refunded)}` : "")) +
      card("Bookings", s.bookings_total, `${s.bookings_cancelled} cancelled`) +
      card("Time parked", fmtDur(s.total_parked_minutes), "actual stay (entry → exit)") +
      card("Unpaid fines", taka(s.fines_pending_amount), `${s.fines_total} fine(s) · paid ${taka(s.fines_paid_amount)} · waived ${taka(s.fines_waived_amount)}`,
           s.fines_pending_amount > 0 ? "text-red-600" : "");
  }

  function renderMonthly(rows) {
    const el = $("monthly");
    if (!rows.length) { el.innerHTML = '<p class="text-sm text-slate-400">No payments in this period.</p>'; return; }
    const max = Math.max(...rows.map((r) => r.bookings + r.fines), 1);
    el.innerHTML = rows.map((r) => {
      const wb = ((r.bookings / max) * 100).toFixed(1), wf = ((r.fines / max) * 100).toFixed(1);
      return `
      <div class="flex items-center gap-3 text-sm">
        <div class="w-20 text-slate-500 shrink-0">${fmtMonth(r.month)}</div>
        <div class="flex-1 bg-slate-100 rounded h-5 overflow-hidden flex">
          <div class="bg-indigo-500 h-5" style="width:${wb}%" title="Bookings ${taka(r.bookings)}"></div>
          <div class="bg-red-400 h-5" style="width:${wf}%" title="Fines ${taka(r.fines)}"></div>
        </div>
        <div class="w-24 text-right font-medium shrink-0">${taka(r.net)}</div>
      </div>`;
    }).join("") +
      '<div class="flex gap-4 text-xs text-slate-500 pt-1"><span><span class="inline-block w-2 h-2 bg-indigo-500 rounded-sm"></span> Bookings</span><span><span class="inline-block w-2 h-2 bg-red-400 rounded-sm"></span> Fines</span><span>Right side = net of refunds</span></div>';
  }

  const ICON = {
    booking: { c: "bg-indigo-500", t: "P" },
    fine: { c: "bg-red-500", t: "!" },
    payment: { c: "bg-emerald-500", t: "৳" },
  };

  function slotText(s) {
    if (!s) return "";
    return `${esc(s.slot_code)} · ${esc(s.area)}${s.building_name ? ", " + esc(s.building_name) : ""} · Floor ${esc(s.floor)}`;
  }

  function itemHTML(i) {
    let title = "", body = "", right = "";
    if (i.kind === "booking") {
      const b = i.booking;
      title = `Booking #${b.booking_id} ` + badge(b.booking_status);
      const actual = b.entry_time
        ? `Actual: ${fmtTime(b.entry_time)} → ${b.exit_time ? fmtTime(b.exit_time) : "still inside"} (${fmtDur(b.actual_minutes)})`
        : (b.booking_status === "Cancelled" ? "Cancelled before entry" : "No entry recorded");
      body = `
        <div>${slotText(b.slot)}</div>
        <div>Booked: ${fmtDT(b.start_time)} → ${fmtTime(b.end_time)} (${b.booked_hours}h @ ${taka(b.hourly_rate)}/h)</div>
        <div>${actual} ${b.is_overstay ? '<span class="text-red-600 font-medium">· Overstay</span>' : ""}</div>
        ${b.discount_amount ? `<div>Discount: −${taka(b.discount_amount)}</div>` : ""}
        ${b.refund_amount ? `<div>Refunded: ${taka(b.refund_amount)}</div>` : ""}
        ${b.payment_status ? `<div>Payment: ${badge(b.payment_status)}</div>` : ""}`;
      right = taka(b.total_amount);
    } else if (i.kind === "fine") {
      const f = i.fine;
      title = `Overstay fine #${f.violation_id} ` + badge(f.fine_status);
      body = `
        ${f.slot ? `<div>${slotText(f.slot)}</div>` : ""}
        <div>Overstayed by ${fmtDur(f.overstay_minutes)}${f.booking_id ? ` (booking #${f.booking_id})` : ""}</div>
        ${f.waive_reason ? `<div>Waived: ${esc(f.waive_reason)}</div>` : ""}`;
      right = taka(f.fine_amount);
    } else {
      const p = i.payment;
      title = `${p.purpose === "booking" ? "Booking" : "Fine"} payment #${p.payment_id} ` + badge(p.payment_status);
      body = `
        <div>For ${p.purpose} #${p.related_id}${p.slot_code ? " · slot " + esc(p.slot_code) : ""} · via ${esc(p.method)}</div>
        ${p.transaction_id ? `<div class="text-xs text-slate-400">Txn: ${esc(p.transaction_id)}</div>` : ""}`;
      right = taka(p.amount);
    }
    const ic = ICON[i.kind];
    return `
      <li class="ml-6">
        <span class="absolute -left-[13px] flex items-center justify-center w-6 h-6 rounded-full text-white text-xs font-bold ${ic.c}">${ic.t}</span>
        <div class="bg-white border border-slate-200 rounded-xl p-4">
          <div class="flex items-start justify-between gap-3">
            <div>
              <div class="font-medium flex items-center gap-2 flex-wrap">${title}</div>
              <div class="text-xs text-slate-400 mt-0.5">${fmtDT(i.occurred_at)}</div>
            </div>
            <div class="font-semibold whitespace-nowrap">${right}</div>
          </div>
          <div class="text-sm text-slate-600 mt-2 space-y-0.5">${body}</div>
        </div>
      </li>`;
  }

  function renderTimeline(items, reset) {
    const el = $("timeline");
    if (reset && !items.length) {
      el.innerHTML = '<li class="ml-6 text-slate-500 text-sm">No history found for this filter.</li>';
      return;
    }
    el.insertAdjacentHTML("beforeend", items.map(itemHTML).join(""));
  }

  async function exportCSV() {
    try {
      const q = filterQuery({ kind: state.kind });
      const res = await api(`/api/history/vehicles/${state.vehicleId}/export.csv?${q}`);
      const blob = await res.blob();
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `parking-history-${$("plate").textContent.replace(/\s+/g, "_")}.csv`;
      a.click();
      URL.revokeObjectURL(a.href);
    } catch (e) { showError(e.message); }
  }

  // ---------- events ----------
  $("loginBtn").addEventListener("click", login);
  $("password").addEventListener("keydown", (e) => e.key === "Enter" && login());
  $("logoutBtn").addEventListener("click", () => logout());
  $("backBtn").addEventListener("click", () => { location.hash = ""; loadVehicles(); });
  $("vehicleGrid").addEventListener("click", (e) => {
    const card = e.target.closest(".vehicle-card");
    if (card) openVehicle(Number(card.dataset.id));
  });
  $("applyBtn").addEventListener("click", () => loadHistory(true));
  $("resetBtn").addEventListener("click", () => { $("dateFrom").value = ""; $("dateTo").value = ""; loadHistory(true); });
  $("moreBtn").addEventListener("click", () => loadHistory(false));
  $("exportBtn").addEventListener("click", exportCSV);
  $("kindTabs").addEventListener("click", (e) => {
    const b = e.target.closest(".kind-tab");
    if (b) { state.kind = b.dataset.kind; loadHistory(true); }
  });
  $("presets").addEventListener("click", (e) => {
    const b = e.target.closest(".preset");
    if (!b) return;
    const now = new Date();
    const from = b.dataset.days === "year" ? new Date(now.getFullYear(), 0, 1) : new Date(now.getTime() - Number(b.dataset.days) * 864e5);
    $("dateFrom").value = ymd(from);
    $("dateTo").value = ymd(now);
    loadHistory(true);
  });

  // ---------- boot ----------
  async function boot() {
    let u = JSON.parse(localStorage.getItem(USER_KEY) || "null");
    if (!token()) {
      // Signed in on the Sign in page (cookie only)? Then pick that login up.
      try {
        const r = await fetch("/api/auth/me");
        if (!r.ok) { show("loginView"); return; }
        u = await r.json();
        localStorage.setItem(USER_KEY, JSON.stringify(u));
      } catch (_) { show("loginView"); return; }
    }
    u = u || {};
    $("userName").textContent = u.name ? `${u.name} (${u.role})` : "";
    $("userBox").classList.remove("hidden");
    $("userBox").classList.add("flex");
    const m = location.hash.match(/^#\/vehicle\/(\d+)$/);
    if (m) openVehicle(Number(m[1])); else loadVehicles();
  }
  boot();
})();
