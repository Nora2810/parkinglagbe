/* Booking Modification & Cancellation page (plain JS, talks to /api/my-bookings/*). */
(() => {
  const $ = (id) => document.getElementById(id);
  const TOKEN_KEY = "pl_token";   // same keys as the history page, so one login works on both
  const USER_KEY = "pl_user";

  const state = { scope: "upcoming", bookings: [], modId: null, canId: null, previewTimer: null, previewSeq: 0 };

  // ---------- helpers ----------
  const esc = (s) =>
    String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const taka = (n) => "৳" + Number(n || 0).toLocaleString("en-US", { maximumFractionDigits: 2 });
  const fmtDT = (iso) =>
    iso ? new Date(iso).toLocaleString("en-GB", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }) : "—";
  const fmtTime = (iso) => (iso ? new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }) : "—");
  const toInput = (iso) => (iso || "").slice(0, 16);        // "2026-12-08T10:00:00" -> value for datetime-local
  const nowInput = () => {
    const d = new Date(), p = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
  };

  const BADGE = {
    Confirmed: "bg-green-100 text-green-700", Paid: "bg-green-100 text-green-700",
    Pending: "bg-amber-100 text-amber-700", Cancelled: "bg-slate-200 text-slate-600",
    Failed: "bg-red-100 text-red-700", Refunded: "bg-sky-100 text-sky-700",
  };
  const badge = (s) => `<span class="text-xs px-2 py-0.5 rounded-full font-medium ${BADGE[s] || "bg-slate-100 text-slate-600"}">${esc(s)}</span>`;

  const token = () => localStorage.getItem(TOKEN_KEY);

  async function api(path, opts = {}) {
    const headers = { ...(opts.headers || {}) };
    if (token()) headers.Authorization = `Bearer ${token()}`;   // no token? the login cookie is sent automatically
    if (opts.json !== undefined) { headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(opts.json); }
    const res = await fetch(path, { method: opts.method || "GET", headers, body: opts.body });
    if (res.status === 401) { logout(false); throw new Error("Session expired. Please login again."); }
    let data = null;
    try { data = await res.json(); } catch (_) {}
    if (!res.ok) {
      let msg = `Request failed (${res.status})`;
      if (data && typeof data.detail === "string") msg = data.detail;
      else if (data && Array.isArray(data.detail)) msg = "Please enter a valid date and time.";
      const err = new Error(msg); err.status = res.status; throw err;
    }
    return data;
  }

  function show(view) {
    ["loginView", "listView"].forEach((v) => $(v).classList.toggle("hidden", v !== view));
  }
  function showError(msg) {
    $("globalError").textContent = msg || "";
    $("globalError").classList.toggle("hidden", !msg);
  }
  let toastTimer;
  function toast(msg, ok = true) {
    const t = $("toast");
    t.textContent = msg;
    t.className = "fixed bottom-5 left-1/2 -translate-x-1/2 z-50 px-4 py-2 rounded-lg text-sm text-white shadow-lg " + (ok ? "bg-emerald-600" : "bg-red-600");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.add("hidden"), 4500);
  }

  // ---------- auth ----------
  function logout(callServer = true) {
    if (callServer) fetch("/api/auth/logout", { method: "POST" }).catch(() => {});   // clears the cookie login too
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
    $("userBox").classList.add("hidden");
    $("userBox").classList.remove("flex");
    closeModals();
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

  // ---------- list ----------
  function setTabs() {
    document.querySelectorAll(".scope-tab").forEach((b) => {
      const on = b.dataset.scope === state.scope;
      b.className = "scope-tab px-3 py-1 rounded-md " + (on ? "bg-white shadow-sm font-medium" : "text-slate-600");
    });
  }

  async function loadBookings() {
    showError("");
    show("listView");
    setTabs();
    const list = $("bookingList");
    list.innerHTML = '<p class="text-slate-400">Loading…</p>';
    try {
      const data = await api(`/api/my-bookings?scope=${state.scope}`);
      state.bookings = data.items;
      $("policyNote").innerHTML =
        `<b>Refund policy:</b> cancel within <b>${data.refund_period_minutes} minutes</b> of booking and your pre-paid amount is refunded; ` +
        `later cancellations are not refunded. Only bookings that have not started yet can be changed or cancelled.`;
      if (!data.items.length) {
        const msg = { upcoming: "You have no upcoming bookings.", past: "No past bookings.", cancelled: "No cancelled bookings.", all: "No bookings yet." }[state.scope];
        list.innerHTML = `<div class="bg-white border border-slate-200 rounded-xl p-6 text-slate-500 text-center">${msg}</div>`;
        return;
      }
      list.innerHTML = data.items.map(cardHTML).join("");
    } catch (e) {
      list.innerHTML = "";
      showError(e.message);
    }
  }

  function cardHTML(b) {
    const s = b.slot;
    const location = `${esc(s.slot_code)} · ${esc(s.area)}${s.building_name ? ", " + esc(s.building_name) : ""} · Floor ${esc(s.floor)}`;
    const dis = (ok) => (ok ? "" : "disabled");
    const modCls = b.can_modify ? "bg-indigo-600 text-white hover:bg-indigo-700" : "bg-slate-100 text-slate-400 cursor-not-allowed";
    const canCls = b.can_cancel ? "border border-red-300 text-red-600 hover:bg-red-50" : "bg-slate-100 text-slate-400 cursor-not-allowed";
    const tip = b.locked_reason ? `title="${esc(b.locked_reason)}"` : "";

    let money = `Total <b>${taka(b.total_amount)}</b>` + (b.discount_amount ? ` <span class="text-slate-400">(discount −${taka(b.discount_amount)})</span>` : "");
    money += ` · Paid <b>${taka(b.amount_paid)}</b>`;
    if (b.payment_status) money += ` ${badge(b.payment_status)}`;
    if (b.status === "Cancelled") {
      money += b.refund_amount ? ` · <span class="text-sky-700">Refunded ${taka(b.refund_amount)}</span>` : (b.amount_paid ? ` · <span class="text-slate-500">No refund</span>` : "");
    }

    let refundLine = "";
    if (b.can_cancel && b.amount_paid > 0) {
      refundLine = b.refund_eligible
        ? `<div class="text-xs text-green-700 mt-1">Free refund until ${fmtDT(b.refund_deadline)} (${taka(b.refund_if_cancelled)} back if cancelled now)</div>`
        : `<div class="text-xs text-amber-700 mt-1">Refund period ended ${fmtDT(b.refund_deadline)} · cancelling now gives no refund</div>`;
    }
    const locked = b.locked_reason && b.status !== "Cancelled"
      ? `<div class="text-xs text-slate-500 mt-1">🔒 ${esc(b.locked_reason)}</div>` : "";
    const cancelledAt = b.status === "Cancelled" && b.cancelled_at
      ? `<div class="text-xs text-slate-500 mt-1">Cancelled on ${fmtDT(b.cancelled_at)}</div>` : "";

    return `
    <div class="bg-white border border-slate-200 rounded-xl p-4" data-booking="${b.id}">
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div class="flex items-center gap-2 flex-wrap">
            <span class="font-semibold">Booking #${b.id}</span> ${badge(b.status)}
            <span class="text-xs bg-indigo-50 text-indigo-600 px-2 py-0.5 rounded-full">${esc(b.plate_number)} · ${esc(b.vehicle_type)}</span>
          </div>
          <div class="text-sm text-slate-600 mt-2">${location}</div>
          <div class="text-sm mt-1">📅 ${fmtDT(b.start_time)} → ${fmtTime(b.end_time)} <span class="text-slate-400">(${b.duration_hours}h @ ${taka(b.hourly_rate)}/h)</span></div>
          <div class="text-sm text-slate-600 mt-1">${money}</div>
          ${refundLine}${locked}${cancelledAt}
        </div>
        <div class="flex gap-2">
          ${b.can_pay ? `<button data-action="pay" data-id="${b.id}" class="px-3 py-1.5 rounded-md text-sm bg-emerald-600 text-white hover:bg-emerald-700">Pay ${taka(b.total_amount)}</button>` : ""}
          <button data-action="modify" data-id="${b.id}" ${dis(b.can_modify)} ${tip} class="px-3 py-1.5 rounded-md text-sm ${modCls}">Change time</button>
          <button data-action="cancel" data-id="${b.id}" ${dis(b.can_cancel)} ${tip} class="px-3 py-1.5 rounded-md text-sm ${canCls}">Cancel</button>
        </div>
      </div>
    </div>`;
  }

  // ---------- modify modal ----------
  function closeModals() {
    $("modifyModal").classList.add("hidden");
    $("cancelModal").classList.add("hidden");
    state.modId = null; state.canId = null;
    clearTimeout(state.previewTimer);
  }
  const find = (id) => state.bookings.find((b) => b.id === id);

  function openModify(id) {
    const b = find(id);
    if (!b) return;
    state.modId = id;
    $("modInfo").textContent = `Booking #${b.id} · ${b.slot.slot_code} · ${b.plate_number}`;
    $("modStart").value = toInput(b.start_time);
    $("modEnd").value = toInput(b.end_time);
    $("modStart").min = nowInput();
    $("modError").classList.add("hidden");
    $("modSave").disabled = true;
    $("modPreview").innerHTML = '<span class="text-slate-400">Change the start or end time to see the new price.</span>';
    $("modifyModal").classList.remove("hidden");
  }

  function queuePreview() {
    clearTimeout(state.previewTimer);
    $("modSave").disabled = true;
    $("modError").classList.add("hidden");
    state.previewTimer = setTimeout(runPreview, 350);
  }

  async function runPreview() {
    const id = state.modId, start = $("modStart").value, end = $("modEnd").value;
    if (!id) return;
    if (!start || !end) { $("modPreview").innerHTML = '<span class="text-slate-400">Pick both start and end.</span>'; return; }
    const seq = ++state.previewSeq;
    $("modPreview").innerHTML = '<span class="text-slate-400">Checking availability…</span>';
    try {
      const p = await api(`/api/my-bookings/${id}/preview-change`, { method: "POST", json: { start_time: start, end_time: end } });
      if (seq !== state.previewSeq || state.modId !== id) return;      // a newer request replaced this one
      if (!p.valid) {
        $("modPreview").innerHTML = `<span class="${p.conflict ? "text-red-600" : "text-amber-700"}">${p.conflict ? "⛔" : "⚠"} ${esc(p.message)}</span>`;
        return;
      }
      const diff = p.difference;
      const diffTxt = diff > 0 ? `<span class="text-amber-700">${taka(diff)} more to pay</span>`
        : diff < 0 ? `<span class="text-sky-700">${taka(-diff)} credit (you paid more than the new total)</span>`
        : '<span class="text-green-700">No difference</span>';
      $("modPreview").innerHTML = `
        <div class="text-green-700 font-medium mb-1">✓ Slot is free for this time</div>
        <div>${p.hours}h · fee ${taka(p.estimated_fee)}${p.discount_amount ? ` − discount ${taka(p.discount_amount)}` : ""} = <b>${taka(p.total_amount)}</b></div>
        <div class="text-slate-600">Already paid ${taka(p.amount_paid)} · ${diffTxt}</div>`;
      $("modSave").disabled = false;
    } catch (e) {
      $("modPreview").innerHTML = `<span class="text-red-600">${esc(e.message)}</span>`;
    }
  }

  async function saveModify() {
    const id = state.modId;
    $("modSave").disabled = true;
    $("modError").classList.add("hidden");
    try {
      await api(`/api/my-bookings/${id}`, { method: "PATCH", json: { start_time: $("modStart").value, end_time: $("modEnd").value } });
      closeModals();
      toast("Booking updated.");
      await loadBookings();
    } catch (e) {
      $("modError").textContent = e.message;
      $("modError").classList.remove("hidden");
      runPreview();   // refresh the preview so the driver sees the current situation
    }
  }

  // ---------- cancel modal ----------
  async function openCancel(id) {
    const b = find(id);
    if (!b) return;
    state.canId = id;
    $("canInfo").textContent = `Booking #${b.id} · ${b.slot.slot_code} · ${fmtDT(b.start_time)}`;
    $("canError").classList.add("hidden");
    $("canConfirm").disabled = true;
    $("canPreview").className = "mt-4 text-sm rounded-lg p-3 border bg-slate-50 border-slate-200";
    $("canPreview").textContent = "Checking refund…";
    $("cancelModal").classList.remove("hidden");
    try {
      const p = await api(`/api/my-bookings/${id}/cancel-preview`);
      if (state.canId !== id) return;
      const good = p.refund_amount > 0;
      const none = p.amount_paid <= 0;
      $("canPreview").className = "mt-4 text-sm rounded-lg p-3 border " +
        (good ? "bg-green-50 border-green-200 text-green-800" : none ? "bg-slate-50 border-slate-200 text-slate-700" : "bg-amber-50 border-amber-200 text-amber-800");
      $("canPreview").textContent = p.message;
      $("canConfirm").disabled = false;
    } catch (e) {
      $("canPreview").textContent = "";
      $("canError").textContent = e.message;
      $("canError").classList.remove("hidden");
    }
  }

  async function confirmCancel() {
    const id = state.canId;
    $("canConfirm").disabled = true;
    try {
      const r = await api(`/api/my-bookings/${id}/cancel`, { method: "POST" });
      closeModals();
      toast(r.message);
      await loadBookings();
    } catch (e) {
      $("canError").textContent = e.message;
      $("canError").classList.remove("hidden");
    }
  }

  async function payBooking(id, btn) {
    btn.disabled = true;
    try {
      await api(`/api/my-bookings/${id}/pay`, { method: "POST" });
      toast("Payment received. Booking confirmed.");
      await loadBookings();
    } catch (e) {
      btn.disabled = false;
      toast(e.message, false);
    }
  }

  // ---------- events ----------
  $("loginBtn").addEventListener("click", login);
  $("password").addEventListener("keydown", (e) => e.key === "Enter" && login());
  $("logoutBtn").addEventListener("click", () => logout());
  $("refreshBtn").addEventListener("click", loadBookings);
  $("scopeTabs").addEventListener("click", (e) => {
    const b = e.target.closest(".scope-tab");
    if (b) { state.scope = b.dataset.scope; loadBookings(); }
  });
  $("bookingList").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-action]");
    if (!btn || btn.disabled) return;
    const id = Number(btn.dataset.id);
    if (btn.dataset.action === "modify") openModify(id);
    else if (btn.dataset.action === "pay") payBooking(id, btn);
    else openCancel(id);
  });
  $("modStart").addEventListener("input", queuePreview);
  $("modEnd").addEventListener("input", queuePreview);
  $("modSave").addEventListener("click", saveModify);
  $("modClose").addEventListener("click", closeModals);
  $("canClose").addEventListener("click", closeModals);
  $("canConfirm").addEventListener("click", confirmCancel);
  ["modifyModal", "cancelModal"].forEach((id) =>
    $(id).addEventListener("click", (e) => { if (e.target.id === id) closeModals(); }));   // click outside = close
  document.addEventListener("keydown", (e) => e.key === "Escape" && closeModals());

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
    loadBookings();
  }
  boot();
})();
