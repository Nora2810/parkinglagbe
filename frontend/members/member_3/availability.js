/* Module 1 F3: live availability dashboard behavior.
   This file runs in the browser. It loads the API data, draws the page,
   and responds to clicks on filters, areas, slots, and booking controls.

   Quick JavaScript guide:
   - function name() is like Python's def name().
   - const stores a value that this code will not replace; let is for values
     that change as the page runs.
   - async/await lets this code wait for an API response before using it.
   - getElement() finds an HTML element so JavaScript can read or update it. */

function startAvailabilityPage() {
  "use strict";

  const api = window.ParkingLagbeAPI;
  const REFRESH_MS = 5000;

  // This object holds the page's current data and selections.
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

  // Find one HTML element by its id, such as "area-list".
  function getElement(id) {
    return document.getElementById(id);
  }

  // Escape text before placing it into an HTML string.
  function escapeHtml(value) {
    let text = "";
    if (value !== null && value !== undefined) {
      text = String(value);
    }

    return text.replace(/[&<>"']/g, function (character) {
      const replacements = {
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
      };
      return replacements[character];
    });
  }

  // Convert the selected filters into a query string for the API.
  function buildFilterQuery() {
    const params = new URLSearchParams();

    if (state.filters.floor) {
      params.set("floor", state.filters.floor);
    }
    if (state.filters.type) {
      params.set("type", state.filters.type);
    }
    if (state.filters.areaId) {
      params.set("area_id", state.filters.areaId);
    }

    return params.toString();
  }

  function setLiveStatus(isLive) {
    const status = getElement("live-status");
    status.classList.toggle("is-live", isLive);
    status.classList.toggle("is-offline", !isLive);

    if (isLive) {
      status.textContent = "Refreshing every 5 seconds";
    } else {
      status.textContent = "Connection problem; retrying";
    }
  }

  // Load the driver's bookings for the small list near the bottom of the page.
  async function loadMyBookings() {
    const container = getElement("my-bookings-list");

    try {
      const response = await api.request("/api/v1/bookings/mine", { cache: "no-store" });
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }

      const result = await response.json();
      const bookings = result.bookings;

      if (bookings.length === 0) {
        container.innerHTML = '<p class="muted">You have no bookings yet.</p>';
        return;
      }

      let bookingRows = "";
      for (let index = 0; index < bookings.length; index += 1) {
        const booking = bookings[index];
        const start = new Date(`${booking.start_at}Z`).toLocaleString();
        const end = new Date(`${booking.end_at}Z`).toLocaleString();
        bookingRows += `
          <div class="record-row">
            <span><strong>${escapeHtml(booking.slot_code)}</strong> · ${escapeHtml(booking.area_name)} · ${escapeHtml(booking.vehicle_plate)}</span>
            <span>${start} – ${end}</span>
            <span>${escapeHtml(booking.status)}</span>
          </div>`;
      }

      container.innerHTML = bookingRows;
    } catch (error) {
      container.textContent = "Could not load your bookings. Refresh the page to retry.";
      console.error("User bookings failed:", error);
    }
  }

  function showToast(message) {
    const toast = getElement("toast");
    toast.textContent = message;
    toast.classList.add("is-visible");

    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(function () {
      toast.classList.remove("is-visible");
    }, 3200);
  }

  // Ask the backend for the dashboard data using the current filters.
  async function loadDashboard() {
    if (state.loading) {
      return;
    }

    state.loading = true;

    try {
      const query = buildFilterQuery();
      let url = "/api/v1/availability/dashboard";
      if (query) {
        url += `?${query}`;
      }

      const response = await api.request(url, { cache: "no-store" });
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }

      const dashboardData = await response.json();
      renderDashboard(dashboardData);
      setLiveStatus(true);
    } catch (error) {
      setLiveStatus(false);
      console.error("Availability snapshot failed:", error);
    } finally {
      state.loading = false;
    }
  }

  // Convert a Date into the local format used by datetime-local input fields.
  function toLocalInputValue(date) {
    const localDate = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
    return localDate.toISOString().slice(0, 16);
  }

  function getVehicleTypeCode(type) {
    if (type === "Car") return "C";
    if (type === "Bike") return "B";
    if (type === "Electric") return "EV";
    if (type === "Handicap") return "H";
    return "?";
  }

  function findVehicle(vehicleId) {
    for (let index = 0; index < state.vehicles.length; index += 1) {
      if (String(state.vehicles[index].id) === vehicleId) {
        return state.vehicles[index];
      }
    }
    return null;
  }

  function updateVehicleTypeBadge() {
    const form = getElement("booking-form");
    const vehicleId = form.elements.namedItem("vehicle_id").value;
    const vehicle = findVehicle(vehicleId);
    const badge = getElement("vehicle-type-badge");
    const message = getElement("vehicle-message");
    const submitButton = getElement("submit-booking");

    if (vehicle) {
      badge.textContent = `${getVehicleTypeCode(vehicle.vehicle_type)} · ${vehicle.vehicle_type}`;
    } else {
      badge.textContent = "Choose a vehicle";
    }

    const slotMatchesVehicle = Boolean(
      vehicle && state.bookingSlot && vehicle.vehicle_type === state.bookingSlot.type
    );

    if (vehicle && state.bookingSlot && !slotMatchesVehicle) {
      message.textContent = `This is a ${state.bookingSlot.type} slot, but the selected vehicle is ${vehicle.vehicle_type}. Choose a matching vehicle or slot.`;
    } else if (vehicle && slotMatchesVehicle) {
      message.textContent = "";
    }

    submitButton.disabled = !slotMatchesVehicle;
  }

  // Load the driver's approved vehicles into the booking form.
  async function loadRegisteredVehicles() {
    const form = getElement("booking-form");
    const vehicleSelect = form.elements.namedItem("vehicle_id");
    const submitButton = getElement("submit-booking");
    const message = getElement("vehicle-message");
    const registerLink = getElement("vehicle-register-link");

    vehicleSelect.disabled = true;
    submitButton.disabled = true;
    message.textContent = "";
    registerLink.hidden = true;

    try {
      const response = await api.request("/api/v1/vehicles", { cache: "no-store" });
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }

      const result = await response.json();
      if (Array.isArray(result.vehicles)) {
        state.vehicles = result.vehicles;
      } else {
        state.vehicles = [];
      }

      if (state.vehicles.length === 0) {
        vehicleSelect.innerHTML = '<option value="">No registered vehicles</option>';
        message.textContent = "Register a vehicle before booking from live availability.";
        registerLink.hidden = false;
        updateVehicleTypeBadge();
        return;
      }

      let vehicleOptions = '<option value="">Choose a vehicle</option>';
      for (let index = 0; index < state.vehicles.length; index += 1) {
        const vehicle = state.vehicles[index];
        const type = escapeHtml(vehicle.vehicle_type);
        const plate = escapeHtml(vehicle.plate);
        const typeCode = getVehicleTypeCode(vehicle.vehicle_type);
        vehicleOptions += `<option value="${Number(vehicle.id)}">${plate} · ${typeCode} (${type})</option>`;
      }
      vehicleSelect.innerHTML = vehicleOptions;
      vehicleSelect.disabled = false;

      let matchingVehicle = null;
      for (let index = 0; index < state.vehicles.length; index += 1) {
        if (state.vehicles[index].vehicle_type === state.bookingSlot.type) {
          matchingVehicle = state.vehicles[index];
          break;
        }
      }

      if (matchingVehicle) {
        vehicleSelect.value = String(matchingVehicle.id);
      } else {
        vehicleSelect.value = String(state.vehicles[0].id);
      }

      updateVehicleTypeBadge();
    } catch (error) {
      state.vehicles = [];
      vehicleSelect.innerHTML = '<option value="">Could not load vehicles</option>';
      message.textContent = "Could not load your registered vehicles. Refresh and try again.";
      console.error("Registered vehicles failed to load:", error);
      updateVehicleTypeBadge();
    }
  }

  // Open the booking dialog and fill in its default one-hour time window.
  async function openBookingDialog(slot) {
    state.bookingSlot = slot;
    getElement("booking-slot").textContent = `${slot.code} · ${slot.type} · floor ${slot.floor}`;
    getElement("booking-message").textContent = "";
    getElement("booking-alternatives").replaceChildren();
    getElement("vehicle-message").textContent = "";

    const start = new Date(Date.now() + 60 * 60 * 1000);
    const end = new Date(start.getTime() + 60 * 60 * 1000);
    const form = getElement("booking-form");
    form.elements.namedItem("start_at").value = toLocalInputValue(start);
    form.elements.namedItem("end_at").value = toLocalInputValue(end);
    getElement("booking-dialog").showModal();
    await loadRegisteredVehicles();
  }

  // Draw buttons for alternative slots returned by the conflict endpoint.
  function showAlternatives(alternatives) {
    const container = getElement("booking-alternatives");
    container.replaceChildren();

    for (let index = 0; index < alternatives.length; index += 1) {
      const slot = alternatives[index];
      const button = document.createElement("button");
      button.type = "button";
      button.className = "alternative-slot";
      button.dataset.slotId = slot.id;
      button.dataset.slotCode = slot.code;
      button.dataset.floor = slot.floor;
      button.textContent = `${slot.code} · ${slot.area_name} · floor ${slot.floor}`;
      container.append(button);
    }
  }

  function findArea(areaId) {
    if (!state.snapshot) {
      return null;
    }

    for (let index = 0; index < state.snapshot.areas.length; index += 1) {
      if (state.snapshot.areas[index].id === areaId) {
        return state.snapshot.areas[index];
      }
    }
    return null;
  }

  // Submit a booking request for the selected slot and vehicle.
  async function submitBooking(event) {
    event.preventDefault();

    const form = event.currentTarget;
    const vehicleId = form.elements.namedItem("vehicle_id").value;
    const vehicle = findVehicle(vehicleId);
    if (!vehicle) {
      getElement("vehicle-message").textContent = "Choose a registered vehicle to continue.";
      return;
    }

    if (!state.bookingSlot) {
      return;
    }

    const plate = vehicle.plate;
    const startValue = form.elements.namedItem("start_at").value;
    const endValue = form.elements.namedItem("end_at").value;
    const startAt = new Date(startValue).toISOString();
    const endAt = new Date(endValue).toISOString();
    const submitButton = getElement("submit-booking");

    getElement("booking-message").textContent = "";
    getElement("booking-alternatives").replaceChildren();
    submitButton.disabled = true;

    try {
      const response = await api.request("/api/v1/bookings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          slot_id: state.bookingSlot.id,
          vehicle_plate: plate,
          start_at: startAt,
          end_at: endAt,
        }),
      });
      const result = await response.json();

      if (response.status === 409) {
        try {
          let conflictMessage = "That time conflicts with another booking.";
          let alternatives = [];
          let conflict = null;
          if (result.detail) {
            conflictMessage = result.detail.message || conflictMessage;
            alternatives = result.detail.alternatives || [];
            conflict = result.detail.conflict || null;
          }

          sessionStorage.setItem("parkinglagbe.bookingConflict", JSON.stringify({
            message: conflictMessage,
            alternatives: alternatives,
            conflict: conflict,
            slot: state.bookingSlot,
            vehiclePlate: plate,
            startAt: startAt,
            endAt: endAt,
            area: findArea(state.bookingSlot.area_id),
          }));
          window.location.href = "booking-conflict.html";
        } catch (storageError) {
          getElement("booking-message").textContent = "That time conflicts with another booking, but the conflict screen could not be opened. Please try again.";
        }
        return;
      }

      if (!response.ok) {
        const detail = result.detail;
        if (typeof detail === "string") {
          getElement("booking-message").textContent = detail;
        } else {
          getElement("booking-message").textContent = "Could not create the booking. Check the plate and requested times.";
        }
        return;
      }

      sessionStorage.setItem("parkinglagbe.bookingResolved", JSON.stringify({
        booking: result,
        slot: state.bookingSlot,
        area: findArea(state.bookingSlot.area_id),
        vehiclePlate: plate,
        startAt: startAt,
        endAt: endAt,
      }));
      window.location.href = "booking-resolved.html";
    } catch (error) {
      getElement("booking-message").textContent = "Could not reach the booking service. Try again.";
      console.error("Booking request failed:", error);
    } finally {
      submitButton.disabled = state.vehicles.length === 0;
    }
  }

  // Draw the five summary cards above the parking area list.
  function renderSummary(summary) {
    const cards = [
      { label: "BOOKABLE SLOTS", value: summary.bookable, caption: `across ${summary.area_count} parking areas`, tone: "" },
      { label: "VACANT", value: summary.vacant, caption: "free to book now", tone: "vacant" },
      { label: "OCCUPIED", value: summary.occupied, caption: "vehicles inside or booked now", tone: "" },
      { label: "RESERVED LATER", value: summary.reserved, caption: "upcoming app bookings", tone: "reserved" },
      { label: "MAINTENANCE", value: summary.maintenance, caption: "excluded from counts", tone: "maintenance" },
    ];

    let cardMarkup = "";
    for (let index = 0; index < cards.length; index += 1) {
      const card = cards[index];
      cardMarkup += `
        <article class="summary-card">
          <p class="label">${card.label}</p>
          <p class="value ${card.tone}">${card.value}</p>
          <p class="caption">${card.caption}</p>
        </article>`;
    }
    getElement("summary").innerHTML = cardMarkup;
  }

  function buildPillMarkup(items, group) {
    let markup = "";
    for (let index = 0; index < items.length; index += 1) {
      const item = items[index];
      markup += `
        <button type="button" class="pill" data-filter="${group}" data-value="${escapeHtml(item.value)}"
                aria-pressed="false">${escapeHtml(item.label)}</button>`;
    }
    return markup;
  }

  // Draw floor and vehicle-type filter buttons from the API options.
  function renderFilterPills(options) {
    const floors = [{ value: "", label: "All floors" }];
    for (let index = 0; index < options.floors.length; index += 1) {
      const floor = options.floors[index];
      let label = `Floor ${floor}`;
      if (floor.toUpperCase() === "G") {
        label = "Floor G";
      }
      floors.push({ value: floor, label: label });
    }

    const types = [{ value: "", label: "All types" }];
    for (let index = 0; index < options.types.length; index += 1) {
      const type = options.types[index];
      types.push({ value: type, label: type });
    }

    const signature = JSON.stringify([floors, types]);
    if (signature === state.pillSignature) {
      return;
    }
    state.pillSignature = signature;

    getElement("floor-filters").innerHTML = buildPillMarkup(floors, "floor");
    getElement("type-filters").innerHTML = buildPillMarkup(types, "type");
  }

  // Mark the buttons that match the current filters.
  function syncPills() {
    const pills = document.querySelectorAll(".pill");
    for (let index = 0; index < pills.length; index += 1) {
      const pill = pills[index];
      const currentFilter = state.filters[pill.dataset.filter];
      const selectedValue = currentFilter || "";
      const isActive = selectedValue === pill.dataset.value;

      pill.classList.toggle("is-active", isActive);
      pill.setAttribute("aria-pressed", String(isActive));
    }
  }

  // Draw the parking-area cards on the left side of the page.
  function renderAreas(areas) {
    let areaMarkup = "";

    for (let index = 0; index < areas.length; index += 1) {
      const area = areas[index];
      let occupancy = 0;
      if (area.bookable) {
        occupancy = Math.round((area.occupied / area.bookable) * 100);
      }

      let selectedClass = "";
      if (area.id === state.selectedAreaId) {
        selectedClass = "is-selected";
      }

      areaMarkup += `
        <button type="button" class="area-card ${selectedClass}"
                data-area-id="${area.id}" aria-pressed="${area.id === state.selectedAreaId}">
          <p class="area-name">${escapeHtml(area.name)}</p>
          <p class="area-address">${escapeHtml(area.address || "")}</p>
          <span class="area-vacant">${area.vacant}</span>
          <span class="area-vacant-label">vacant</span>
          <div class="bar"><div class="bar-fill" style="width:${occupancy}%"></div></div>
          <p class="area-caption">${area.occupied} occupied · ${area.reserved} reserved later · ${area.bookable} bookable slots</p>
        </button>`;
    }

    getElement("area-list").innerHTML = areaMarkup;
  }

  function getFloorSortNumber(floor) {
    if (floor.toUpperCase() === "G") {
      return -1;
    }

    const floorNumber = Number(floor);
    if (floorNumber) {
      return floorNumber;
    }
    return 99;
  }

  function getSlotsForArea(slots, areaId) {
    const areaSlots = [];
    for (let index = 0; index < slots.length; index += 1) {
      if (slots[index].area_id === areaId) {
        areaSlots.push(slots[index]);
      }
    }
    return areaSlots;
  }

  function getUniqueFloors(slots) {
    const floors = [];
    for (let index = 0; index < slots.length; index += 1) {
      const floor = slots[index].floor;
      if (floors.indexOf(floor) === -1) {
        floors.push(floor);
      }
    }

    floors.sort(function (firstFloor, secondFloor) {
      const firstSortNumber = getFloorSortNumber(firstFloor);
      const secondSortNumber = getFloorSortNumber(secondFloor);
      if (firstSortNumber !== secondSortNumber) {
        return firstSortNumber - secondSortNumber;
      }
      return firstFloor.localeCompare(secondFloor);
    });
    return floors;
  }

  function findSlotById(slots, slotId) {
    for (let index = 0; index < slots.length; index += 1) {
      if (slots[index].id === slotId) {
        return slots[index];
      }
    }
    return null;
  }

  // Draw the slot map for the selected area, grouped by floor.
  function renderSlotMap(data) {
    let selectedArea = null;
    for (let index = 0; index < data.areas.length; index += 1) {
      if (data.areas[index].id === state.selectedAreaId) {
        selectedArea = data.areas[index];
        break;
      }
    }

    if (selectedArea) {
      getElement("selected-area-name").textContent = selectedArea.name;
      getElement("selected-area-address").textContent = selectedArea.address || "";
      getElement("showing").textContent = `Showing ${selectedArea.vacant} vacant of ${selectedArea.bookable} slots`;
    } else {
      getElement("selected-area-name").textContent = "—";
      getElement("selected-area-address").textContent = "";
      getElement("showing").textContent = "No areas match these filters";
    }

    const areaSlots = getSlotsForArea(data.slots, state.selectedAreaId);
    const floors = getUniqueFloors(areaSlots);
    let floorMarkup = "";

    for (let floorIndex = 0; floorIndex < floors.length; floorIndex += 1) {
      const floor = floors[floorIndex];
      const slotsOnFloor = [];

      for (let slotIndex = 0; slotIndex < areaSlots.length; slotIndex += 1) {
        if (areaSlots[slotIndex].floor === floor) {
          slotsOnFloor.push(areaSlots[slotIndex]);
        }
      }

      let vacantCount = 0;
      let occupiedCount = 0;
      let reservedCount = 0;
      let slotMarkup = "";

      for (let slotIndex = 0; slotIndex < slotsOnFloor.length; slotIndex += 1) {
        const slot = slotsOnFloor[slotIndex];
        if (slot.state === "vacant" || slot.state === "reserved") {
          vacantCount += 1;
        }
        if (slot.state === "occupied") {
          occupiedCount += 1;
        }
        if (slot.state === "reserved") {
          reservedCount += 1;
        }

        let selectedClass = "";
        if (slot.id === state.selectedSlotId) {
          selectedClass = "is-selected";
        }

        const stateLabel = slot.state.charAt(0).toUpperCase() + slot.state.slice(1);
        slotMarkup += `
          <button type="button" class="slot slot--${slot.state} ${selectedClass}"
                  data-slot-id="${slot.id}" data-state="${slot.state}"
                  aria-pressed="${slot.id === state.selectedSlotId}">
            <span class="slot-code">${escapeHtml(slot.code)}</span>
            <span class="slot-type">${escapeHtml(slot.type_code)}</span>
            <span class="slot-state">${stateLabel}</span>
          </button>`;
      }

      let floorLabel = `Floor ${floor}`;
      if (floor.toUpperCase() === "G") {
        floorLabel = "Ground floor";
      }

      floorMarkup += `
        <div class="floor-group">
          <div class="floor-head">
            <h3 class="floor-name">${escapeHtml(floorLabel)}</h3>
            <p class="floor-count">${vacantCount} vacant · ${occupiedCount} occupied · ${reservedCount} reserved later</p>
          </div>
          <div class="slot-grid">${slotMarkup}</div>
        </div>`;
    }

    getElement("floor-groups").innerHTML = floorMarkup;

    const selectedSlot = findSlotById(areaSlots, state.selectedSlotId);
    const bookButton = getElement("book-selected");
    bookButton.disabled = !selectedSlot || selectedSlot.state === "maintenance";

    const hint = getElement("booking-hint");
    if (selectedSlot && selectedSlot.state === "occupied") {
      hint.textContent = "Occupied now. Select a future time and the system will check whether this slot is free then.";
    } else if (selectedSlot && selectedSlot.state === "reserved") {
      hint.textContent = "Reserved for a later booking. You can still choose it; availability will be checked for your requested time.";
    } else {
      hint.textContent = "Select any active slot. Availability is checked for your requested booking time.";
    }
  }

  // Put new API data into the page and keep the selected area/slot if possible.
  function renderDashboard(data) {
    state.snapshot = data;
    renderFilterPills(data.options);
    syncPills();

    let selectedAreaStillVisible = false;
    for (let index = 0; index < data.areas.length; index += 1) {
      if (data.areas[index].id === state.selectedAreaId) {
        selectedAreaStillVisible = true;
        break;
      }
    }

    if (!selectedAreaStillVisible) {
      if (data.areas.length > 0) {
        state.selectedAreaId = data.areas[0].id;
      } else {
        state.selectedAreaId = null;
      }
      state.selectedSlotId = null;
    }

    if (!findSlotById(data.slots, state.selectedSlotId)) {
      state.selectedSlotId = null;
    }

    renderSummary(data.summary);
    renderAreas(data.areas);
    renderSlotMap(data);
  }

  function startPolling() {
    if (state.pollTimer) {
      return;
    }
    state.pollTimer = setInterval(loadDashboard, REFRESH_MS);
  }

  // Handle clicks from the dashboard. The listener is on the document so it
  // also handles buttons that are drawn later by the render functions above.
  async function handlePageClick(event) {
    const alternative = event.target.closest(".alternative-slot");
    if (alternative) {
      state.bookingSlot = {
        id: Number(alternative.dataset.slotId),
        code: alternative.dataset.slotCode,
        floor: alternative.dataset.floor,
        type: state.bookingSlot.type,
      };
      getElement("booking-slot").textContent = `${state.bookingSlot.code} · ${state.bookingSlot.type} · floor ${state.bookingSlot.floor}`;
      getElement("booking-message").textContent = "Alternative selected. Submit again to check and book it.";
      getElement("booking-alternatives").replaceChildren();
      return;
    }

    if (event.target.closest("#cancel-booking")) {
      getElement("booking-dialog").close();
      return;
    }

    const pill = event.target.closest(".pill");
    if (pill) {
      const filterName = pill.dataset.filter;
      if (pill.dataset.value) {
        state.filters[filterName] = pill.dataset.value;
      } else {
        state.filters[filterName] = null;
      }
      state.selectedSlotId = null;
      await loadDashboard();
      return;
    }

    const areaButton = event.target.closest(".area-card");
    if (areaButton) {
      state.selectedAreaId = Number(areaButton.dataset.areaId);
      state.selectedSlotId = null;
      if (state.snapshot) {
        renderDashboard(state.snapshot);
      }
      return;
    }

    const slotButton = event.target.closest(".slot");
    if (slotButton) {
      if (slotButton.dataset.state === "maintenance") {
        showToast("This slot is in maintenance and cannot be booked.");
        return;
      }

      const clickedSlotId = Number(slotButton.dataset.slotId);
      if (state.selectedSlotId === clickedSlotId) {
        state.selectedSlotId = null;
      } else {
        state.selectedSlotId = clickedSlotId;
      }

      if (state.snapshot) {
        renderDashboard(state.snapshot);
      }
      return;
    }

    if (event.target.closest("#reset-filters")) {
      state.filters = { floor: null, type: null, areaId: null };
      state.selectedSlotId = null;
      await loadDashboard();
      return;
    }

    if (event.target.closest("#book-selected")) {
      if (state.snapshot) {
        const selectedSlot = findSlotById(state.snapshot.slots, state.selectedSlotId);
        if (selectedSlot) {
          await openBookingDialog(selectedSlot);
        }
      }
    }
  }

  async function logOut() {
    await api.request("/api/v1/auth/logout", { method: "POST" });
    window.location.assign("../../index.html");
  }

  async function initializePage() {
    try {
      const response = await api.request("/api/v1/auth/me", { cache: "no-store" });
      if (!response.ok) {
        window.location.assign("../../auth.html?mode=login&next=%2Fmembers%2Fmember_3%2Favailability.html");
        return;
      }

      const result = await response.json();
      const user = result.user;
      if (user.role !== "driver") {
        window.location.assign("../../index.html");
        return;
      }

      getElement("signed-in-user").textContent = `${user.full_name} · Driver`;
      // Load bookings and availability at the same time, then start live refresh.
      await Promise.all([loadDashboard(), loadMyBookings()]);
      startPolling();
    } catch (error) {
      setLiveStatus(false);
      console.error("Account lookup failed:", error);
    }
  }

  // Connect browser events to the functions that handle them.
  document.addEventListener("click", handlePageClick);
  getElement("booking-form").addEventListener("submit", submitBooking);
  getElement("booking-form").elements.namedItem("vehicle_id").addEventListener("change", updateVehicleTypeBadge);
  getElement("logout-button").addEventListener("click", logOut);

  initializePage();
}

startAvailabilityPage();
