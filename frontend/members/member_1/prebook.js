/* Nora (23201263) · Module 2 F1 – slot pre-booking with pre-payment (driver). */

(() => {
  "use strict";

  const { $, esc, api, requireDriver, money, fmtTime, feeTable } = Member1;

  const form = $("window-form");
  const message = $("form-message");
  const resultBody = $("result-body");
  const resultEmpty = $("result-empty");
  const state = { vehicles: [], window: null, slots: [], quote: null, chosen: null, mine: [],
    voucher: null, voucherInput: "" }; // Member 2 (Humaira): voucher preview for the chosen slot

  /* ------------------------------------- Member 2 (Humaira)'s part: discount voucher */
  // The code is checked on the server when the slot is reserved; this only
  // previews the discount. A voucher belongs to the host of the chosen slot.
  function voucherBox() {
    if (!state.chosen) return "";
    const v = state.voucher;
    return `
      <div class="field" style="margin-top:14px">
        <label class="lbl" for="voucher-code">VOUCHER CODE (OPTIONAL)</label>
        <div style="display:flex;gap:8px">
          <input id="voucher-code" maxlength="20" autocomplete="off" placeholder="e.g. EID25"
            style="flex:1;text-transform:uppercase;font-family:var(--mono, monospace)" value="${esc(state.voucherInput)}">
          <button class="btn" id="voucher-apply" type="button">Apply</button>
        </div>
      </div>
      <p class="form-message" id="voucher-message" role="alert"></p>
      ${v ? `<p class="notice is-success" id="voucher-applied">Voucher <strong class="code">${esc(v.code)}</strong> (${esc(v.label)}):
        −${esc(money(v.discount_amount, v.currency))}. You pay <strong>${esc(money(v.amount, v.currency))}</strong>
        instead of ${esc(money(v.original_amount, v.currency))}.
        <button class="btn btn-sm" id="voucher-remove" type="button">Remove</button></p>` : ""}`;
  }

  function voucherNote(booking) {
    const v = booking.voucher;
    if (!v) return "";
    return `<p class="notice is-success">Voucher <strong class="code">${esc(v.code)}</strong> applied:
      −${esc(money(v.discount_amount, booking.fee ? booking.fee.currency : "BDT"))}
      (fee before voucher ${esc(money(v.original_amount, booking.fee ? booking.fee.currency : "BDT"))}).</p>`;
  }

  // Member 2 (Humaira)'s part: on the payment screen a voucher can still be put on (or taken
  // off) any unpaid booking, also ones made on the Live availability or
  // Auto-assign pages. The server works out the new amount to pay.
  function payVoucherBox(booking) {
    if (booking.status !== "pending" || !booking.fee) return "";
    return booking.voucher
      ? `<div class="actions" style="justify-content:flex-start;margin-top:6px">
          <button class="btn btn-sm" id="pay-voucher-remove" type="button" data-booking="${booking.id}">Remove voucher</button></div>
        <p class="form-message" id="pay-voucher-message" role="alert"></p>`
      : `<div class="field" style="margin-top:14px">
          <label class="lbl" for="pay-voucher-code">VOUCHER CODE (OPTIONAL)</label>
          <div style="display:flex;gap:8px">
            <input id="pay-voucher-code" maxlength="20" autocomplete="off" placeholder="e.g. EID25"
              style="flex:1;text-transform:uppercase;font-family:var(--mono, monospace)">
            <button class="btn" id="pay-voucher-apply" type="button" data-booking="${booking.id}">Apply</button>
          </div>
        </div>
        <p class="form-message" id="pay-voucher-message" role="alert"></p>`;
  }

  async function payVoucher(button, remove) {
    const id = Number(button.dataset.booking);
    const code = remove ? "" : $("pay-voucher-code").value.trim();
    if (!remove && !code) { $("pay-voucher-message").textContent = "Enter a voucher code."; return; }
    button.disabled = true;
    try {
      const booking = await api(`/api/v1/vouchers/bookings/${id}`,
        remove ? { method: "DELETE" } : { method: "POST", body: JSON.stringify({ code }) });
      booking._deadline = deadlineOf(booking);
      if (booking.status === "confirmed") renderDone(booking); // the voucher covered the whole fee
      else renderPayment(booking);
      await loadMine();
    } catch (error) {
      button.disabled = false;
      $("pay-voucher-message").textContent = error.message;
    }
  }

  async function applyVoucher() { // Member 2 (Humaira)'s part
    const code = $("voucher-code").value.trim();
    state.voucherInput = code;
    const note = $("voucher-message");
    note.textContent = "";
    if (!code) { note.textContent = "Enter a voucher code."; return; }
    const button = $("voucher-apply");
    button.disabled = true;
    try {
      state.voucher = await api("/api/v1/vouchers/check", {
        method: "POST", body: JSON.stringify({ ...state.window, slot_id: state.chosen, code }),
      });
      state.voucherInput = state.voucher.code;
      renderSlots();
    } catch (error) {
      state.voucher = null;
      renderSlots();
      $("voucher-message").textContent = error.message;
    }
  }

  /* ------------------------------------------------- 5-minute payment deadline */
  // The server says how many seconds are left; counting from our own clock
  // avoids trouble when the computer's clock is off.
  const deadlineOf = (b) => (b.payment_seconds_left == null ? null : Date.now() + b.payment_seconds_left * 1000);
  const clock = (ms) => {
    const s = Math.max(0, Math.ceil(ms / 1000));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  };
  const reloaded = new Set(); // bookings we already refreshed the list for

  function tick() {
    let reload = false;
    document.querySelectorAll("[data-deadline]").forEach((el) => {
      const left = Number(el.dataset.deadline) - Date.now();
      el.textContent = clock(left);
      if (left > 0) return;
      const id = Number(el.dataset.booking);
      if (el.id === "pay-left") renderExpired(id);
      if (!reloaded.has(id)) { reloaded.add(id); reload = true; }
    });
    if (reload) loadMine().catch(() => {});
  }
  setInterval(tick, 1000);

  /* ------------------------------------------------------------- form setup */

  function defaultWindow() {
    const start = new Date(Date.now() + 60 * 60 * 1000);
    start.setMinutes(0, 0, 0);
    const end = new Date(start.getTime() + 2 * 60 * 60 * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    $("date").value = `${start.getFullYear()}-${pad(start.getMonth() + 1)}-${pad(start.getDate())}`;
    $("date").min = $("date").value;
    $("start").value = `${pad(start.getHours())}:00`;
    $("end").value = `${pad(end.getHours())}:00`;
  }

  async function loadVehicles() {
    state.vehicles = (await api("/api/v1/vehicles")).vehicles;
    $("vehicle").innerHTML = state.vehicles.map((v) =>
      `<option value="${v.id}">${esc(v.plate)} · ${esc(v.vehicle_type)}</option>`).join("");
    $("no-vehicles").hidden = state.vehicles.length > 0;
    $("find").disabled = state.vehicles.length === 0;
  }

  async function loadAreas() {
    const data = await api("/api/v1/availability/dashboard");
    $("area").innerHTML = `<option value="">Any area</option>${data.areas.map((area) =>
      `<option value="${area.id}">${esc(area.name)}</option>`).join("")}`;
  }

  function buildWindow() {
    const date = $("date").value;
    const start = new Date(`${date}T${$("start").value}`);
    const end = new Date(`${date}T${$("end").value}`);
    if (!$("vehicle").value) throw new Error("Choose a vehicle.");
    if (!date || Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) throw new Error("Choose a date, start and end time.");
    if (end.getTime() === start.getTime()) throw new Error("End time must be after the start time.");
    if (end < start) end.setDate(end.getDate() + 1); // e.g. 23:00 → 01:00 ends next day
    if (start <= new Date()) throw new Error("Start time must be in the future.");
    return { vehicle_id: Number($("vehicle").value), start_at: start.toISOString(), end_at: end.toISOString() };
  }

  /* ------------------------------------------------------------ result panel */

  function show(title, html) {
    $("result-title").textContent = title;
    resultEmpty.hidden = true;
    resultBody.hidden = false;
    resultBody.innerHTML = html;
  }

  function showEmpty() {
    $("result-title").textContent = "2 · Choose a slot";
    resultBody.hidden = true;
    resultEmpty.hidden = false;
  }

  function renderSlots() {
    const { slots, quote } = state;
    const vehicle = state.vehicles.find((v) => v.id === state.window.vehicle_id);
    if (!slots.length) {
      show("2 · Choose a slot", `
        <p class="notice is-warn">No free ${esc(vehicle.vehicle_type)} slot is available for that time.
          Try a different time window.</p>`);
      return;
    }
    const byArea = new Map();
    slots.forEach((s) => {
      if (!byArea.has(s.area_id)) byArea.set(s.area_id, { name: s.area_name, address: s.address, slots: [] });
      byArea.get(s.area_id).slots.push(s);
    });
    show("2 · Choose a slot", `
      <p class="lbl">FEE ESTIMATE</p>
      ${feeTable(quote, "Estimated total")}
      ${[...byArea.values()].map((a) => `
        <div class="area-block">
          <p class="area-title"><span>${esc(a.name)}</span><span class="muted">${a.slots.length} free</span></p>
          <div class="slot-grid">${a.slots.map((s) => `
            <button type="button" class="slot-pick ${s.id === state.chosen ? "is-on" : ""}" data-slot="${s.id}"
              aria-pressed="${s.id === state.chosen}">
              <span class="code">${esc(s.code)}</span><small>Floor ${esc(s.floor)}</small>
            </button>`).join("")}</div>
        </div>`).join("")}
      ${voucherBox() /* Member 2 (Humaira)'s part: voucher box */}
      <p class="form-message" id="reserve-message" role="alert"></p>
      <div class="actions">
        <button class="btn btn-primary" id="reserve" type="button" ${state.chosen ? "" : "disabled"}>
          Reserve slot and continue to payment${/* Member 2 (Humaira)'s part */ state.voucher ? ` (${esc(money(state.voucher.amount, state.voucher.currency))})` : ""}</button>
      </div>
      <p class="muted">After you reserve, you have 5 minutes to pay or the booking is cancelled.</p>`);
  }

  function renderPayment(booking) {
    const fee = booking.fee;
    show("3 · Pre-payment", `
      <div class="summary">
        <span class="code">${esc(booking.slot_code)}</span>
        <div class="summary-meta">
          <strong>${esc(booking.area_name)} · Floor ${esc(booking.floor)}</strong>
          <span>${esc(booking.vehicle_plate)}</span>
          <span>${esc(fmtTime(booking.start_at))} – ${esc(fmtTime(booking.end_at))}</span>
        </div>
      </div>
      <p><span class="pill is-pending">Pending</span>
        <span class="muted"> Booking #${booking.id} is held for you for 5 minutes.</span></p>
      ${booking._deadline ? `<p class="notice is-warn" id="pay-timer">Pay within
        <strong class="timer" id="pay-left" data-booking="${booking.id}" data-deadline="${booking._deadline}">${esc(clock(booking._deadline - Date.now()))}</strong>
        or this booking is cancelled and the slot is released.</p>` : ""}
      ${fee ? feeTable(fee, /* Member 2 (Humaira)'s part */ booking.voucher ? "Amount due (after voucher)" : "Amount due") : `<p class="notice is-warn">The fee for this booking could not be calculated.
        Register this vehicle under <a href="vehicles.html">My vehicles</a> first.</p>`}
      ${voucherNote(booking) /* Member 2 (Humaira)'s part */}
      ${payVoucherBox(booking) /* Member 2 (Humaira)'s part: voucher on the payment screen */}
      <div class="field" style="margin-top:14px">
        <span class="lbl">PAYMENT METHOD</span>
        <div class="seg" id="methods" role="radiogroup" aria-label="Payment method">
          <button type="button" role="radio" data-method="Card" aria-checked="true" class="is-on">Card</button>
          <button type="button" role="radio" data-method="Online" aria-checked="false">Online (incl. bKash)</button>
        </div>
      </div>
      <p class="muted">You will pay on the secure payment gateway page (Card, or Online incl. bKash). If the gateway is not set up on this server, the payment is simulated.</p>
      <p class="form-message" id="pay-message" role="alert"></p>
      <div class="actions">
        <button class="btn btn-primary" id="pay" type="button" data-booking="${booking.id}" data-method="Card"
          ${fee ? "" : "disabled"}>Pay ${fee ? esc(money(fee.amount, fee.currency)) : ""}</button>
      </div>`);
  }

  function renderExpired(id) {
    show("Payment time ran out", `
      <p class="notice is-warn">You did not pay within 5 minutes, so booking #${id} was
        <strong>cancelled</strong> and the slot is free again.</p>
      <div class="actions"><button class="btn btn-primary" id="book-another" type="button">Book again</button></div>`);
  }

  function renderDone(booking) {
    show("Booking confirmed", `
      <div class="summary">
        <span class="code">${esc(booking.slot_code)}</span>
        <div class="summary-meta">
          <strong>${esc(booking.area_name)} · Floor ${esc(booking.floor)}</strong>
          <span>${esc(booking.vehicle_plate)}</span>
          <span>${esc(fmtTime(booking.start_at))} – ${esc(fmtTime(booking.end_at))}</span>
        </div>
      </div>
      <p class="notice is-success">${/* Member 2 (Humaira)'s part: voucher paid it all */ booking.payment.method === "Voucher" ? "Nothing to pay." : "Payment verified."} Booking #${booking.id} is
        <strong>Confirmed</strong>.<br>
        ${/* Member 2 (Humaira)'s part */ booking.payment.method === "Voucher" ? `The voucher covered the whole fee`
          : booking.fee ? `Paid ${esc(money(booking.fee.amount, booking.fee.currency))} by ${esc(booking.payment.method)}` : "Paid"}
        · Ref <span class="code">${esc(booking.payment.reference)}</span></p>
      ${voucherNote(booking) /* Member 2 (Humaira)'s part */}
      <div class="actions"><button class="btn" id="book-another" type="button">Book another slot</button></div>`);
  }

  /* --------------------------------------------------------- actions / events */

  async function findSlots(body) {
    const params = new URLSearchParams({ vehicle_id: body.vehicle_id, start_at: body.start_at, end_at: body.end_at });
    if ($("area").value) params.set("area_id", $("area").value);
    const data = await api(`/api/v1/prebook/slots?${params}`);
    state.window = body;
    state.slots = data.slots;
    state.quote = data.quote;
    state.voucher = null; // Member 2 (Humaira)'s part: a new time window changes the fee, apply the voucher again
    if (!state.slots.some((s) => s.id === state.chosen)) state.chosen = null;
    renderSlots();
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    message.textContent = "";
    let body;
    try { body = buildWindow(); } catch (error) { message.textContent = error.message; return; }
    const button = $("find");
    button.disabled = true;
    state.chosen = null;
    try {
      await findSlots(body);
    } catch (error) {
      message.textContent = error.message;
      showEmpty();
    } finally {
      button.disabled = state.vehicles.length === 0;
    }
  });

  resultBody.addEventListener("click", async (e) => {
    const slotButton = e.target.closest("[data-slot]");
    if (slotButton) {
      const slot = Number(slotButton.dataset.slot);
      if (slot !== state.chosen) state.voucher = null; // Member 2 (Humaira)'s part: vouchers depend on the slot's host
      state.chosen = slot;
      renderSlots();
      return;
    }
    // Member 2 (Humaira)'s part: voucher Apply / Remove buttons
    if (e.target.closest("#voucher-apply")) { await applyVoucher(); return; }
    if (e.target.closest("#pay-voucher-apply")) { await payVoucher(e.target.closest("#pay-voucher-apply"), false); return; }
    if (e.target.closest("#pay-voucher-remove")) { await payVoucher(e.target.closest("#pay-voucher-remove"), true); return; }
    if (e.target.closest("#voucher-remove")) {
      state.voucher = null;
      state.voucherInput = "";
      renderSlots();
      return;
    }
    const methodButton = e.target.closest("#methods [data-method]");
    if (methodButton) {
      $("methods").querySelectorAll("button").forEach((b) => {
        const on = b === methodButton;
        b.classList.toggle("is-on", on);
        b.setAttribute("aria-checked", String(on));
      });
      $("pay").dataset.method = methodButton.dataset.method;
      return;
    }
    if (e.target.closest("#reserve")) await reserve(e.target.closest("#reserve"));
    else if (e.target.closest("#pay")) await pay(e.target.closest("#pay"));
    else if (e.target.closest("#book-another")) { state.chosen = null; state.voucher = null; state.voucherInput = ""; showEmpty(); } // voucher reset: Member 2 (Humaira)'s part
  });

  // Member 2 (Humaira)'s part: voucher code box (typing a new code clears the old preview, Enter applies)
  resultBody.addEventListener("input", (e) => {
    if (e.target.id !== "voucher-code") return;
    state.voucherInput = e.target.value;
    if (state.voucher && e.target.value.trim().toUpperCase() !== state.voucher.code) {
      state.voucher = null; // typed a different code: it must be applied again
      $("voucher-applied")?.remove();
    }
  });

  resultBody.addEventListener("keydown", (e) => {
    if (e.target.id === "voucher-code" && e.key === "Enter") { e.preventDefault(); applyVoucher(); }
    if (e.target.id === "pay-voucher-code" && e.key === "Enter") { e.preventDefault(); $("pay-voucher-apply").click(); }
  });

  async function reserve(button) {
    const note = $("reserve-message");
    note.textContent = "";
    button.disabled = true;
    try {
      // Member 2 (Humaira)'s part: send the typed voucher code; the server checks it again and applies it.
      const voucherCode = (state.voucherInput || "").trim() || null;
      const booking = await api("/api/v1/prebook", {
        method: "POST", body: JSON.stringify({ ...state.window, slot_id: state.chosen, voucher_code: voucherCode }),
      });
      booking._deadline = deadlineOf(booking);
      state.voucher = null; // Member 2 (Humaira)'s part (to the end of this block)
      state.voucherInput = "";
      if (booking.status === "confirmed") renderDone(booking); // the voucher covered the whole fee
      else renderPayment(booking);
      await loadMine();
      loadVehicles().catch(() => {}); // refresh upcoming-booking counts
    } catch (error) {
      note.textContent = error.message;
      button.disabled = false;
      if (error.status === 409) { // someone took it first: refresh the free slots
        state.chosen = null;
        try { await findSlots(state.window); $("reserve-message").textContent = error.message; } catch { /* keep message */ }
      }
    }
  }

  async function pay(button) {
    const note = $("pay-message");
    note.textContent = "";
    button.disabled = true;
    try {
      // Member 4 (Module 4): Card/Online go through the payment gateway sandbox (shurjoPay or
      // SSLCommerz) when one is set up on the server; otherwise the simulated payment below is used.
      const start = await api("/api/v1/payments/start", {
        method: "POST",
        body: JSON.stringify({ kind: "booking", ref_id: Number(button.dataset.booking), method: button.dataset.method }),
      });
      if (start.gateway_url) { location.assign(start.gateway_url); return; }
      const booking = await api(`/api/v1/prebook/${button.dataset.booking}/pay`, {
        method: "POST", body: JSON.stringify({ method: button.dataset.method }),
      });
      renderDone(booking);
      await loadMine();
    } catch (error) {
      note.textContent = error.message;
      button.disabled = false;
      if (error.status === 409) loadMine().catch(() => {}); // e.g. the 5 minutes ran out
    }
  }

  /* ------------------------------------------------------- my upcoming bookings */

  function renderMine() {
    $("mine-count").textContent = state.mine.length ? `${state.mine.length} booking${state.mine.length === 1 ? "" : "s"}` : "";
    $("mine-empty").hidden = state.mine.length > 0;
    $("mine-list").innerHTML = state.mine.map((b) => `
      <li class="booking">
        <div class="booking-meta">
          <span><span class="code">${esc(b.slot_code)}</span> · ${esc(b.area_name)} · Floor ${esc(b.floor)}</span>
          <span>${esc(b.vehicle_plate)} · ${esc(fmtTime(b.start_at))} – ${esc(fmtTime(b.end_at))}</span>
          <span class="muted">${b.fee ? esc(money(b.fee.amount, b.fee.currency)) : "Fee unavailable"}
            ${/* Member 2 (Humaira)'s part */ b.voucher ? ` · voucher ${esc(b.voucher.code)} (−${esc(money(b.voucher.discount_amount, b.fee ? b.fee.currency : "BDT"))})` : ""}
            ${b.payment.status === "paid" ? ` · paid by ${esc(b.payment.method)}` : ""}</span>
        </div>
        <div>
          <span class="pill is-${esc(b.status)}">${b.status === "confirmed" ? "Confirmed" : "Pending"}</span>
          ${b.status === "pending" ? `<button class="btn btn-sm btn-primary" type="button" data-resume="${b.id}">Pay now</button>` : ""}
          ${b._deadline ? `<span class="muted timer-note">Pay within <strong class="timer" data-booking="${b.id}"
            data-deadline="${b._deadline}">${esc(clock(b._deadline - Date.now()))}</strong></span>` : ""}
        </div>
      </li>`).join("");
  }

  $("mine-list").addEventListener("click", (e) => {
    const id = e.target.closest("[data-resume]")?.dataset.resume;
    if (!id) return;
    renderPayment(state.mine.find((b) => b.id === Number(id)));
    $("result").scrollIntoView({ behavior: "smooth", block: "start" });
  });

  async function loadMine() {
    state.mine = (await api("/api/v1/prebook/mine")).bookings;
    state.mine.forEach((b) => { b._deadline = deadlineOf(b); });
    renderMine();
  }

  async function start() {
    if (!(await requireDriver(message))) return;
    defaultWindow();
    try {
      await loadVehicles();
      await loadAreas();
      await loadMine();
      const query = new URLSearchParams(location.search);
      if (query.has("vehicle_id") && query.has("area_id") && query.has("start_time") && query.has("end_time")) {
        const vehicleId = String(Number(query.get("vehicle_id")));
        const areaId = String(Number(query.get("area_id")));
        if (state.vehicles.some((vehicle) => String(vehicle.id) === vehicleId)
            && [...$("area").options].some((option) => option.value === areaId)) {
          $("vehicle").value = vehicleId;
          $("area").value = areaId;
          const startTime = query.get("start_time");
          const endTime = query.get("end_time");
          if (/^\d{2}:\d{2}$/.test(startTime) && /^\d{2}:\d{2}$/.test(endTime)) {
            const now = new Date();
            const [hours, minutes] = startTime.split(":").map(Number);
            const date = new Date(now.getFullYear(), now.getMonth(), now.getDate(), hours, minutes);
            if (date <= now) date.setDate(date.getDate() + 1);
            const pad = (value) => String(value).padStart(2, "0");
            $("date").value = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
            $("date").min = $("date").value;
            $("start").value = startTime;
            $("end").value = endTime;
            const areaName = $("area").selectedOptions[0]?.textContent || "your saved area";
            message.textContent = `Preset loaded for ${areaName}. Find free slots to check availability.`;
          }
        }
      }
      // Member 2 (Humaira)'s part: "Pay" on the Live availability / Auto-assign pages opens
      // prebook.html?pay=<booking id> straight at that booking's payment screen.
      const payId = Number(new URLSearchParams(location.search).get("pay"));
      const toPay = payId ? state.mine.find((b) => b.id === payId) : null;
      if (toPay) {
        if (toPay.status === "confirmed") renderDone(toPay); else renderPayment(toPay);
        $("result").scrollIntoView({ behavior: "smooth", block: "start" });
      }
    } catch (error) {
      message.textContent = error.message;
    }
  }
  start();
})();
