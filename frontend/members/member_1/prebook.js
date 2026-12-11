/* Nora (23201263) · Module 2 F1 – slot pre-booking with pre-payment (driver). */

(() => {
  "use strict";

  const { $, esc, api, requireDriver, money, fmtTime, feeTable } = Member1;

  const form = $("window-form");
  const message = $("form-message");
  const resultBody = $("result-body");
  const resultEmpty = $("result-empty");
  const state = { vehicles: [], window: null, slots: [], quote: null, chosen: null, mine: [] };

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
      <p class="form-message" id="reserve-message" role="alert"></p>
      <div class="actions">
        <button class="btn btn-primary" id="reserve" type="button" ${state.chosen ? "" : "disabled"}>
          Reserve slot and continue to payment</button>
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
      ${fee ? feeTable(fee, "Amount due") : `<p class="notice is-warn">The fee for this booking could not be calculated.
        Register this vehicle under <a href="vehicles.html">My vehicles</a> first.</p>`}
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
      <p class="notice is-success">Payment verified. Booking #${booking.id} is
        <strong>Confirmed</strong>.<br>
        ${booking.fee ? `Paid ${esc(money(booking.fee.amount, booking.fee.currency))} by ${esc(booking.payment.method)}` : "Paid"}
        · Ref <span class="code">${esc(booking.payment.reference)}</span></p>
      <div class="actions"><button class="btn" id="book-another" type="button">Book another slot</button></div>`);
  }

  /* --------------------------------------------------------- actions / events */

  async function findSlots(body) {
    const params = new URLSearchParams({ vehicle_id: body.vehicle_id, start_at: body.start_at, end_at: body.end_at });
    const data = await api(`/api/v1/prebook/slots?${params}`);
    state.window = body;
    state.slots = data.slots;
    state.quote = data.quote;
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
      state.chosen = Number(slotButton.dataset.slot);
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
    else if (e.target.closest("#book-another")) { state.chosen = null; showEmpty(); }
  });

  async function reserve(button) {
    const note = $("reserve-message");
    note.textContent = "";
    button.disabled = true;
    try {
      const booking = await api("/api/v1/prebook", {
        method: "POST", body: JSON.stringify({ ...state.window, slot_id: state.chosen }),
      });
      booking._deadline = deadlineOf(booking);
      renderPayment(booking);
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
      await loadMine();
    } catch (error) {
      message.textContent = error.message;
    }
  }
  start();
})();
