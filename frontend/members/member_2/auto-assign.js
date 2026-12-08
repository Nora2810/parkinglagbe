/* Humaira (23201567) · Module 2 F2 – auto-assignment of the nearest slot (driver). */

(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);

  const form = $("assign-form");
  const message = $("form-message");
  const resultEmpty = $("result-empty");
  const resultBody = $("result-body");
  const state = { vehicles: [], lastRequest: null, preview: null, selectedId: null };

  async function api(path, options = {}) {
    let response;
    try {
      response = await ParkingLagbeAPI.request(path, {
        headers: { "Content-Type": "application/json" }, cache: "no-store", ...options,
      });
    } catch {
      throw new Error("Cannot reach the server. Is the API running?");
    }
    if (response.status === 401) {
      location.assign(`../../auth.html?mode=login&next=${encodeURIComponent(location.pathname)}`);
      throw new Error("Sign in to continue.");
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = data.detail;
      const text = Array.isArray(detail)
        ? detail.map((d) => (d.msg || "Invalid value").replace(/^Value error, /, "")).join(" ")
        : typeof detail === "string" ? detail : detail?.message;
      throw new Error(text || `Request failed (${response.status})`);
    }
    return data;
  }

  /* ------------------------------------------------------------- form setup */

  // The driver books with one of their own admin-approved vehicles; its type
  // decides which slots are searched.
  async function loadVehicles() {
    const select = $("vehicle");
    const data = await api("/api/v1/vehicles");
    state.vehicles = data.vehicles || [];
    select.disabled = state.vehicles.length === 0;
    select.innerHTML = state.vehicles.length
      ? state.vehicles.map((v) => `<option value="${v.id}">${esc(v.plate)} · ${esc(v.vehicle_type)}</option>`).join("")
      : '<option value="">No approved vehicles yet</option>';
    if (!state.vehicles.length) {
      $("vehicle-hint").innerHTML = 'You need a vehicle approved by the admin first. <a href="../member_1/vehicles.html">Add one under My vehicles</a>.';
    }
  }
  const chosenVehicle = () => state.vehicles.find((v) => String(v.id) === $("vehicle").value);
  $("vehicle").addEventListener("change", () => {
    // A different vehicle may need a different slot type: search again.
    if (state.preview) { state.preview = null; state.selectedId = null; resultBody.hidden = true; resultEmpty.hidden = false; }
  });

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

  // Place names for typing suggestions (the driver can still type anything).
  async function loadAreas() {
    const areas = await api("/api/v1/auto-assign/areas");
    $("location-suggestions").innerHTML = areas.map((a) =>
      `<option value="${esc(a.name)}">${esc(a.address || "")}</option>`).join("");
  }

  // Current location via map/GPS is inactive for now; the button stays disabled.

  function buildRequest() {
    const date = $("date").value;
    const start = new Date(`${date}T${$("start").value}`);
    const end = new Date(`${date}T${$("end").value}`);
    const place = $("location").value.trim();
    const vehicle = chosenVehicle();
    if (!vehicle) { $("vehicle").focus(); throw new Error("Choose one of your approved vehicles. Add one under My vehicles."); }
    if (place.length < 2) { $("location").focus(); throw new Error("Type a preferred location, e.g. Dhanmondi."); }
    if (!date || Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) throw new Error("Choose a date, start and end time.");
    if (end.getTime() === start.getTime()) throw new Error("End time must be after the start time.");
    if (end < start) end.setDate(end.getDate() + 1); // e.g. 23:00 → 01:00 ends next day
    if (start <= new Date()) throw new Error("Start time must be in the future.");
    return {
      location: place, vehicle_type: vehicle.vehicle_type, vehicle_id: vehicle.id,
      start_at: start.toISOString(), end_at: end.toISOString(),
    };
  }

  /* ---------------------------------------------------------------- results */

  const fmtTime = (iso) => new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const distance = (km) => (km === null || km === undefined ? "" : ` · ${km < 1 ? `${Math.round(km * 1000)} m` : `${km.toFixed(1)} km`} away`);

  function slotCard(slot) {
    return `
      <div class="slot-card">
        <span class="slot-code">${esc(slot.code)}</span>
        <div class="slot-meta">
          <strong>${esc(slot.area_name)} · Floor ${esc(slot.floor)}</strong>
          <span>${esc(slot.type)} slot${distance(slot.distance_km)}</span>
          ${slot.address ? `<span>${esc(slot.address)}</span>` : ""}
        </div>
      </div>`;
  }

  function showResult(html) {
    resultEmpty.hidden = true;
    resultBody.hidden = false;
    resultBody.innerHTML = html;
  }

  const distanceText = (km) => distance(km).replace(" · ", "");

  // The nearest slot is suggested, but the driver can pick any listed slot.
  function spotItem(s, data, showArea = false) {
    const nearest = s.id === data.slot.id;
    const picked = s.id === state.selectedId;
    return `
      <li>
        <button type="button" class="spot ${picked ? "is-picked" : ""}" data-slot-id="${s.id}"
          role="radio" aria-checked="${picked}">
          <span><span class="code">${esc(s.code)}</span>${showArea ? ` · ${esc(s.area_name)}` : ""} · Floor ${esc(s.floor)}${nearest ? `<span class="tag tag-soft">Nearest</span>` : ""}${picked ? `<span class="tag">Selected</span>` : ""}
            ${s.address ? `<small>${esc(s.address)}</small>` : ""}</span>
          <span class="muted">${distanceText(s.distance_km)}</span>
        </button>
      </li>`;
  }

  function renderPreview(data) {
    state.preview = data;
    state.selectedId = state.selectedId && [...data.available, ...data.nearby].some((s) => s.id === state.selectedId)
      ? state.selectedId : data.slot.id;
    const all = [...data.available, ...data.nearby];
    const picked = all.find((s) => s.id === state.selectedId) || data.slot;
    const places = data.matched_areas.join(", ");
    const type = esc(data.slot.type.toUpperCase());
    showResult(`
      ${slotCard(picked)}
      <p class="notice ${data.fallback ? "is-fallback" : ""}">${esc(data.message)}</p>
      <p class="muted pick-hint">Nearest slot is selected for you. Tap any other slot below to choose it instead.</p>
      <div class="spots-head">
        <p class="lbl">FREE ${type} SLOTS IN ${esc(places.toUpperCase())}</p>
        <span class="muted">${data.available.length} available</span>
      </div>
      ${data.available.length
        ? `<ul class="alts" role="radiogroup" aria-label="Slots in ${esc(places)}">${data.available.map((s) => spotItem(s, data)).join("")}</ul>`
        : `<p class="muted">None free for this vehicle type and time.</p>`}
      ${data.nearby.length ? `
        <div class="spots-head">
          <p class="lbl">NEARBY, WITHIN ${esc(data.radius_km)} KM</p>
          <span class="muted">${data.nearby.length} available</span>
        </div>
        <ul class="alts" role="radiogroup" aria-label="Nearby slots">${data.nearby.map((s) => spotItem(s, data, true)).join("")}</ul>` : ""}
      <div class="actions"><button class="btn btn-primary" id="confirm" type="button">Book ${esc(picked.code)}</button></div>`);
    $("confirm").addEventListener("click", confirmBooking);
  }

  resultBody.addEventListener("click", (e) => {
    const button = e.target.closest("[data-slot-id]");
    if (!button || !state.preview) return;
    state.selectedId = Number(button.dataset.slotId);
    renderPreview(state.preview);
    resultBody.querySelector(`[data-slot-id="${state.selectedId}"]`)?.focus();
  });

  async function confirmBooking() {
    const button = $("confirm");
    button.disabled = true;
    message.textContent = "";
    const body = { ...state.lastRequest };
    // Picked a slot other than the suggested nearest one: book exactly that slot.
    if (state.selectedId && state.selectedId !== state.preview?.slot.id) body.slot_id = state.selectedId;
    try {
      const booking = await api("/api/v1/auto-assign/book", { method: "POST", body: JSON.stringify(body) });
      state.preview = null;
      showResult(`
        ${slotCard(booking.slot)}
        <p class="notice is-success">Booking #${booking.id} created for ${esc(booking.vehicle_plate)},
          ${esc(fmtTime(booking.start_at))} – ${esc(fmtTime(booking.end_at))}.
          Status: <strong>Pending</strong> until the pre-payment is verified.</p>
        ${body.slot_id || booking.fallback ? `<p class="notice ${body.slot_id ? "" : "is-fallback"}">${esc(booking.message)}</p>` : ""}`);
    } catch (error) {
      message.textContent = error.message;
      button.disabled = false;
    }
  }

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    message.textContent = "";
    let body;
    try { body = buildRequest(); } catch (error) { message.textContent = error.message; return; }
    const button = $("preview");
    button.disabled = true;
    try {
      state.lastRequest = body;
      state.selectedId = null;
      renderPreview(await api("/api/v1/auto-assign/preview", { method: "POST", body: JSON.stringify(body) }));
    } catch (error) {
      message.textContent = error.message;
      resultBody.hidden = true;
      resultEmpty.hidden = false;
    } finally {
      button.disabled = false;
    }
  });

  /* --------------------------------------------------------- driver access */

  async function start() {
    const userNode = $("signed-in-user");
    try {
      const response = await ParkingLagbeAPI.request("/api/v1/auth/me", { cache: "no-store" });
      if (!response.ok) {
        location.assign(`../../auth.html?mode=login&next=${encodeURIComponent(location.pathname)}`);
        return;
      }
      const { user } = await response.json();
      if (user.role !== "driver") { location.assign("../../index.html"); return; }
      userNode.textContent = `${user.full_name} · Driver`;
    } catch {
      userNode.textContent = "Account service unavailable";
      message.textContent = "Cannot reach the server. Is the API running?";
      return;
    }
    $("logout-button").addEventListener("click", async () => {
      await ParkingLagbeAPI.request("/api/v1/auth/logout", { method: "POST" });
      location.assign("../../index.html");
    });
    defaultWindow();
    try { await Promise.all([loadAreas(), loadVehicles()]); } catch (error) { message.textContent = error.message; }
  }
  start();
})();
