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
  const state = { vehicles: [], lastRequest: null, preview: null, selectedId: null, position: null };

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
      const error = new Error(text || `Request failed (${response.status})`);
      error.data = data;
      throw error;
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
    resetPreview();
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

  /* "Use my current location": the browser's GPS position (or a spot the
     driver clicks on the OpenStreetMap map) is sent to the server, which names
     the neighbourhood with OpenStreetMap (Nominatim reverse geocoding). Slots
     are then ranked by distance from the driver. */
  const locNote = $("location-note");
  const useLocation = $("use-location");
  function resetPreview() {
    if (!state.preview) return;
    state.preview = null;
    state.selectedId = null;
    resultBody.hidden = true;
    resultEmpty.hidden = false;
    drawSlots(null);
  }
  function clearPosition(text) {
    state.position = null;
    useLocation.classList.remove("is-on");
    useLocation.textContent = "📍 Use my current location";
    locNote.classList.remove("is-error");
    locNote.textContent = text || "Or type a place. Your position is named with OpenStreetMap.";
    drawYou();
  }
  let positionSeq = 0;
  // how: "gps" (with accuracy in metres) or "map" (clicked / dragged on the map)
  async function setPosition(latitude, longitude, how, accuracy = null) {
    const seq = ++positionSeq;
    state.position = { latitude, longitude, name: "", accuracy, how };
    useLocation.classList.add("is-on");
    useLocation.textContent = "✕ Stop using my location";
    locNote.classList.remove("is-error");
    locNote.textContent = "Naming your position with OpenStreetMap…";
    drawYou(true);
    resetPreview();
    try {
      const where = await api(`/api/v1/auto-assign/where?latitude=${latitude.toFixed(6)}&longitude=${longitude.toFixed(6)}`);
      if (seq !== positionSeq || !state.position) return; // moved again meanwhile
      const name = where.name || "My current location";
      state.position.name = name;
      $("location").value = name;
      // e.g. "near Mohammadpur (Bashbari)": the area, then OpenStreetMap's local name.
      const near = where.name ? ` near ${where.name}${where.detail ? ` (${where.detail})` : ""}` : "";
      locNote.textContent = how === "gps"
        ? `Using your location${near} (±${Math.round(accuracy)} m). Nearest slots are measured from you.`
        : `Using the spot you set on the map${near}. Nearest slots are measured from there.`;
      drawYou();
    } catch (error) {
      if (seq !== positionSeq) return;
      clearPosition(error.message);
      locNote.classList.add("is-error");
    }
  }
  useLocation.addEventListener("click", () => {
    if (state.position) { clearPosition(); resetPreview(); return; }
    if (!navigator.geolocation) { locNote.textContent = "This browser cannot share its location. Click the map to set where you are."; locNote.classList.add("is-error"); return; }
    useLocation.disabled = true;
    locNote.classList.remove("is-error");
    locNote.textContent = "Finding your location…";
    navigator.geolocation.getCurrentPosition(async (pos) => {
      const { latitude, longitude, accuracy } = pos.coords;
      try {
        await setPosition(latitude, longitude, "gps", accuracy);
      } finally {
        useLocation.disabled = false;
      }
    }, (error) => {
      useLocation.disabled = false;
      clearPosition(error.code === 1
        ? "Location permission was refused. Allow it in the browser, click the map, or type a place."
        : "Could not get your location. Click the map or type a place instead.");
      locNote.classList.add("is-error");
    }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 });
  });

  /* OpenStreetMap map (Leaflet): you, your GPS accuracy, the free slots and a
     line to the selected one. Slot positions come from the database
     (slots.latitude / longitude). */
  const DHAKA = [23.7806, 90.407];
  let map = null;
  let youMarker = null;
  let youCircle = null;
  let slotLayer = null;
  function initMap() {
    if (!window.L) { $("map-tip").textContent = "The map could not load (no internet?). Type a place instead."; return; }
    map = L.map("loc-map", { scrollWheelZoom: false }).setView(DHAKA, 11);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(map);
    slotLayer = L.layerGroup().addTo(map);
    map.on("click", (e) => setPosition(e.latlng.lat, e.latlng.lng, "map"));
  }
  function drawYou(centre = false) {
    if (!map) return;
    const p = state.position;
    if (!p) {
      youMarker?.remove(); youCircle?.remove();
      youMarker = youCircle = null;
      return;
    }
    const at = [p.latitude, p.longitude];
    if (!youMarker) {
      youMarker = L.marker(at, {
        draggable: true, alt: "Your location", zIndexOffset: 1000, keyboard: false,
        icon: L.divIcon({ className: "you-pin", html: "<span></span>", iconSize: [22, 22], iconAnchor: [11, 11] }),
      }).addTo(map);
      youMarker.on("dragend", () => {
        const ll = youMarker.getLatLng();
        setPosition(ll.lat, ll.lng, "map");
      });
    } else {
      youMarker.setLatLng(at);
    }
    youMarker.bindTooltip(p.name ? `You · ${esc(p.name)}` : "You");
    youCircle?.remove();
    youCircle = p.accuracy
      ? L.circle(at, { radius: p.accuracy, color: "#2563eb", weight: 1, fillOpacity: 0.08, interactive: false }).addTo(map)
      : null;
    if (centre) map.setView(at, Math.max(map.getZoom(), 15));
  }
  // fit = true for a new search (show you and every slot); false when only the selection changed.
  // Free slots are dark labels; slots taken for that time are red "Full" marks.
  const untilText = (iso) => (iso ? ` until ${new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}` : "");
  function drawSlots(data, fit = false, only = null) {
    if (!map) return;
    slotLayer.clearLayers();
    if (!data && !only) return;
    const slots = only ? [only] : [
      ...(data.available || []), ...(data.nearby || []),
      ...(data.occupied || []).map((s) => ({ ...s, full: true })),
    ];
    // Slots at the same spot (e.g. several floors at one address) share one marker.
    const groups = new Map();
    for (const s of slots) {
      if (s.latitude == null || s.longitude == null) continue;
      const key = `${Number(s.latitude).toFixed(5)},${Number(s.longitude).toFixed(5)}`;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(s);
    }
    const points = [];
    for (const group of groups.values()) {
      const free = group.filter((s) => !s.full);
      const allFull = free.length === 0;
      const pickedSlot = only || free.find((s) => s.id === state.selectedId);
      const lead = pickedSlot || free[0] || group[0];
      const at = [lead.latitude, lead.longitude];
      points.push(at);
      const fullCount = group.length - free.length;
      const label = allFull
        ? `${esc(lead.code)}${group.length > 1 ? ` +${group.length - 1}` : ""} · Full`
        : `${esc(lead.code)}${free.length > 1 ? ` +${free.length - 1}` : ""}${fullCount ? ` <i>${fullCount} full</i>` : ""}`;
      const marker = L.marker(at, {
        alt: allFull ? `Full: ${group.map((s) => s.code).join(", ")}` : `Slot ${free.map((s) => s.code).join(", ")}`,
        zIndexOffset: pickedSlot ? 500 : allFull ? -100 : 0,
        icon: L.divIcon({
          className: `slot-dot${pickedSlot ? " is-picked" : ""}${allFull ? " is-full" : ""}`,
          html: `<span>${label}</span>`, iconSize: null, iconAnchor: [0, 0],
        }),
      }).bindTooltip(group.map((s) => s.full
        ? `<b class="tip-full">${esc(s.code)} · Full${esc(untilText(s.busy_until))}</b> · ${esc(s.area_name)} · Floor ${esc(s.floor)}`
        : `${esc(s.code)} · ${esc(s.area_name)} · Floor ${esc(s.floor)}${esc(distance(s.distance_km))}`).join("<br>"));
      if (!only && !allFull) marker.on("click", () => selectSlot(pickedSlot ? pickedSlot.id : free[0].id));
      slotLayer.addLayer(marker);
      if (pickedSlot && state.position) {
        slotLayer.addLayer(L.polyline([[state.position.latitude, state.position.longitude], at], {
          color: "#1f7a4d", weight: 3, dashArray: "6 6", interactive: false,
        }));
      }
    }
    if (fit && points.length) {
      if (state.position) points.push([state.position.latitude, state.position.longitude]);
      map.fitBounds(points, { padding: [36, 36], maxZoom: 16 });
    }
  }

  // Typing a different place means the driver no longer wants their position used.
  $("location").addEventListener("input", () => {
    if (state.position && state.position.name && $("location").value.trim() !== state.position.name) clearPosition();
  });

  function buildRequest() {
    const date = $("date").value;
    const start = new Date(`${date}T${$("start").value}`);
    const end = new Date(`${date}T${$("end").value}`);
    let place = $("location").value.trim();
    // A position set with GPS or on the map is enough: an empty box uses its name.
    if (place.length < 2 && state.position) {
      place = state.position.name || "My current location";
      $("location").value = place;
    }
    const vehicle = chosenVehicle();
    if (!vehicle) { $("vehicle").focus(); throw new Error("Choose one of your approved vehicles. Add one under My vehicles."); }
    if (place.length < 2) { $("location").focus(); throw new Error("Type a preferred location (e.g. Dhanmondi), use your current location, or click the map."); }
    if (!date || Number.isNaN(start.getTime()) || Number.isNaN(end.getTime())) throw new Error("Choose a date, start and end time.");
    if (end.getTime() === start.getTime()) throw new Error("End time must be after the start time.");
    if (end < start) end.setDate(end.getDate() + 1); // e.g. 23:00 → 01:00 ends next day
    if (start <= new Date()) throw new Error("Start time must be in the future.");
    const body = {
      location: place, vehicle_type: vehicle.vehicle_type, vehicle_id: vehicle.id,
      start_at: start.toISOString(), end_at: end.toISOString(),
    };
    if (state.position) {
      body.latitude = Number(state.position.latitude.toFixed(5));
      body.longitude = Number(state.position.longitude.toFixed(5));
    }
    return body;
  }

  /* ---------------------------------------------------------------- results */

  const fmtTime = (iso) => new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const distance = (km) => (km === null || km === undefined ? "" : ` · ${km < 1 ? `${Math.round(km * 1000)} m` : `${km.toFixed(1)} km`} away`);

  // Vouchers the driver can use at this slot (only the hosts who offer them, at the slots they chose).
  const discountTags = (slot) => (slot.discounts || []).map((d) =>
    `<span class="tag tag-discount" title="Voucher ${esc(d.code)}: ${esc(d.label)} at this slot">${esc(d.label)} · ${esc(d.code)}</span>`).join("");

  function slotCard(slot) {
    return `
      <div class="slot-card">
        <span class="slot-code">${esc(slot.code)}</span>
        <div class="slot-meta">
          <strong>${esc(slot.area_name)} · Floor ${esc(slot.floor)}</strong>
          <span>${esc(slot.type)} slot${distance(slot.distance_km)}</span>
          ${slot.address ? `<span>${esc(slot.address)}</span>` : ""}
          ${slot.discounts?.length ? `<span class="card-discounts">${discountTags(slot)}</span>` : ""}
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
          <span><span class="code">${esc(s.code)}</span>${showArea ? ` · ${esc(s.area_name)}` : ""} · Floor ${esc(s.floor)}${nearest ? `<span class="tag tag-soft">Nearest</span>` : ""}${picked ? `<span class="tag">Selected</span>` : ""}${discountTags(s)}
            ${s.address ? `<small>${esc(s.address)}</small>` : ""}</span>
          <span class="muted">${distanceText(s.distance_km)}</span>
        </button>
      </li>`;
  }

  // Slots around that are taken for that time (red on the map).
  function fullList(occupied) {
    if (!occupied || !occupied.length) return "";
    return `
      <div class="spots-head">
        <p class="lbl">FULL AT THAT TIME</p>
        <span class="muted">${occupied.length} taken</span>
      </div>
      <ul class="alts full-list">${occupied.map((s) => `
        <li><div class="spot is-full">
          <span><span class="code">${esc(s.code)}</span> · ${esc(s.area_name)} · Floor ${esc(s.floor)}<span class="tag tag-full">Full${esc(untilText(s.busy_until))}</span>
            ${s.address ? `<small>${esc(s.address)}</small>` : ""}</span>
          <span class="muted">${distanceText(s.distance_km)}</span>
        </div></li>`).join("")}</ul>`;
  }

  function renderPreview(data, fit = false) {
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
      ${fullList(data.occupied)}
      <div class="actions"><button class="btn btn-primary" id="confirm" type="button">Book ${esc(picked.code)}</button></div>`);
    $("confirm").addEventListener("click", confirmBooking);
    drawSlots(data, fit);
  }

  function selectSlot(id) {
    if (!state.preview) return;
    state.selectedId = id;
    renderPreview(state.preview);
    resultBody.querySelector(`[data-slot-id="${id}"]`)?.focus({ preventScroll: true });
  }

  resultBody.addEventListener("click", (e) => {
    const button = e.target.closest("[data-slot-id]");
    if (!button || !state.preview) return;
    selectSlot(Number(button.dataset.slotId));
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
      state.booked = { slotId: booking.slot.id, vehicleType: body.vehicle_type, offers: [] };
      state.preview = null;
      showResult(`
        ${slotCard(booking.slot)}
        <p class="notice is-success">Booking #${booking.id} created for ${esc(booking.vehicle_plate)},
          ${esc(fmtTime(booking.start_at))} – ${esc(fmtTime(booking.end_at))}.
          Status: <strong>Pending</strong> until the pre-payment is verified.</p>
        ${body.slot_id || booking.fallback ? `<p class="notice ${body.slot_id ? "" : "is-fallback"}">${esc(booking.message)}</p>` : ""}
        <div id="booking-fee" data-booking="${booking.id}"><p class="muted">Loading the fee…</p></div>`);
      loadFee(booking.id);
      drawSlots(null, false, booking.slot);
    } catch (error) {
      message.textContent = error.message;
      button.disabled = false;
    }
  }

  /* ------------------------------------------- fee and discount voucher */
  // The server checks the voucher (active, not expired, vehicle type, this
  // host's slot) and the discounted fee is what the payment charges.

  const money = (n, currency = "BDT") => `${currency} ${Number(n).toFixed(2)}`;

  function renderFee(b, note = "", ok = false) {
    const box = $("booking-fee");
    if (!box) return;
    const fee = b.fee;
    const v = b.voucher;
    if (!fee) {
      box.innerHTML = `<p class="notice is-fallback">The fee could not be worked out yet. Make sure this vehicle is
        approved under <a href="../member_1/vehicles.html">My vehicles</a>.</p>`;
      return;
    }
    const cur = fee.currency;
    const paid = b.status === "confirmed";
    box.innerHTML = `
      <p class="lbl fee-head">FEE</p>
      <dl class="fee-rows">
        <div><dt>Rate</dt><dd>${esc(money(fee.hourly_rate, cur))} / hour × ${fee.billed_hours} h</dd></div>
        ${v ? `<div><dt>Fee</dt><dd>${esc(money(v.original_amount, cur))}</dd></div>
        <div class="is-discount"><dt>Voucher ${esc(v.code)}</dt><dd>−${esc(money(v.discount_amount, cur))}</dd></div>` : ""}
        <div class="is-total"><dt>${paid ? "Paid" : "To pay"}</dt><dd>${esc(money(fee.amount, cur))}</dd></div>
      </dl>
      ${b.status === "pending" ? `
        <div class="voucher-row">
          <input id="voucher-code" maxlength="20" autocomplete="off" placeholder="Voucher code (optional)"
            value="${v ? esc(v.code) : ""}" ${v ? "readonly" : ""} aria-label="Voucher code">
          <button class="btn" id="voucher-action" type="button">${v ? "Remove" : "Apply"}</button>
        </div>` : ""}
      ${b.status === "pending" && !v && state.booked?.offers.length ? `
        <p class="offer-line">Vouchers for this slot:
          ${state.booked.offers.map((o) => `<button class="offer" type="button" data-offer="${esc(o.code)}">${esc(o.code)} · ${esc(o.label)}</button>`).join("")}</p>` : ""}
      <p class="form-message ${ok ? "is-ok" : ""}" id="voucher-message" role="alert">${esc(note)}</p>
      ${paid ? `<p class="notice is-success">${b.payment.method === "Voucher"
        ? "The voucher covers the whole fee, so booking is <strong>Confirmed</strong>."
        : "Paid. Booking is <strong>Confirmed</strong>."}</p>`
        : b.status === "pending" ? `<div class="actions">
          <a class="btn btn-primary" href="../member_1/prebook.html?pay=${b.id}">Pay ${esc(money(fee.amount, cur))}</a></div>` : ""}`;
  }

  async function loadFee(id) {
    try {
      // Vouchers usable at the booked slot (shown as one-tap buttons under the code box).
      if (state.booked) {
        const q = new URLSearchParams({ slot_id: state.booked.slotId, vehicle_type: state.booked.vehicleType });
        state.booked.offers = await api(`/api/v1/vouchers/available?${q}`).then((d) => d.vouchers).catch(() => []);
      }
      renderFee(await api(`/api/v1/vouchers/bookings/${id}`));
    } catch (error) {
      const box = $("booking-fee");
      if (box) box.innerHTML = `<p class="form-message">${esc(error.message)}</p>`;
    }
  }

  async function voucherAction() {
    const box = $("booking-fee");
    const button = $("voucher-action");
    const removing = button.textContent === "Remove";
    const code = $("voucher-code").value.trim();
    if (!removing && !code) { $("voucher-message").textContent = "Enter a voucher code."; return; }
    button.disabled = true;
    try {
      const b = await api(`/api/v1/vouchers/bookings/${box.dataset.booking}`,
        removing ? { method: "DELETE" } : { method: "POST", body: JSON.stringify({ code }) });
      renderFee(b, removing ? "Voucher removed."
        : `Voucher ${b.voucher.code} applied: −${money(b.voucher.discount_amount, b.fee.currency)}.`, true);
    } catch (error) {
      button.disabled = false;
      $("voucher-message").textContent = error.message;
    }
  }

  resultBody.addEventListener("click", (e) => {
    if (e.target.closest("#voucher-action")) voucherAction();
    const offer = e.target.closest("[data-offer]");
    if (offer) { $("voucher-code").value = offer.dataset.offer; voucherAction(); }
  });
  resultBody.addEventListener("keydown", (e) => {
    if (e.target.id === "voucher-code" && e.key === "Enter") { e.preventDefault(); $("voucher-action").click(); }
  });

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
      renderPreview(await api("/api/v1/auto-assign/preview", { method: "POST", body: JSON.stringify(body) }), true);
    } catch (error) {
      message.textContent = error.message;
      state.preview = null;
      const occupied = error.data?.detail?.occupied || [];
      if (occupied.length) {
        showResult(`<p class="notice is-full-notice">${esc(error.message)}</p>${fullList(occupied)}`);
        drawSlots({ occupied }, true);
      } else {
        resultBody.hidden = true;
        resultEmpty.hidden = false;
        drawSlots(null);
      }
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
    initMap();
    try { await Promise.all([loadAreas(), loadVehicles()]); } catch (error) { message.textContent = error.message; }
  }
  start();
})();
