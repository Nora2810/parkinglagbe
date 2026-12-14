/* Humaira (23201567) · Module 1 F2 – host Parking Slots panel (list / view / add / edit).
   Hash routes:  #/  ·  #/new  ·  #/view/<id>  ·  #/edit/<id>   */

(() => {
  "use strict";

  // Requests go through the shared helper (cookie session, API base).
  const API = "/api/v1/host/slots";

  const TYPES = ["Car", "Bike", "Electric", "Handicap"];
  const TYPE_ICON = { Car: "🚗", Bike: "🏍", Electric: "⚡", Handicap: "♿" };
  // Every vehicle type a slot takes (older slots and servers only have "type").
  const slotTypes = (s) => (s.types && s.types.length ? s.types : s.type ? [s.type] : []);

  const view = document.getElementById("view");
  const toastEl = document.getElementById("toast");
  let toastTimer = null;
  let searchTimer = null;

  // Remembered between list <-> form navigation.
  const listFilters = { q: "", area_id: "", floor: "", type: "", status: "" };

  // Rate per hour in BDT, e.g. "BDT 150/hr"; slots added before rates existed show "Not set".
  const rateText = (r) => (r == null ? "" : `BDT ${Number(r).toLocaleString("en-US", { maximumFractionDigits: 2 })}/hr`);

  const esc = (v) =>
    String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

  function toast(message, isError = false) {
    toastEl.textContent = message;
    toastEl.classList.toggle("is-error", isError);
    toastEl.classList.add("is-visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove("is-visible"), 3500);
  }

  async function api(path = "", options = {}) {
    let response;
    try {
      response = await ParkingLagbeAPI.request(`${API}${path}`, {
        headers: { "Content-Type": "application/json" },
        cache: "no-store",
        ...options,
      });
    } catch {
      throw new Error("Cannot reach the server. Is the API running?");
    }
    if (response.status === 401) {
      location.assign(`../../auth.html?mode=login&next=${encodeURIComponent(location.pathname)}`);
      throw new Error("Sign in to continue.");
    }
    if (response.status === 204) return null;
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(formatDetail(data.detail) || `Request failed (${response.status})`);
      error.fields = Array.isArray(data.detail) ? fieldErrors(data.detail) : {};
      throw error;
    }
    return data;
  }

  function fieldErrors(detail) {
    const out = {};
    for (const item of detail) {
      const key = item.loc?.[item.loc.length - 1];
      if (key) out[key === "type" ? "type" : key] = (item.msg || "Invalid value").replace(/^Value error, /, "");
    }
    return out;
  }
  const formatDetail = (d) => (Array.isArray(d) ? Object.values(fieldErrors(d)).join(" ") : d);

  const typeTag = (t) => `<span class="tag t-${esc(t)}">${esc(t)}</span>`;
  const statusTag = (s) =>
    `<span class="tag s-${esc(s)}">${s === "active" ? "Active" : "Maintenance"}</span>`;

  /* ------------------------------------------------------------------ list */

  async function renderList() {
    view.innerHTML = `<p class="muted">Loading…</p>`;
    let data;
    try {
      const params = new URLSearchParams();
      for (const [k, v] of Object.entries(listFilters)) if (v) params.set(k, v);
      data = await api(params.toString() ? `?${params}` : "");
    } catch (error) {
      view.innerHTML = `<p class="empty">${esc(error.message)}</p>`;
      return;
    }
    const { summary, items, options } = data;
    const f = listFilters;
    const typeChip = (label, value, cls = "") =>
      `<button class="chip ${cls} ${f.type === value && !f.status ? "is-on" : ""}" data-type="${value}" type="button">${label}</button>`;

    view.innerHTML = `
      <div class="page-head">
        <div><p class="eyebrow">Host Panel</p><h1>Parking Slots</h1></div>
        <button class="btn btn-primary" id="add" type="button">+ Add New Slot</button>
      </div>
      <section class="stats">
        <div class="stat is-dark"><p>Total Slots</p><strong>${summary.total}</strong></div>
        <div class="stat"><p>Active</p><strong>${summary.active}</strong></div>
        <div class="stat"><p>In Maintenance</p><strong>${summary.maintenance}</strong></div>
      </section>
      <section class="filters">
        <input type="search" id="q" placeholder="Search Slot ID" value="${esc(f.q)}" aria-label="Search slot ID">
        <select id="area" aria-label="Area">
          <option value="">All Areas</option>
          ${options.areas.map((a) => `<option value="${a.id}" ${String(a.id) === String(f.area_id) ? "selected" : ""}>${esc(a.name)}</option>`).join("")}
        </select>
        <select id="floor" aria-label="Floor">
          <option value="">All Floors</option>
          ${options.floors.map((fl) => `<option ${fl === f.floor ? "selected" : ""}>${esc(fl)}</option>`).join("")}
        </select>
        <div class="chips">
          <button class="chip ${!f.type && !f.status ? "is-on" : ""}" data-type="" type="button">All</button>
          ${TYPES.map((t) => typeChip(t, t, `t-${t}`)).join("")}
          <button class="chip t-maintenance ${f.status === "maintenance" ? "is-on" : ""}" data-status="maintenance" type="button">Maintenance</button>
        </div>
      </section>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Slot ID</th><th>Area</th><th>Floor</th><th>Type</th><th>Rate</th><th>Status</th><th>Actions</th></tr></thead>
          <tbody>
            ${items.length ? items.map(rowHtml).join("") : `<tr><td colspan="7" class="empty">No slots match these filters.</td></tr>`}
          </tbody>
        </table>
      </div>`;

    view.querySelector("#add").onclick = () => (location.hash = "#/new");
    view.querySelector("#area").onchange = (e) => { f.area_id = e.target.value; renderList(); };
    view.querySelector("#floor").onchange = (e) => { f.floor = e.target.value; renderList(); };
    view.querySelector("#q").oninput = (e) => {
      f.q = e.target.value;
      clearTimeout(searchTimer);
      searchTimer = setTimeout(async () => {
        await renderList();
        const box = view.querySelector("#q");
        box.focus();
        box.setSelectionRange(box.value.length, box.value.length);
      }, 300);
    };
    view.querySelectorAll(".chip").forEach((chip) => {
      chip.onclick = () => {
        if (chip.dataset.status) { f.status = chip.dataset.status; f.type = ""; }
        else { f.type = chip.dataset.type; f.status = ""; }
        renderList();
      };
    });
    view.querySelectorAll("[data-view]").forEach((b) => (b.onclick = () => (location.hash = `#/view/${b.dataset.view}`)));
    view.querySelectorAll("[data-gates]").forEach((b) => (b.onclick = () => (location.hash = `#/view/${b.dataset.gates}/gates`)));
    view.querySelectorAll("[data-edit]").forEach((b) => (b.onclick = () => (location.hash = `#/edit/${b.dataset.edit}`)));
    view.querySelectorAll("[data-delete]").forEach((b) => (b.onclick = () => removeSlot(b.dataset.delete, b.dataset.code, renderList)));
  }

  const rowHtml = (s) => `
    <tr>
      <td class="code">${esc(s.code)}</td>
      <td>${esc(s.area)}</td>
      <td>${esc(s.floor)}</td>
      <td><div class="type-tags">${slotTypes(s).map(typeTag).join("")}</div></td>
      <td class="rate">${s.hourly_rate == null ? `<span class="missing">Not set</span>` : esc(rateText(s.hourly_rate))}</td>
      <td>${statusTag(s.status)}</td>
      <td class="actions">
        <button class="btn btn-sm" data-view="${s.id}" type="button">View</button>
        <button class="btn btn-sm" data-gates="${s.id}" type="button">Gate history</button>
        <button class="btn btn-sm" data-edit="${s.id}" type="button">Edit</button>
        <button class="btn btn-sm btn-danger" data-delete="${s.id}" data-code="${esc(s.code)}" type="button">Delete</button>
      </td>
    </tr>`;

  async function removeSlot(id, code, after) {
    if (!confirm(`Delete slot ${code}? This cannot be undone.`)) return;
    try {
      await api(`/${id}`, { method: "DELETE" });
      toast(`Slot ${code} deleted.`);
      after();
    } catch (error) {
      toast(error.message, true);
    }
  }

  /* ------------------------------------------------------------ add/edit/view */

  async function renderForm(mode, id, openGates = false) {
    view.innerHTML = `<p class="muted">Loading…</p>`;
    const readonly = mode === "view";
    let slot = { code: "", area: "", floor: "", type: "Car", status: "active", road_no: "", building_name: "", hourly_rate: null, upcoming_bookings: 0 };
    try {
      if (id) slot = await api(`/${id}`);
    } catch (error) {
      view.innerHTML = `<p class="empty">${esc(error.message)}</p>`;
      return;
    }
    const draft = {
      area: slot.area || "", floor: slot.floor || "", road_no: slot.road_no || "",
      building_name: slot.building_name || "", status: slot.status,
      // A slot can take several vehicle types (e.g. Car and Bike); the host ticks each one.
      types: slotTypes(slot),
      hourly_rate: slot.hourly_rate == null ? "" : String(slot.hourly_rate),
      // Exact spot picked on the map (null = the slot uses its area's position).
      latitude: slot.location_source === "pin" ? slot.latitude ?? null : null,
      longitude: slot.location_source === "pin" ? slot.longitude ?? null : null,
    };
    const title = mode === "new" ? "Add New Slot" : mode === "edit" ? `Edit ${slot.code}` : `Slot ${slot.code}`;
    const dis = readonly ? "disabled" : "";

    view.innerHTML = `
      <div class="page-head">
        <div><p class="eyebrow">Parking Slots</p><h1>${esc(title)}</h1></div>
        <button class="btn btn-back" id="back" type="button">← Back</button>
      </div>
      <div class="form-grid">
        <form class="panel" id="form" novalidate>
          <div class="row">
            <div class="field">
              <label class="lbl" for="code">SLOT ID</label>
              <input class="input" id="code" disabled value="${esc(slot.code)}" placeholder="Slot ID will be auto-generated">
            </div>
            <div class="field">
              <label class="lbl" for="floor">FLOOR</label>
              <input class="input" id="floor" name="floor" maxlength="10" ${dis} value="${esc(draft.floor)}" placeholder="Enter floor number">
              <p class="err" data-err="floor"></p>
            </div>
          </div>
          <div class="field">
            <label class="lbl" for="area">AREA</label>
            <input class="input" id="area" name="area" maxlength="120" ${dis} value="${esc(draft.area)}" placeholder="Enter your area" list="area-list">
            <datalist id="area-list"></datalist>
            <p class="err" data-err="area"></p>
          </div>
          <div class="row">
            <div class="field">
              <label class="lbl" for="road_no">ROAD NO.</label>
              <input class="input" id="road_no" name="road_no" maxlength="30" ${dis} value="${esc(draft.road_no)}" placeholder="Enter road number">
              <p class="err" data-err="road_no"></p>
            </div>
            <div class="field">
              <label class="lbl" for="building_name">HOUSE/BUILDING NAME</label>
              <input class="input" id="building_name" name="building_name" maxlength="120" ${dis} value="${esc(draft.building_name)}" placeholder="Enter your house/building name">
              <p class="err" data-err="building_name"></p>
            </div>
          </div>
          <div class="field">
            <label class="lbl" for="hourly_rate">RATE (BDT PER HOUR)</label>
            <input class="input" id="hourly_rate" name="hourly_rate" type="number" inputmode="decimal" min="1" max="100000" step="0.01"
              ${dis} value="${esc(draft.hourly_rate)}" placeholder="Amount a driver pays per hour, e.g. 50">
            <p class="err" data-err="hourly_rate"></p>
          </div>
          <div class="field">
            <span class="lbl">SLOT TYPE</span>
            <div class="seg" id="types" role="group" aria-label="Vehicle types this slot takes">
              ${TYPES.map((t) => `<button type="button" data-type="${t}" ${dis} aria-pressed="${draft.types.includes(t)}" class="${draft.types.includes(t) ? "is-on" : ""}">${t}</button>`).join("")}
            </div>
            ${readonly ? "" : `<p class="hint">Tick every vehicle type that can park here (one, some or all).</p>`}
            <p class="err" data-err="type"></p>
          </div>
          <div class="field">
            <span class="lbl">STATUS</span>
            <div class="seg" id="statuses">
              <button type="button" data-status="active" ${dis} class="${draft.status === "active" ? "is-on" : ""}">Active Mode</button>
              <button type="button" data-status="maintenance" ${dis} class="${draft.status === "maintenance" ? "is-on" : ""}">Maintenance Mode</button>
            </div>
          </div>
          <p class="note" id="maint-note">Maintenance mode hides this slot from booking and availability counts until you reactivate it.</p>
          <div class="form-actions">
            ${mode === "edit" ? `<button class="btn btn-danger" id="delete" type="button">Delete</button>` : ""}
            <span class="spacer"></span>
            ${readonly
              ? `<button class="btn btn-primary" id="to-edit" type="button">Edit</button>`
              : `<button class="btn" id="cancel" type="button">Cancel</button>
                 <button class="btn btn-primary" id="save" type="submit">Save Slot</button>`}
          </div>
        </form>

        <section>
          <div class="panel">
            <p class="lbl">SLOT PREVIEW</p>
            <div class="preview">
              <div class="preview-main">
                <span class="code" id="pv-code">${esc(slot.code || "?")}</span>
                <span class="preview-sub" id="pv-sub"></span>
              </div>
              <span class="type-icons" id="pv-icon"></span>
            </div>
            <div class="preview-tags" id="pv-tags"></div>
            <dl class="preview-details" id="pv-details"></dl>
          </div>
          <div class="map-box has-map" id="map-box">
            <div class="map-bar">
              ${readonly ? "" : `<form class="map-search" id="map-search" role="search" novalidate>
                <input class="input" id="map-q" type="search" maxlength="120" autocomplete="off"
                  placeholder="Search a place, e.g. Bashundhara City" aria-label="Search a place on the map">
                <button class="btn btn-sm" type="submit" id="map-go">Search</button>
              </form>`}
              <button class="btn btn-sm map-full-btn" type="button" id="map-full" aria-pressed="false">⛶ Full screen</button>
            </div>
            <ul class="map-results" id="map-results" hidden></ul>
            <div class="slot-map" id="slot-map" role="region" aria-label="Map of the slot's area"></div>
            <div class="map-foot">
              <span id="map-note">${readonly ? "" : "Click the map to pick the slot's spot — Area, Road no. and House are filled in for you."}</span>
              <button class="btn btn-sm" type="button" id="find-on-map">Find on map</button>
            </div>
          </div>
        </section>
      </div>
      ${mode === "view" && id ? `<section class="panel gate-box" id="gate-box"></section>` : ""}`;

    const $ = (sel) => view.querySelector(sel);
    const form = $("#form");
    if (mode === "view" && id) mountGateBox($("#gate-box"), slot, openGates);

    // Existing slots, used to show the Slot ID a new slot will get (same rule as the server).
    let known = { areas: [], codes: [] };
    // An area typed in any case reuses the existing area (as the server does).
    function areaName() {
      const typed = draft.area.trim().replace(/\s+/g, " ");
      return known.areas.find((a) => a.toLowerCase() === typed.toLowerCase()) || typed;
    }
    function expectedCode() {
      const existing = areaName();
      if (!existing) return "?";
      const letter = (existing.toUpperCase().match(/[A-Z]/) || ["S"])[0];
      const used = known.codes.map((c) => c.match(new RegExp(`^${letter}-(\\d+)$`))).filter(Boolean).map((m) => Number(m[1]));
      return `${letter}-${Math.max(100, ...used) + 1}`;
    }

    // Map position of the typed area: asked from the server (saved area first,
    // then the built-in Dhaka list), a moment after the host stops typing.
    // "Find on map" also searches OpenStreetMap (Nominatim) - only on that click,
    // never while typing, as Nominatim's usage policy asks.
    let place = { area: "", source: "" };
    let placeTimer = null;
    function lookupPlace() {
      const typed = draft.area.trim().replace(/\s+/g, " ");
      clearTimeout(placeTimer);
      if (!typed) { place = { area: "", source: "" }; return; }
      if (typed.toLowerCase() === place.area.toLowerCase()) return;
      place = { area: typed, source: "checking" };
      placeTimer = setTimeout(async () => {
        try {
          const found = await api(`/place-lookup?area=${encodeURIComponent(typed)}`);
          if (draft.area.trim().replace(/\s+/g, " ") === typed) { place = found; refreshPreview(); }
        } catch { place = { area: typed, source: "error" }; refreshPreview(); }
      }, 300);
    }
    function positionHtml() {
      const at = (p) => `${Number(p.latitude).toFixed(4)}, ${Number(p.longitude).toFixed(4)}`;
      if (draft.latitude !== null && draft.latitude !== undefined) {
        return `${at(draft)} <span class="missing">(picked on the map)</span>`;
      }
      switch (place.source) {
        case "saved": return `${at(place)} <span class="missing">(saved)</span>`;
        case "osm": return `${at(place)} <span class="missing">(OpenStreetMap)</span>`;
        case "dhaka_list": return `${at(place)} <span class="missing">(auto: Dhaka list)</span>`;
        case "unknown": return `<span class="missing">Not found yet — press “Find on map”</span>`;
        case "checking": return `<span class="missing">Checking…</span>`;
        case "error": return `<span class="missing">Could not check</span>`;
        default: return `<span class="missing">From the area</span>`;
      }
    }

    function refreshPreview() {
      const value = (v) => (v && v.trim() ? esc(v.trim()) : `<span class="missing">Not given yet</span>`);
      const floor = draft.floor.trim().toUpperCase();
      const area = areaName();
      const code = slot.code || expectedCode();
      $("#pv-code").textContent = code;
      $("#pv-code").title = slot.code ? "" : "Expected Slot ID, confirmed when you save";
      $("#pv-sub").textContent = [area || "Area", floor ? `Floor ${floor}` : "Floor"].join(" · ");
      // One badge per vehicle type the slot takes, side by side.
      $("#pv-icon").innerHTML = (draft.types.length ? draft.types : [""]).map((t) =>
        `<span class="type-badge" title="${esc(t)}">${TYPE_ICON[t] || "P"}</span>`).join("");
      $("#pv-tags").innerHTML = `${draft.types.map(typeTag).join("")}${statusTag(draft.status)}${
        floor ? `<span class="tag">Floor ${esc(floor)}</span>` : ""}`;
      $("#pv-details").innerHTML = `
        <div><dt>Slot ID</dt><dd>${slot.code ? esc(slot.code) : code === "?" ? `<span class="missing">Generated from the area</span>` : `${esc(code)} <span class="missing">(on save)</span>`}</dd></div>
        <div><dt>Area</dt><dd>${value(area)}</dd></div>
        <div><dt>Map position</dt><dd>${positionHtml()}</dd></div>
        <div><dt>Floor</dt><dd>${floor ? esc(floor) : value("")}</dd></div>
        <div><dt>Road no.</dt><dd>${value(draft.road_no)}</dd></div>
        <div><dt>House / building</dt><dd>${value(draft.building_name)}</dd></div>
        <div><dt>Vehicle types</dt><dd>${draft.types.length ? esc(draft.types.join(", ")) : `<span class="missing">Choose at least one</span>`}</dd></div>
        <div><dt>Rate</dt><dd>${draft.hourly_rate !== "" && Number(draft.hourly_rate) > 0 ? esc(rateText(draft.hourly_rate)) : `<span class="missing">Not given yet</span>`}</dd></div>
        <div><dt>Status</dt><dd>${draft.status === "maintenance" ? "Maintenance" : "Active"}</dd></div>`;
      const warn = draft.status === "maintenance" && slot.upcoming_bookings > 0;
      const note = $("#maint-note");
      note.classList.toggle("is-warn", warn);
      note.textContent = warn
        ? `Heads up: this slot has ${slot.upcoming_bookings} upcoming booking(s). They are not cancelled automatically.`
        : "Maintenance mode hides this slot from booking and availability counts until you reactivate it.";
    }
    // The slot on an OpenStreetMap map (Leaflet). The host can click anywhere
    // (or drag the pin): the spot is named with OpenStreetMap on the server and
    // Area, Road no. and House / building are filled in. Without a picked spot
    // the pin shows the typed area's position.
    let slotMap = null;
    let pin = null;
    let shownAt = "";
    let pickedLabel = "";
    const picked = () => draft.latitude !== null && draft.latitude !== undefined;
    function placePin(at) {
      if (pin) { pin.setLatLng(at); return; }
      pin = L.marker(at, {
        alt: "Slot position", draggable: !readonly, autoPan: true,
        icon: L.divIcon({ className: "slot-pin", html: "<span>P</span>", iconSize: [30, 30], iconAnchor: [15, 30] }),
      }).addTo(slotMap);
      if (!readonly) pin.on("dragend", () => pickSpot(pin.getLatLng()));
    }
    function drawMap() {
      const note = $("#map-note");
      if (!window.L) { note.textContent = "The map could not load (no internet?)."; return; }
      if (!slotMap) {
        slotMap = L.map($("#slot-map"), { scrollWheelZoom: false }).setView([23.7806, 90.407], 11);
        L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
          maxZoom: 19,
          attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
        }).addTo(slotMap);
        if (!readonly) {
          $("#slot-map").classList.add("is-pickable");
          slotMap.on("click", (e) => pickSpot(e.latlng));
        }
      }
      let at = null;
      let zoom = 15;
      if (picked()) {
        at = [Number(draft.latitude), Number(draft.longitude)];
        zoom = Math.max(slotMap.getZoom(), 17);
      } else if (place.latitude !== undefined && place.latitude !== null) {
        at = [Number(place.latitude), Number(place.longitude)];
        zoom = place.source === "dhaka_list" ? 14 : 15;
      }
      if (at) {
        placePin(at);
        pin.bindTooltip(picked() ? "Slot spot" : (place.name || place.area || "Area"));
        const key = at.join(",");
        if (key !== shownAt) { slotMap.setView(at, zoom); shownAt = key; } // re-centre only when the pin moves
      } else if (pin) {
        pin.remove();
        pin = null;
        shownAt = "";
      }
      if (picked()) {
        note.textContent = pickedLabel || `Spot picked on the map (${Number(draft.latitude).toFixed(5)}, ${Number(draft.longitude).toFixed(5)}). Drag the pin to adjust.`;
        return;
      }
      const text = {
        saved: "Saved position of this area.",
        osm: `Found on OpenStreetMap${place.label ? `: ${place.label}` : ""}.`,
        dhaka_list: "Approximate centre from the built-in Dhaka list. Press “Find on map” for the OpenStreetMap position.",
        unknown: "Not found yet. Press “Find on map”, or click the spot on the map.",
        checking: "Checking…",
        error: "Could not check the position.",
      }[place.source];
      note.textContent = text || (readonly ? "" : "Click the map to pick the slot's spot — Area, Road no. and House are filled in for you.");
    }

    // Fill a form field as if the host typed it. A field the previous pick
    // filled is emptied when the new spot has nothing for it; typed values stay.
    const lastFill = {};
    function fill(name, value) {
      const input = view.querySelector(`[name="${name}"]`);
      if (!value) {
        if (lastFill[name] && input.value === lastFill[name]) { input.value = ""; draft[name] = ""; }
        lastFill[name] = "";
        return;
      }
      lastFill[name] = value;
      input.value = value;
      draft[name] = value;
      input.classList.remove("is-invalid");
      const msg = view.querySelector(`[data-err="${name}"]`);
      if (msg) msg.textContent = "";
    }
    let pickSeq = 0;
    async function pickSpot(latlng) {
      const seq = ++pickSeq;
      draft.latitude = Number(latlng.lat.toFixed(6));
      draft.longitude = Number(latlng.lng.toFixed(6));
      if (searchMark) { searchMark.remove(); searchMark = null; }
      $("#map-results").hidden = true;
      // Keep the map still where the host clicked; only zoom in from the city view.
      const at = [draft.latitude, draft.longitude];
      shownAt = at.join(",");
      if (slotMap.getZoom() < 16) slotMap.setView(at, 17);
      pickedLabel = "Naming this spot with OpenStreetMap…";
      refreshPreview();
      try {
        const found = await api(`/place-at?latitude=${draft.latitude}&longitude=${draft.longitude}`);
        if (seq !== pickSeq) return; // the host clicked somewhere else meanwhile
        if (found.found) {
          fill("area", found.area);
          fill("road_no", found.road_no);
          fill("building_name", found.building_name);
          pickedLabel = `Picked on the map: ${found.label || found.area}. Drag the pin to adjust.`;
          lookupPlace();
        } else {
          pickedLabel = "OpenStreetMap has no name for this spot. The pin is kept; type the area yourself.";
        }
      } catch (error) {
        if (seq !== pickSeq) return;
        pickedLabel = `${error.message}`;
      }
      refreshPreview();
    }
    // Search box: jump to a place (area, building, shop, road...), then the
    // host clicks the exact spot. Searches only on Enter / Search, as
    // Nominatim's rules do not allow search-as-you-type.
    let searchMark = null;
    function goTo(r) {
      $("#map-results").hidden = true;
      if (!slotMap) return;
      const at = [r.latitude, r.longitude];
      // An area opens at street level (its outline can cover half the city);
      // a building, shop or road opens close enough to click the exact spot.
      slotMap.setView(at, r.kind === "area" ? 15 : 18);
      if (searchMark) searchMark.remove();
      searchMark = L.circleMarker(at, { radius: 10, color: "#c0392b", weight: 2, fillOpacity: 0.12, interactive: false })
        .addTo(slotMap)
        .bindTooltip(esc(r.name), { permanent: true, direction: "top", offset: [0, -10] });
      $("#map-note").textContent = `Showing ${r.label}. Now click the exact spot for the slot.`;
    }
    if (!readonly) {
      const results = $("#map-results");
      let found = [];
      $("#map-search").addEventListener("submit", async (e) => {
        e.preventDefault();
        const q = $("#map-q").value.trim().replace(/\s+/g, " ");
        if (q.length < 2) { toast("Type at least 2 letters to search.", true); return; }
        const go = $("#map-go");
        go.disabled = true;
        go.textContent = "Searching…";
        try {
          found = (await api(`/place-search?q=${encodeURIComponent(q)}`)).results;
          if (found.length === 1) { goTo(found[0]); return; }
          results.innerHTML = found.length
            ? found.map((r, i) => `<li><button type="button" data-i="${i}"><b>${esc(r.name)}</b><span>${esc(r.label)}</span></button></li>`).join("")
            : `<li class="empty">Nothing called “${esc(q)}” was found near Dhaka. Try another name.</li>`;
          results.hidden = false;
          results.querySelector("button")?.focus();
        } catch (error) {
          toast(error.message, true);
        } finally {
          go.disabled = false;
          go.textContent = "Search";
        }
      });
      results.addEventListener("click", (e) => {
        const b = e.target.closest("button[data-i]");
        if (b) goTo(found[Number(b.dataset.i)]);
      });
      results.addEventListener("keydown", (e) => {
        if (e.key === "Escape") { results.hidden = true; $("#map-q").focus(); e.stopPropagation(); }
      });
    }

    // Full screen: the map box covers the window; Esc or the button closes it.
    const mapBox = $("#map-box");
    function setFull(on) {
      mapBox.classList.toggle("is-full", on);
      document.body.classList.toggle("map-full-open", on);
      const b = $("#map-full");
      b.textContent = on ? "✕ Exit full screen" : "⛶ Full screen";
      b.setAttribute("aria-pressed", String(on));
      if (slotMap) {
        on ? slotMap.scrollWheelZoom.enable() : slotMap.scrollWheelZoom.disable();
        setTimeout(() => slotMap.invalidateSize(), 60);
      }
      if (on) $("#map-q")?.focus();
    }
    $("#map-full").addEventListener("click", () => setFull(!mapBox.classList.contains("is-full")));
    function onEsc(e) {
      if (!mapBox.isConnected) { document.removeEventListener("keydown", onEsc); return; }
      if (e.key === "Escape" && mapBox.classList.contains("is-full") && $("#map-results").hidden) setFull(false);
    }
    document.addEventListener("keydown", onEsc);
    window.addEventListener("hashchange", () => document.body.classList.remove("map-full-open"), { once: true });

    $("#find-on-map").addEventListener("click", async () => {
      const typed = draft.area.trim().replace(/\s+/g, " ");
      if (!typed) { toast("Type an area first.", true); return; }
      const button = $("#find-on-map");
      button.disabled = true;
      button.textContent = "Searching…";
      try {
        place = await api(`/place-lookup?area=${encodeURIComponent(typed)}&osm=1`);
        draft.latitude = null; // show the area itself; click the map again to pick a spot
        draft.longitude = null;
        pickedLabel = "";
        refreshPreview();
        if (place.source === "unknown") toast(`OpenStreetMap has no place called “${typed}” in Dhaka.`, true);
      } catch (error) {
        toast(error.message, true);
      } finally {
        button.disabled = false;
        button.textContent = "Find on map";
      }
    });
    const baseRefresh = refreshPreview;
    refreshPreview = () => { baseRefresh(); drawMap(); };

    lookupPlace();
    refreshPreview();

    // Suggest existing areas and known Dhaka areas (hosts can still type a new one).
    api().then((d) => {
      const names = [...new Set([...d.options.areas.map((a) => a.name), ...(d.options.known_places || [])])].sort();
      $("#area-list").innerHTML = names.map((n) => `<option value="${esc(n)}">`).join("");
      known = { areas: d.options.areas.map((a) => a.name), codes: d.items.map((x) => x.code) };
      refreshPreview();
    }).catch(() => {});

    form.addEventListener("input", (e) => {
      if (e.target.name in draft) {
        draft[e.target.name] = e.target.value;
        if (e.target.name === "area") lookupPlace();
        e.target.classList.remove("is-invalid");
        const msg = view.querySelector(`[data-err="${e.target.name}"]`);
        if (msg) msg.textContent = "";
        refreshPreview();
      }
    });
    $("#types").onclick = (e) => {
      const b = e.target.closest("[data-type]");
      if (!b || readonly) return;
      const t = b.dataset.type;
      draft.types = draft.types.includes(t) ? draft.types.filter((x) => x !== t) : TYPES.filter((x) => x === t || draft.types.includes(x));
      b.classList.toggle("is-on", draft.types.includes(t));
      b.setAttribute("aria-pressed", String(draft.types.includes(t)));
      const msg = view.querySelector('[data-err="type"]');
      if (msg) msg.textContent = "";
      refreshPreview();
    };
    $("#statuses").onclick = (e) => {
      const b = e.target.closest("[data-status]");
      if (!b || readonly) return;
      draft.status = b.dataset.status;
      $("#statuses").querySelectorAll("button").forEach((x) => x.classList.toggle("is-on", x === b));
      refreshPreview();
    };

    $("#back").onclick = () => (location.hash = "#/");
    $("#cancel")?.addEventListener("click", () => (location.hash = "#/"));
    $("#to-edit")?.addEventListener("click", () => (location.hash = `#/edit/${id}`));
    $("#delete")?.addEventListener("click", () => removeSlot(id, slot.code, () => (location.hash = "#/")));

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (readonly) return;
      view.querySelectorAll("[data-err]").forEach((n) => (n.textContent = ""));
      view.querySelectorAll(".input").forEach((n) => n.classList.remove("is-invalid"));
      const local = {};
      if (!draft.area.trim()) local.area = "Area is required.";
      if (!draft.types.length) local.type = "Choose at least one vehicle type.";
      if (!draft.floor.trim()) local.floor = "Floor is required.";
      else if (!/^[A-Za-z0-9-]{1,10}$/.test(draft.floor.trim())) local.floor = "Use letters, digits or '-' (e.g. G, 2, B2).";
      const rate = String(draft.hourly_rate).trim();
      if (!rate) local.hourly_rate = "Rate is required.";
      else if (!/^\d+(\.\d{1,2})?$/.test(rate) || Number(rate) <= 0 || Number(rate) > 100000) {
        local.hourly_rate = "Enter an amount above 0, up to 100000, with at most 2 decimals.";
      }
      if (showErrors(local)) return;

      const save = $("#save");
      save.disabled = true;
      try {
        const saved = await api(id ? `/${id}` : "", {
          method: id ? "PUT" : "POST",
          // Main type: the slot's current one if still ticked, else the first ticked.
          body: JSON.stringify({ ...draft, type: draft.types.includes(slot.type) ? slot.type : draft.types[0],
                                 hourly_rate: String(draft.hourly_rate).trim() }),
        });
        toast(id ? `Slot ${saved.code} updated.` : `Slot ${saved.code} created.`);
        location.hash = "#/";
      } catch (error) {
        if (!showErrors(error.fields || {})) toast(error.message, true);
        save.disabled = false;
      }
    });

    function showErrors(errors) {
      let any = false;
      for (const [field, message] of Object.entries(errors)) {
        const slotEl = view.querySelector(`[data-err="${field}"]`);
        if (!slotEl) continue;
        slotEl.textContent = message;
        view.querySelector(`[name="${field}"]`)?.classList.add("is-invalid");
        any = true;
      }
      return any;
    }
  }

  /* ------------------------------------------------ gate box (Module 3 F1, Nora) */

  // Under a slot: "Check gate history" lists the gates the host added for the slot's area;
  // clicking a gate shows the vehicles its attendants logged, with fee and overstay.
  const GATES = "/api/v1/host/gates";
  const KINDS = { both: "Entry & exit", entry: "Entry only", exit: "Exit only" };

  async function gateApi(path = "", options = {}) {
    let response;
    try {
      response = await ParkingLagbeAPI.request(`${GATES}${path}`, {
        headers: { "Content-Type": "application/json" }, cache: "no-store", ...options,
      });
    } catch {
      throw new Error("Cannot reach the server. Is the API running?");
    }
    if (response.status === 401) {
      location.assign(`../../auth.html?mode=login&next=${encodeURIComponent(location.pathname)}`);
      throw new Error("Sign in to continue.");
    }
    if (response.status === 204) return null;
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(formatDetail(data.detail) || `Request failed (${response.status})`);
    return data;
  }

  function mountGateBox(box, slot, openNow) {
    let editing = null; // the gate shown in the form, or null when adding

    function renderClosed() {
      box.innerHTML = `
        <div class="gb-head">
          <div>
            <p class="lbl">GATES &amp; VEHICLE LOG</p>
            <p class="muted gb-sub">See the gates of ${esc(slot.area)} and every vehicle its attendants logged in and out.</p>
          </div>
          <button class="btn btn-primary" id="gb-open" type="button">Check gate history</button>
        </div>`;
      box.querySelector("#gb-open").onclick = openGates;
    }

    async function openGates() {
      box.innerHTML = `<p class="muted">Loading gates…</p>`;
      try {
        renderGates(await gateApi(`?area_id=${slot.area_id}`));
      } catch (error) {
        box.innerHTML = `<p class="empty">${esc(error.message)}</p>
          <p class="gb-actions"><button class="btn" id="gb-retry" type="button">Try again</button></p>`;
        box.querySelector("#gb-retry").onclick = openGates;
      }
    }

    function allowedKinds(data) {
      // Same rule as the server: one two-way gate OR separate entry/exit gates, never both.
      const others = data.gates.filter((g) => !editing || g.id !== editing.id).map((g) => g.kind);
      return {
        both: others.length === 0,
        entry: !others.includes("both"),
        exit: !others.includes("both"),
      };
    }

    function gateCard(g) {
      const staff = g.attendants_count ? `Attendant: ${g.attendants.map(esc).join(", ")}` : "No attendant assigned";
      return `<div class="gb-gate ${g.is_active ? "" : "is-off"}">
        <button class="gb-gate-main" type="button" data-log="${g.id}" title="See the vehicles logged at this gate">
          <span class="gb-name">${esc(g.name)}</span>
          <span class="gb-kind k-${esc(g.kind)}">${esc(g.kind_label)}</span>
          <small>${esc(staff)} · ${g.log_count} vehicle log${g.log_count === 1 ? "" : "s"}${g.is_active ? "" : " · Turned off"}</small>
        </button>
        <div class="gb-gate-actions">
          <button class="btn btn-sm" type="button" data-edit-gate="${g.id}">Edit</button>
          <button class="btn btn-sm btn-danger" type="button" data-del-gate="${g.id}">Delete</button>
        </div>
      </div>`;
    }

    function renderGates(data) {
      const ok = allowedKinds(data);
      const first = ok.both ? "both" : ok.entry ? "entry" : "";
      const kind = editing ? editing.kind : first;
      box.innerHTML = `
        <div class="gb-head">
          <div>
            <p class="lbl">GATES AT ${esc(data.area.name.toUpperCase())}</p>
            <p class="muted gb-sub">Click a gate to see the vehicles logged there.</p>
          </div>
          <button class="btn" id="gb-hide" type="button">Hide</button>
        </div>
        ${data.note ? `<p class="gb-note">${esc(data.note)}</p>` : ""}
        <div class="gb-gates">${data.gates.length ? data.gates.map(gateCard).join("") : `<p class="empty">No gates yet. Add the first one below.</p>`}</div>
        <form class="gb-form" id="gb-form" novalidate>
          <p class="lbl">${editing ? `EDIT ${esc(editing.name.toUpperCase())}` : "ADD A GATE"}</p>
          <div class="gb-form-row">
            <div class="field">
              <label class="lbl" for="gb-name">GATE NAME</label>
              <input class="input" id="gb-name" maxlength="60" autocomplete="off" placeholder="e.g. Main Gate" value="${esc(editing ? editing.name : "")}">
            </div>
            <div class="field">
              <label class="lbl" for="gb-kind">USED FOR</label>
              <select class="input" id="gb-kind">
                ${Object.entries(KINDS).map(([k, label]) => `<option value="${k}" ${ok[k] ? "" : "disabled"} ${k === kind ? "selected" : ""}>${label}${k === "both" ? " (one gate for both)" : ""}</option>`).join("")}
              </select>
            </div>
          </div>
          ${editing ? `<label class="check"><input type="checkbox" id="gb-active" ${editing.is_active ? "checked" : ""}><span>Gate is on (attendants can log vehicles here)</span></label>` : ""}
          <p class="note">A small car park has one gate used for entry and exit. A bigger one can have separate entry and exit gates; the two layouts cannot be mixed in one area.</p>
          <p class="err" id="gb-err"></p>
          <div class="form-actions">
            <span class="spacer"></span>
            ${editing ? `<button class="btn" id="gb-cancel" type="button">Cancel</button>` : ""}
            <button class="btn btn-primary" id="gb-save" type="submit" ${first || editing ? "" : "disabled"}>${editing ? "Save gate" : "Add gate"}</button>
          </div>
        </form>`;

      box.querySelector("#gb-hide").onclick = () => { editing = null; renderClosed(); };
      box.querySelectorAll("[data-log]").forEach((b) => (b.onclick = () => openLog(data.gates.find((g) => g.id === Number(b.dataset.log)), data)));
      box.querySelectorAll("[data-edit-gate]").forEach((b) => (b.onclick = () => {
        editing = data.gates.find((g) => g.id === Number(b.dataset.editGate));
        renderGates(data);
        box.querySelector("#gb-name").focus();
      }));
      box.querySelectorAll("[data-del-gate]").forEach((b) => (b.onclick = async () => {
        const gate = data.gates.find((g) => g.id === Number(b.dataset.delGate));
        if (!confirm(`Delete ${gate.name}? Attendants must be moved off it first and it must have no log.`)) return;
        try {
          await gateApi(`/${gate.id}`, { method: "DELETE" });
          toast(`${gate.name} deleted.`);
          editing = null;
          openGates();
        } catch (error) { toast(error.message, true); }
      }));
      box.querySelector("#gb-cancel")?.addEventListener("click", () => { editing = null; renderGates(data); });
      box.querySelector("#gb-form").addEventListener("submit", async (e) => {
        e.preventDefault();
        const err = box.querySelector("#gb-err");
        const name = box.querySelector("#gb-name").value.trim();
        err.textContent = "";
        if (name.length < 2) { err.textContent = "Enter a gate name, for example Main Gate."; return; }
        const body = { name, kind: box.querySelector("#gb-kind").value };
        const save = box.querySelector("#gb-save");
        save.disabled = true;
        try {
          if (editing) {
            body.is_active = box.querySelector("#gb-active").checked;
            await gateApi(`/${editing.id}`, { method: "PUT", body: JSON.stringify(body) });
            toast(`${name} saved.`);
          } else {
            await gateApi("", { method: "POST", body: JSON.stringify({ ...body, area_id: slot.area_id }) });
            toast(`${name} added.`);
          }
          editing = null;
          openGates();
        } catch (error) {
          err.textContent = error.message;
          save.disabled = false;
        }
      });
    }

    function openLog(gate, data) {
      box.innerHTML = `
        <div class="gb-head">
          <div>
            <p class="lbl">VEHICLE LOG · ${esc(data.area.name.toUpperCase())}</p>
            <h2 class="gb-title">${esc(gate.name)} <span class="gb-kind k-${esc(gate.kind)}">${esc(gate.kind_label)}</span></h2>
            <p class="muted gb-sub">${gate.attendants_count ? `Attendant: ${gate.attendants.map(esc).join(", ")}` : "No attendant assigned yet"}${gate.is_active ? "" : " · Turned off"}</p>
          </div>
          <button class="btn" id="gb-back" type="button">← All gates</button>
        </div>
        <div id="gb-log"></div>`;
      box.querySelector("#gb-back").onclick = () => renderGates(data);
      GateLog.mount(box.querySelector("#gb-log"), ({ start, end }) => {
        const params = new URLSearchParams();
        if (start) params.set("start", start);
        if (end) params.set("end", end);
        return gateApi(`/${gate.id}/history${params.toString() ? `?${params}` : ""}`);
      });
    }

    renderClosed();
    if (openNow) openGates();
  }

  /* ---------------------------------------------------------------- router */

  function route() {
    const [, name, id, extra] = (location.hash || "#/").slice(1).split("/");
    window.scrollTo(0, 0);
    if (name === "new") return renderForm("new");
    if (name === "edit" && id) return renderForm("edit", id);
    if (name === "view" && id) return renderForm("view", id, extra === "gates");
    return renderList();
  }
  /* ------------------------------------------------------- host-only access */

  async function start() {
    const userNode = document.getElementById("signed-in-user");
    try {
      const response = await ParkingLagbeAPI.request("/api/v1/auth/me", { cache: "no-store" });
      if (!response.ok) {
        location.assign(`../../auth.html?mode=login&next=${encodeURIComponent(location.pathname)}`);
        return;
      }
      const { user } = await response.json();
      if (user.role !== "host") { location.assign("../../index.html"); return; }
      userNode.textContent = `Signed in as ${user.full_name}`;
    } catch (error) {
      userNode.textContent = "Account service unavailable";
      view.innerHTML = `<p class="empty">Cannot reach the server. Is the API running?</p>`;
      return;
    }
    document.getElementById("logout-button").addEventListener("click", async () => {
      await ParkingLagbeAPI.request("/api/v1/auth/logout", { method: "POST" });
      location.assign("../../index.html");
    });
    window.addEventListener("hashchange", route);
    route();
  }
  start();
})();
