/* Saved booking presets: create, edit, delete, and reuse repeat-trip details. */
function startBookingPresetsPage() {
  "use strict";

  const api = window.ParkingLagbeAPI;
  function getElement(id) {
    return document.getElementById(id);
  }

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

  const state = { presets: [], vehicles: [], areas: [], editing: null };

  // Send a request and convert error responses into readable messages.
  async function request(path, options = {}) {
    const response = await api.request(path, {
      ...options,
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    });
    if (response.status === 204) {
      return null;
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.detail || "The request could not be completed.");
    }
    return data;
  }

  function showMessage(text = "") {
    getElement("presets-message").textContent = text;
  }

  // Draw the saved presets, including a message when a vehicle is no longer available.
  function render() {
    getElement("preset-count").textContent = `${state.presets.length} saved`;
    const list = getElement("preset-list");
    if (!state.presets.length) {
      list.innerHTML = '<p class="empty">No presets yet. Save your usual trip with the form.</p>';
      return;
    }
    let presetCards = "";
    for (let index = 0; index < state.presets.length; index += 1) {
      const preset = state.presets[index];
      let unavailableMessage = "";
      let bookAgainLink = "";

      if (!preset.vehicle_plate) {
        unavailableMessage = '<p class="preset-unavailable">This vehicle is no longer registered. Edit or delete this preset.</p>';
      } else {
        bookAgainLink = `<a class="btn btn-primary btn-sm book-preset" href="${bookingUrl(preset)}">Book again</a>`;
      }

      presetCards += `
        <article class="preset-card" data-preset="${Number(preset.id)}">
          <div>
            <h3>${escapeHtml(preset.name)}</h3>
            <div class="preset-meta">
              <span>${escapeHtml(preset.area_name)}</span>
              <span>${escapeHtml(preset.vehicle_plate || "Vehicle unavailable")}</span>
              <span>${escapeHtml(preset.start_time)}–${escapeHtml(preset.end_time)}</span>
            </div>
            ${unavailableMessage}
          </div>
          <div class="preset-card-actions">
            ${bookAgainLink}
            <button class="btn btn-sm" type="button" data-action="edit">Edit</button>
            <button class="btn btn-sm" type="button" data-action="delete">Delete</button>
          </div>
        </article>`;
    }
    list.innerHTML = presetCards;
  }

  function bookingUrl(preset) {
    const query = new URLSearchParams({
      vehicle_id: preset.vehicle_id, area_id: preset.area_id,
      start_time: preset.start_time, end_time: preset.end_time,
    });
    return `../member_1/prebook.html?${query}`;
  }

  function resetForm() {
    state.editing = null;
    getElement("preset-form").reset();
    getElement("form-kicker").textContent = "NEW SHORTCUT";
    getElement("form-title").textContent = "Create a preset";
    getElement("save-preset").textContent = "Save preset";
    getElement("cancel-edit").hidden = true;
  }

  function editPreset(preset) {
    state.editing = preset.id;
    getElement("preset-name").value = preset.name;
    getElement("preset-vehicle").value = String(preset.vehicle_id);
    getElement("preset-area").value = String(preset.area_id);
    getElement("preset-start").value = preset.start_time;
    getElement("preset-end").value = preset.end_time;
    getElement("form-kicker").textContent = `EDIT PRESET #${preset.id}`;
    getElement("form-title").textContent = "Update your preset";
    getElement("save-preset").textContent = "Save changes";
    getElement("cancel-edit").hidden = false;
    getElement("preset-form").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function load() {
    // Load preset details and the choices used by the form at the same time.
    const [presetData, vehicleData, dashboard] = await Promise.all([
      request("/api/v1/booking-presets"), request("/api/v1/vehicles"),
      request("/api/v1/availability/dashboard"),
    ]);
    state.presets = presetData.presets;
    state.vehicles = vehicleData.vehicles;
    state.areas = dashboard.areas;

    let vehicleOptions = "";
    for (let index = 0; index < state.vehicles.length; index += 1) {
      const vehicle = state.vehicles[index];
      vehicleOptions += `<option value="${vehicle.id}">${escapeHtml(vehicle.plate)} · ${escapeHtml(vehicle.vehicle_type)}</option>`;
    }
    getElement("preset-vehicle").innerHTML = vehicleOptions;

    let areaOptions = "";
    for (let index = 0; index < state.areas.length; index += 1) {
      const area = state.areas[index];
      areaOptions += `<option value="${area.id}">${escapeHtml(area.name)}</option>`;
    }
    getElement("preset-area").innerHTML = areaOptions;

    getElement("save-preset").disabled = !state.vehicles.length || !state.areas.length;
    if (!state.vehicles.length) {
      showMessage("Register and get a vehicle approved before saving a booking preset.");
    } else if (!state.areas.length) {
      showMessage("There are no active parking areas to save yet.");
    }
    render();
  }

  // Create a new preset or update the preset currently being edited.
  getElement("preset-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    showMessage();
    const payload = {
      name: getElement("preset-name").value.trim(),
      vehicle_id: Number(getElement("preset-vehicle").value),
      area_id: Number(getElement("preset-area").value),
      start_time: getElement("preset-start").value,
      end_time: getElement("preset-end").value,
    };
    const button = getElement("save-preset");
    button.disabled = true;
    try {
      let path = "/api/v1/booking-presets";
      let method = "POST";
      if (state.editing) {
        path += `/${state.editing}`;
        method = "PUT";
      }

      await request(path, {
        method: method,
        body: JSON.stringify(payload),
      });
      resetForm();
      await load();
      showMessage("Preset saved.");
    } catch (error) {
      showMessage(error.message);
    } finally {
      button.disabled = false;
    }
  });

  getElement("cancel-edit").addEventListener("click", () => {
    resetForm();
    showMessage();
  });

  // Use event delegation because preset cards are rebuilt after each request.
  getElement("preset-list").addEventListener("click", async (event) => {
    const button = event.target.closest("[data-action]");
    if (!button) {
      return;
    }
    const card = button.closest("[data-preset]");
    const presetId = Number(card?.dataset.preset);
    let preset = null;
    for (let index = 0; index < state.presets.length; index += 1) {
      if (state.presets[index].id === presetId) {
        preset = state.presets[index];
        break;
      }
    }
    if (!preset) {
      return;
    }

    if (button.dataset.action === "edit") {
      editPreset(preset);
      showMessage();
      return;
    }
    if (button.dataset.action === "delete") {
      if (!window.confirm(`Delete the “${preset.name}” preset?`)) {
        return;
      }
      button.disabled = true;
      try {
        await request(`/api/v1/booking-presets/${preset.id}`, { method: "DELETE" });
        if (state.editing === preset.id) resetForm();
        await load();
        showMessage("Preset deleted.");
      } catch (error) {
        showMessage(error.message);
        button.disabled = false;
      }
    }
  });

  async function start() {
    try {
      const response = await api.request("/api/v1/auth/me", { cache: "no-store" });
      if (!response.ok) {
        location.replace("../../auth.html?mode=login");
        return;
      }

      const { user } = await response.json();
      if (user.role !== "driver") {
        location.replace("../../index.html");
        return;
      }

      getElement("signed-in-user").textContent = `${user.full_name} · Driver`;
      getElement("logout-button").addEventListener("click", async () => {
        const result = await api.request("/api/v1/auth/logout", { method: "POST" });
        if (result.ok) {
          location.replace("../../auth.html?mode=login");
        }
      });
      await load();
    } catch (error) {
      showMessage(error.message);
    }
  }
  start();
}

startBookingPresetsPage();
