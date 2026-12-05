/* Humaira (23201567) · Module 2 F2 – auto-assignment of the nearest slot (driver). */

(() => {
  "use strict";

  const TYPES = ["Car", "Bike", "Electric", "Handicap"];
  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);

  const form = $("assign-form");
  const message = $("form-message");
  const resultEmpty = $("result-empty");
  const resultBody = $("result-body");
  const state = { type: "Car", latitude: null, longitude: null, lastRequest: null };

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

  function renderTypes() {
    $("types").innerHTML = TYPES.map((t) => `
      <button type="button" role="radio" data-type="${t}" aria-checked="${t === state.type}"
        class="${t === state.type ? "is-on" : ""}">${t}</button>`).join("");
  }
  $("types").addEventListener("click", (e) => {
    const button = e.target.closest("[data-type]");
    if (!button) return;
    state.type = button.dataset.type;
    renderTypes();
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

  async function loadAreas() {
    const areas = await api("/api/v1/auto-assign/areas");
    $("area").innerHTML = areas.length
      ? areas.map((a) => {
        const total = Object.values(a.active_slots).reduce((x, y) => x + y, 0);
        return `<option value="${a.id}">${esc(a.name)}${a.address ? ` · ${esc(a.address)}` : ""} (${total} active)</option>`;
      }).join("")
      : `<option value="">No parking areas yet</option>`;
  }

  $("use-location").addEventListener("click", () => {
    const status = $("location-status");
    if (!navigator.geolocation) { status.textContent = "Location is not supported by this browser."; return; }
    status.textContent = "Getting your location…";
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        state.latitude = pos.coords.latitude;
        state.longitude = pos.coords.longitude;
        status.textContent = "Using your current location for distance.";
      },
      () => {
        state.latitude = state.longitude = null;
        status.textContent = "Location unavailable. Distance is measured from the chosen area.";
      },
      { enableHighAccuracy: false, timeout: 8000 },
    );
  });

  function buildRequest() {
    const date = $("date").value;
    const start = new Date(`${date}T${$("start").value}`);
    const end = new Date(`${date}T${$("end").value}`);
    if (!$("area").value) throw new Error("Choose a preferred area.");
    if (!date || Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) throw new Error("Choose a date, start and end time.");
    if (end.getTime() === start.getTime()) throw new Error("End time must be after the start time.");
    if (end < start) end.setDate(end.getDate() + 1); // e.g. 23:00 → 01:00 ends next day
    if (start <= new Date()) throw new Error("Start time must be in the future.");
    const body = {
      area_id: Number($("area").value), vehicle_type: state.type,
      start_at: start.toISOString(), end_at: end.toISOString(),
    };
    if (state.latitude !== null) { body.latitude = state.latitude; body.longitude = state.longitude; }
    return body;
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

  function renderPreview(data) {
    showResult(`
      ${slotCard(data.slot)}
      <p class="notice ${data.fallback ? "is-fallback" : ""}">${esc(data.message)}</p>
      ${data.alternatives.length ? `
        <p class="lbl" style="margin-top:16px">NEXT NEAREST</p>
        <ul class="alts">${data.alternatives.map((s) => `
          <li><span><span class="code">${esc(s.code)}</span> · ${esc(s.area_name)} · Floor ${esc(s.floor)}</span>
              <span class="muted">${distance(s.distance_km).replace(" · ", "")}</span></li>`).join("")}
        </ul>` : ""}
      <div class="actions"><button class="btn btn-primary" id="confirm" type="button">Book this slot</button></div>`);
    $("confirm").addEventListener("click", confirmBooking);
  }

  async function confirmBooking() {
    const plate = $("plate").value.trim();
    if (plate.length < 2) { message.textContent = "Enter your vehicle plate to book."; $("plate").focus(); return; }
    const button = $("confirm");
    button.disabled = true;
    message.textContent = "";
    try {
      const booking = await api("/api/v1/auto-assign/book", {
        method: "POST", body: JSON.stringify({ ...state.lastRequest, vehicle_plate: plate }),
      });
      showResult(`
        ${slotCard(booking.slot)}
        <p class="notice is-success">Booking #${booking.id} created for ${esc(booking.vehicle_plate)},
          ${esc(fmtTime(booking.start_at))} – ${esc(fmtTime(booking.end_at))}.
          Status: <strong>Pending</strong> until the pre-payment is verified.</p>
        ${booking.fallback ? `<p class="notice is-fallback">${esc(booking.message)}</p>` : ""}`);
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
    renderTypes();
    defaultWindow();
    try { await loadAreas(); } catch (error) { message.textContent = error.message; }
  }
  start();
})();
