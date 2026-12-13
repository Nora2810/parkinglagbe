/* Module 1 F3 – live availability dashboard behaviour. */

(() => {
  "use strict";

  const api = window.ParkingLagbeAPI;
  const REFRESH_MS = 5000;

  const state = {
    snapshot: null,
    filters: { floor: null, type: null, areaId: null },
    selectedAreaId: null,
    selectedSlotId: null,
    bookingSlot: null,
    vehicles: [],
    pollTimer: null,
    loading: false,
    toastTimer: null,
    pillSignature: "",
  };

  const el = (id) => document.getElementById(id);
  const escapeHtml = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (char) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    })[char]);

  function filterQuery() {
    const params = new URLSearchParams();
    if (state.filters.floor) params.set("floor", state.filters.floor);
    if (state.filters.type) params.set("type", state.filters.type);
    if (state.filters.areaId) params.set("area_id", state.filters.areaId);
    return params.toString();
  }

  function setLiveStatus(live) {
    const node = el("live-status");
    node.classList.toggle("is-live", live);
    node.classList.toggle("is-offline", !live);
    node.textContent = live ? "Refreshing every 5 seconds" : "Connection problem; retrying";
  }

  async function loadMyBookings() {
    const container = el("my-bookings-list");
    try {
      const response = await api.request("/api/v1/bookings/mine", { cache: "no-store" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const { bookings } = await response.json();
      container.innerHTML = bookings.length ? bookings.map((booking) => `
        <div class="record-row"><span><strong>${escapeHtml(booking.slot_code)}</strong> · ${escapeHtml(booking.area_name)} · ${escapeHtml(booking.vehicle_plate)}</span>
        <span>${new Date(`${booking.start_at}Z`).toLocaleString()} – ${new Date(`${booking.end_at}Z`).toLocaleString()}</span><span>${escapeHtml(booking.status)}</span></div>`).join("")
        : '<p class="muted">You have no bookings yet.</p>';
    } catch (error) {
      container.textContent = "Could not load your bookings. Refresh the page to retry.";
      console.error("User bookings failed:", error);
    }
  }

  function showToast(message) {
    const node = el("toast");
    node.textContent = message;
    node.classList.add("is-visible");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(() => node.classList.remove("is-visible"), 3200);
  }

  async function loadDashboard() {
    if (state.loading) return;
    state.loading = true;
    try {
      const suffix = filterQuery();
      const response = await api.request(`/api/v1/availability/dashboard${suffix ? `?${suffix}` : ""}`, {
        cache: "no-store",
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      render(await response.json());
      setLiveStatus(true);
    } catch (error) {
      setLiveStatus(false);
      console.error("Availability snapshot failed:", error);
    } finally {
      state.loading = false;
    }
  }

  function toLocalInputValue(date) {
    const localDate = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
    return localDate.toISOString().slice(0, 16);
  }

  function vehicleTypeCode(type) {
    return ({ Car: "C", Bike: "B", Electric: "EV", Handicap: "H" })[type] || "?";
  }

  function updateVehicleTypeBadge() {
    const vehicleId = el("booking-form").elements.namedItem("vehicle_id").value;
    const vehicle = state.vehicles.find((item) => String(item.id) === vehicleId);
    el("vehicle-type-badge").textContent = vehicle
      ? `${vehicleTypeCode(vehicle.vehicle_type)} · ${vehicle.vehicle_type}`
      : "Choose a vehicle";
    const message = el("vehicle-message");
    const submitButton = el("submit-booking");
    const matchesSlot = Boolean(vehicle && state.bookingSlot
      && vehicle.vehicle_type === state.bookingSlot.type);
    if (vehicle && state.bookingSlot && !matchesSlot) {
      message.textContent = `This is a ${state.bookingSlot.type} slot, but the selected vehicle is ${vehicle.vehicle_type}. Choose a matching vehicle or slot.`;
    } else if (vehicle && matchesSlot) {
      message.textContent = "";
    }
    submitButton.disabled = !matchesSlot;
  }

  async function loadRegisteredVehicles() {
    const select = el("booking-form").elements.namedItem("vehicle_id");
    const submitButton = el("submit-booking");
    const message = el("vehicle-message");
    const registerLink = el("vehicle-register-link");
    select.disabled = true;
    submitButton.disabled = true;
    message.textContent = "";
    registerLink.hidden = true;
    try {
      const response = await api.request("/api/v1/vehicles", { cache: "no-store" });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const result = await response.json();
      state.vehicles = Array.isArray(result.vehicles) ? result.vehicles : [];
      if (!state.vehicles.length) {
        select.innerHTML = '<option value="">No registered vehicles</option>';
        message.textContent = "Register a vehicle before booking from live availability.";
        registerLink.hidden = false;
        updateVehicleTypeBadge();
        return;
      }
      select.innerHTML = `<option value="">Choose a vehicle</option>${state.vehicles.map((vehicle) => {
        const type = escapeHtml(vehicle.vehicle_type);
        const plate = escapeHtml(vehicle.plate);
        const code = vehicleTypeCode(vehicle.vehicle_type);
        return `<option value="${Number(vehicle.id)}">${plate} · ${code} (${type})</option>`;
      }).join("")}`;
      select.disabled = false;
      const matchingVehicle = state.vehicles.find((vehicle) => vehicle.vehicle_type === state.bookingSlot?.type);
      select.value = String((matchingVehicle || state.vehicles[0]).id);
      updateVehicleTypeBadge();
    } catch (error) {
      state.vehicles = [];
      select.innerHTML = '<option value="">Could not load vehicles</option>';
      message.textContent = "Could not load your registered vehicles. Refresh and try again.";
      console.error("Registered vehicles failed to load:", error);
      updateVehicleTypeBadge();
    }
  }

  async function openBookingDialog(slot) {
    state.bookingSlot = slot;
    el("booking-slot").textContent = `${slot.code} · ${slot.type} · floor ${slot.floor}`;
    el("booking-message").textContent = "";
    el("booking-alternatives").replaceChildren();
    el("vehicle-message").textContent = "";

    const start = new Date(Date.now() + 60 * 60 * 1000);
    const end = new Date(start.getTime() + 60 * 60 * 1000);
    const form = el("booking-form");
    form.elements.namedItem("start_at").value = toLocalInputValue(start);
    form.elements.namedItem("end_at").value = toLocalInputValue(end);
    el("booking-dialog").showModal();
    await loadRegisteredVehicles();
  }

  function showAlternatives(alternatives) {
    const container = el("booking-alternatives");
    container.replaceChildren();
    alternatives.forEach((slot) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "alternative-slot";
      button.dataset.slotId = slot.id;
      button.dataset.slotCode = slot.code;
      button.dataset.floor = slot.floor;
      button.textContent = `${slot.code} · ${slot.area_name} · floor ${slot.floor}`;
      container.append(button);
    });
  }

  async function submitBooking(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const vehicleId = form.elements.namedItem("vehicle_id").value;
    const vehicle = state.vehicles.find((item) => String(item.id) === vehicleId);
    if (!vehicle) {
      el("vehicle-message").textContent = "Choose a registered vehicle to continue.";
      return;
    }
    const plate = vehicle.plate;
    const startValue = form.elements.namedItem("start_at").value;
    const endValue = form.elements.namedItem("end_at").value;
    const submitButton = el("submit-booking");

    if (!state.bookingSlot) return;
    el("booking-message").textContent = "";
    el("booking-alternatives").replaceChildren();
    submitButton.disabled = true;

    try {
      const response = await api.request("/api/v1/bookings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          slot_id: state.bookingSlot.id,
          vehicle_plate: plate,
          start_at: new Date(startValue).toISOString(),
          end_at: new Date(endValue).toISOString(),
        }),
      });
      const result = await response.json();

      if (response.status === 409) {
        try {
          sessionStorage.setItem("parkinglagbe.bookingConflict", JSON.stringify({
            message: result.detail?.message || "That time conflicts with another booking.",
            alternatives: result.detail?.alternatives || [],
            conflict: result.detail?.conflict || null,
            slot: state.bookingSlot,
            vehiclePlate: plate,
            startAt: new Date(startValue).toISOString(),
            endAt: new Date(endValue).toISOString(),
            area: state.snapshot?.areas.find((item) => item.id === state.bookingSlot.area_id) || null,
          }));
          window.location.href = "booking-conflict.html";
        } catch (storageError) {
          el("booking-message").textContent = "That time conflicts with another booking, but the conflict screen could not be opened. Please try again.";
        }
        return;
      }
      if (!response.ok) {
        const detail = result.detail;
        el("booking-message").textContent = typeof detail === "string"
          ? detail
          : "Could not create the booking. Check the plate and requested times.";
        return;
      }

      const selectedArea = state.snapshot?.areas.find((item) => item.id === state.bookingSlot.area_id) || null;
      sessionStorage.setItem("parkinglagbe.bookingResolved", JSON.stringify({
        booking: result,
        slot: state.bookingSlot,
        area: selectedArea,
        vehiclePlate: plate,
        startAt: new Date(startValue).toISOString(),
        endAt: new Date(endValue).toISOString(),
      }));
      window.location.href = "booking-resolved.html";
    } catch (error) {
      el("booking-message").textContent = "Could not reach the booking service. Try again.";
      console.error("Booking request failed:", error);
    } finally {
      submitButton.disabled = state.vehicles.length === 0;
    }
  }

  function renderSummary(summary) {
    const cards = [
      { label: "BOOKABLE SLOTS", value: summary.bookable, caption: `across ${summary.area_count} parking areas`, tone: "" },
      { label: "VACANT", value: summary.vacant, caption: "free to book now", tone: "vacant" },
      { label: "OCCUPIED", value: summary.occupied, caption: "vehicles inside or booked now", tone: "" },
      { label: "RESERVED LATER", value: summary.reserved, caption: "upcoming app bookings", tone: "reserved" },
      { label: "MAINTENANCE", value: summary.maintenance, caption: "excluded from counts", tone: "maintenance" },
    ];
    el("summary").innerHTML = cards.map((card) => `
      <article class="summary-card">
        <p class="label">${card.label}</p>
        <p class="value ${card.tone}">${card.value}</p>
        <p class="caption">${card.caption}</p>
      </article>`).join("");
  }

  function renderFilterPills(options) {
    const floors = [{ value: "", label: "All floors" }, ...options.floors.map((floor) => ({
      value: floor,
      label: floor.toUpperCase() === "G" ? "Floor G" : `Floor ${floor}`,
    }))];
    const types = [{ value: "", label: "All types" }, ...options.types.map((type) => ({
      value: type,
      label: type,
    }))];
    const signature = JSON.stringify([floors, types]);
    if (signature === state.pillSignature) return;
    state.pillSignature = signature;

    const markup = (items, group) => items.map((item) => `
      <button type="button" class="pill" data-filter="${group}" data-value="${escapeHtml(item.value)}"
              aria-pressed="false">${escapeHtml(item.label)}</button>`).join("");

    el("floor-filters").innerHTML = markup(floors, "floor");
    el("type-filters").innerHTML = markup(types, "type");
  }

  function syncPills() {
    document.querySelectorAll(".pill").forEach((pill) => {
      const current = state.filters[pill.dataset.filter];
      const active = (current || "") === pill.dataset.value;
      pill.classList.toggle("is-active", active);
      pill.setAttribute("aria-pressed", String(active));
    });
  }

  function renderAreas(areas) {
    el("area-list").innerHTML = areas.map((area) => {
      const occupancy = area.bookable ? Math.round((area.occupied / area.bookable) * 100) : 0;
      return `
        <button type="button" class="area-card ${area.id === state.selectedAreaId ? "is-selected" : ""}"
                data-area-id="${area.id}" aria-pressed="${area.id === state.selectedAreaId}">
          <p class="area-name">${escapeHtml(area.name)}</p>
          <p class="area-address">${escapeHtml(area.address || "")}</p>
          <span class="area-vacant">${area.vacant}</span>
          <span class="area-vacant-label">vacant</span>
          <div class="bar"><div class="bar-fill" style="width:${occupancy}%"></div></div>
          <p class="area-caption">${area.occupied} occupied · ${area.reserved} reserved later · ${area.bookable} bookable slots</p>
        </button>`;
    }).join("");
  }

  function renderSlotMap(data) {
    const area = data.areas.find((item) => item.id === state.selectedAreaId);
    el("selected-area-name").textContent = area ? area.name : "—";
    el("selected-area-address").textContent = area ? area.address || "" : "";
    el("showing").textContent = area
      ? `Showing ${area.vacant} vacant of ${area.bookable} slots`
      : "No areas match these filters";

    const areaSlots = data.slots.filter((slot) => slot.area_id === state.selectedAreaId);
    // The API returns one flat slot list; group it here for the map.
    const floorOrder = (value) => value.toUpperCase() === "G" ? -1 : (Number(value) || 99);
    const floors = [...new Set(areaSlots.map((slot) => slot.floor))]
      .sort((a, b) => floorOrder(a) - floorOrder(b) || a.localeCompare(b));
    const groups = floors.map((floor) => {
      const slots = areaSlots.filter((slot) => slot.floor === floor);
      const vacant = slots.filter((slot) => slot.state === "vacant" || slot.state === "reserved").length;
      const occupied = slots.filter((slot) => slot.state === "occupied").length;
      const reserved = slots.filter((slot) => slot.state === "reserved").length;
      const label = floor.toUpperCase() === "G" ? "Ground floor" : `Floor ${floor}`;
      const cards = slots.map((slot) => `
        <button type="button" class="slot slot--${slot.state} ${slot.id === state.selectedSlotId ? "is-selected" : ""}"
                data-slot-id="${slot.id}" data-state="${slot.state}"
                aria-pressed="${slot.id === state.selectedSlotId}">
          <span class="slot-code">${escapeHtml(slot.code)}</span>
          <span class="slot-type">${escapeHtml(slot.type_code)}</span>
          <span class="slot-state">${slot.state.charAt(0).toUpperCase()}${slot.state.slice(1)}</span>
        </button>`).join("");
      return `
        <div class="floor-group">
          <div class="floor-head">
            <h3 class="floor-name">${escapeHtml(label)}</h3>
            <p class="floor-count">${vacant} vacant · ${occupied} occupied · ${reserved} reserved later</p>
          </div>
          <div class="slot-grid">${cards}</div>
        </div>`;
    });
    el("floor-groups").innerHTML = groups.join("");

    const selected = areaSlots.find((slot) => slot.id === state.selectedSlotId);
    el("book-selected").disabled = !selected || selected.state === "maintenance";
    const hint = el("booking-hint");
    if (selected?.state === "occupied") {
      hint.textContent = "Occupied now. Select a future time and the system will check whether this slot is free then.";
    } else if (selected?.state === "reserved") {
      hint.textContent = "Reserved for a later booking. You can still choose it; availability will be checked for your requested time.";
    } else {
      hint.textContent = "Select any active slot. Availability is checked for your requested booking time.";
    }
  }

  function render(data) {
    state.snapshot = data;
    renderFilterPills(data.options);
    syncPills();

    if (!data.areas.some((area) => area.id === state.selectedAreaId)) {
      state.selectedAreaId = data.areas.length ? data.areas[0].id : null;
      state.selectedSlotId = null;
    }
    if (!data.slots.some((slot) => slot.id === state.selectedSlotId)) state.selectedSlotId = null;

    renderSummary(data.summary);
    renderAreas(data.areas);
    renderSlotMap(data);
  }

  function startPolling() {
    if (state.pollTimer) return;
    state.pollTimer = setInterval(loadDashboard, REFRESH_MS);
  }

  document.addEventListener("click", (event) => {
    const alternative = event.target.closest(".alternative-slot");
    if (alternative) {
      state.bookingSlot = {
        id: Number(alternative.dataset.slotId),
        code: alternative.dataset.slotCode,
        floor: alternative.dataset.floor,
        type: state.bookingSlot.type,
      };
      el("booking-slot").textContent = `${state.bookingSlot.code} · ${state.bookingSlot.type} · floor ${state.bookingSlot.floor}`;
      el("booking-message").textContent = "Alternative selected. Submit again to check and book it.";
      el("booking-alternatives").replaceChildren();
      return;
    }

    if (event.target.closest("#cancel-booking")) {
      el("booking-dialog").close();
      return;
    }

    const pill = event.target.closest(".pill");
    if (pill) {
      const group = pill.dataset.filter;
      state.filters[group] = pill.dataset.value || null;
      state.selectedSlotId = null;
      loadDashboard();
      return;
    }

    const area = event.target.closest(".area-card");
    if (area) {
      state.selectedAreaId = Number(area.dataset.areaId);
      state.selectedSlotId = null;
      if (state.snapshot) render(state.snapshot);
      return;
    }

    const slot = event.target.closest(".slot");
    if (slot) {
      if (slot.dataset.state === "maintenance") {
        showToast("This slot is in maintenance and cannot be booked.");
        return;
      }
      const slotId = Number(slot.dataset.slotId);
      state.selectedSlotId = state.selectedSlotId === slotId ? null : slotId;
      if (state.snapshot) render(state.snapshot);
      return;
    }

    if (event.target.closest("#reset-filters")) {
      state.filters = { floor: null, type: null, areaId: null };
      state.selectedSlotId = null;
      loadDashboard();
      return;
    }

    if (event.target.closest("#book-selected")) {
      const selected = state.snapshot?.slots.find((slot) => slot.id === state.selectedSlotId);
      if (selected) openBookingDialog(selected);
    }
  });

  el("booking-form").addEventListener("submit", submitBooking);
  el("booking-form").elements.namedItem("vehicle_id").addEventListener("change", updateVehicleTypeBadge);

  el("logout-button").addEventListener("click", async () => {
    await api.request("/api/v1/auth/logout", { method: "POST" });
    window.location.assign("../../index.html");
  });

  async function initialize() {
    try {
      const response = await api.request("/api/v1/auth/me", { cache: "no-store" });
      if (!response.ok) {
        window.location.assign("../../auth.html?mode=login&next=%2Fmembers%2Fmember_3%2Favailability.html");
        return;
      }
      const { user } = await response.json();
      if (user.role !== "driver") { window.location.assign("../../index.html"); return; }
      el("signed-in-user").textContent = `${user.full_name} · Driver`;
      await Promise.all([loadDashboard(), loadMyBookings()]);
      startPolling();
    } catch (error) {
      setLiveStatus(false);
      console.error("Account lookup failed:", error);
    }
  }
  initialize();
})();
