(() => {
  "use strict";

  const api = window.ParkingLagbeAPI;
  const byId = (id) => document.getElementById(id);
  const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[char]);
  const state = { presets: [], vehicles: [], areas: [], editing: null };

  async function request(path, options = {}) {
    const response = await api.request(path, {
      ...options,
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    });
    if (response.status === 204) return null;
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.detail || "The request could not be completed.");
    return data;
  }

  function message(text = "") { byId("presets-message").textContent = text; }

  function render() {
    byId("preset-count").textContent = `${state.presets.length} saved`;
    const list = byId("preset-list");
    if (!state.presets.length) {
      list.innerHTML = '<p class="empty">No presets yet. Save your usual trip with the form.</p>';
      return;
    }
    list.innerHTML = state.presets.map((preset) => `
      <article class="preset-card" data-preset="${Number(preset.id)}">
        <div><h3>${escapeHtml(preset.name)}</h3>
          <div class="preset-meta"><span>${escapeHtml(preset.area_name)}</span>
            <span>${escapeHtml(preset.vehicle_plate || "Vehicle unavailable")}</span>
            <span>${escapeHtml(preset.start_time)}–${escapeHtml(preset.end_time)}</span></div>
          ${!preset.vehicle_plate ? '<p class="preset-unavailable">This vehicle is no longer registered. Edit or delete this preset.</p>' : ""}
        </div>
        <div class="preset-card-actions">
          ${preset.vehicle_plate ? `<a class="btn btn-primary btn-sm book-preset" href="${bookingUrl(preset)}">Book again</a>` : ""}
          <button class="btn btn-sm" type="button" data-action="edit">Edit</button>
          <button class="btn btn-sm" type="button" data-action="delete">Delete</button>
        </div>
      </article>`).join("");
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
    byId("preset-form").reset();
    byId("form-kicker").textContent = "NEW SHORTCUT";
    byId("form-title").textContent = "Create a preset";
    byId("save-preset").textContent = "Save preset";
    byId("cancel-edit").hidden = true;
  }

  function editPreset(preset) {
    state.editing = preset.id;
    byId("preset-name").value = preset.name;
    byId("preset-vehicle").value = String(preset.vehicle_id);
    byId("preset-area").value = String(preset.area_id);
    byId("preset-start").value = preset.start_time;
    byId("preset-end").value = preset.end_time;
    byId("form-kicker").textContent = `EDIT PRESET #${preset.id}`;
    byId("form-title").textContent = "Update your preset";
    byId("save-preset").textContent = "Save changes";
    byId("cancel-edit").hidden = false;
    byId("preset-form").scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function load() {
    const [presetData, vehicleData, dashboard] = await Promise.all([
      request("/api/v1/booking-presets"), request("/api/v1/vehicles"),
      request("/api/v1/availability/dashboard"),
    ]);
    state.presets = presetData.presets;
    state.vehicles = vehicleData.vehicles;
    state.areas = dashboard.areas;
    byId("preset-vehicle").innerHTML = state.vehicles.map((vehicle) =>
      `<option value="${vehicle.id}">${escapeHtml(vehicle.plate)} · ${escapeHtml(vehicle.vehicle_type)}</option>`).join("");
    byId("preset-area").innerHTML = state.areas.map((area) =>
      `<option value="${area.id}">${escapeHtml(area.name)}</option>`).join("");
    byId("save-preset").disabled = !state.vehicles.length || !state.areas.length;
    if (!state.vehicles.length) message("Register and get a vehicle approved before saving a booking preset.");
    else if (!state.areas.length) message("There are no active parking areas to save yet.");
    render();
  }

  byId("preset-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    message();
    const payload = {
      name: byId("preset-name").value.trim(), vehicle_id: Number(byId("preset-vehicle").value),
      area_id: Number(byId("preset-area").value), start_time: byId("preset-start").value,
      end_time: byId("preset-end").value,
    };
    const button = byId("save-preset");
    button.disabled = true;
    try {
      await request(state.editing ? `/api/v1/booking-presets/${state.editing}` : "/api/v1/booking-presets", {
        method: state.editing ? "PUT" : "POST", body: JSON.stringify(payload),
      });
      resetForm();
      await load();
      message("Preset saved.");
    } catch (error) { message(error.message); }
    finally { button.disabled = false; }
  });

  byId("cancel-edit").addEventListener("click", () => { resetForm(); message(); });

  byId("preset-list").addEventListener("click", async (event) => {
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const card = button.closest("[data-preset]");
    const preset = state.presets.find((item) => item.id === Number(card?.dataset.preset));
    if (!preset) return;
    if (button.dataset.action === "edit") { editPreset(preset); message(); return; }
    if (button.dataset.action === "delete") {
      if (!window.confirm(`Delete the “${preset.name}” preset?`)) return;
      button.disabled = true;
      try {
        await request(`/api/v1/booking-presets/${preset.id}`, { method: "DELETE" });
        if (state.editing === preset.id) resetForm();
        await load();
        message("Preset deleted.");
      } catch (error) { message(error.message); button.disabled = false; }
    }
  });

  async function start() {
    try {
      const response = await api.request("/api/v1/auth/me", { cache: "no-store" });
      if (!response.ok) { location.replace("../../auth.html?mode=login"); return; }
      const { user } = await response.json();
      if (user.role !== "driver") { location.replace("../../index.html"); return; }
      byId("signed-in-user").textContent = `${user.full_name} · Driver`;
      byId("logout-button").addEventListener("click", async () => {
        const result = await api.request("/api/v1/auth/logout", { method: "POST" });
        if (result.ok) location.replace("../../auth.html?mode=login");
      });
      await load();
    } catch (error) { message(error.message); }
  }
  start();
})();
