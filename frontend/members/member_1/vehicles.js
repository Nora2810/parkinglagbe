/* Nora (23201263) · Module 1 F1 – vehicle registration (driver). */

(() => {
  "use strict";

  const { $, esc, api, requireDriver } = Member1;
  const TYPES = ["Car", "Bike", "Electric", "Handicap"];

  const form = $("vehicle-form");
  const message = $("form-message");
  const state = { type: "Car", editingId: null, vehicles: [] };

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

  function renderList() {
    $("count").textContent = state.vehicles.length
      ? `${state.vehicles.length} vehicle${state.vehicles.length === 1 ? "" : "s"}` : "";
    $("empty").hidden = state.vehicles.length > 0;
    $("vehicle-list").innerHTML = state.vehicles.map((v) => `
      <li class="vehicle ${v.id === state.editingId ? "is-editing" : ""}">
        <div class="vehicle-meta">
          <span class="plate">${esc(v.plate)}</span>
          <span><span class="pill">${esc(v.vehicle_type)}</span>
            ${v.upcoming_bookings ? `<span class="muted"> · ${v.upcoming_bookings} upcoming booking${v.upcoming_bookings === 1 ? "" : "s"}</span>` : ""}
          </span>
        </div>
        <div class="vehicle-actions">
          <button class="btn btn-sm" type="button" data-edit="${v.id}">Edit</button>
          <button class="btn btn-sm btn-danger" type="button" data-remove="${v.id}">Remove</button>
        </div>
      </li>`).join("");
  }

  async function load() {
    state.vehicles = (await api("/api/v1/vehicles")).vehicles;
    renderList();
  }

  function startEdit(vehicle) {
    state.editingId = vehicle.id;
    state.type = vehicle.vehicle_type;
    $("plate").value = vehicle.plate;
    $("form-title").textContent = "Edit vehicle";
    $("save").textContent = "Save changes";
    $("cancel-edit").hidden = false;
    message.textContent = "";
    renderTypes();
    renderList();
    $("plate").focus();
  }

  function resetForm() {
    state.editingId = null;
    $("plate").value = "";
    $("form-title").textContent = "Add a vehicle";
    $("save").textContent = "Register vehicle";
    $("cancel-edit").hidden = true;
    renderList();
  }
  $("cancel-edit").addEventListener("click", () => { message.textContent = ""; resetForm(); });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    message.textContent = "";
    const plate = $("plate").value.trim();
    if (plate.length < 2) { message.textContent = "Enter the vehicle's plate number."; $("plate").focus(); return; }
    const editing = state.editingId !== null;
    const button = $("save");
    button.disabled = true;
    try {
      await api(editing ? `/api/v1/vehicles/${state.editingId}` : "/api/v1/vehicles", {
        method: editing ? "PUT" : "POST",
        body: JSON.stringify({ plate, vehicle_type: state.type }),
      });
      resetForm();
      await load();
    } catch (error) {
      message.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });

  $("vehicle-list").addEventListener("click", async (e) => {
    const editId = e.target.closest("[data-edit]")?.dataset.edit;
    const removeId = e.target.closest("[data-remove]")?.dataset.remove;
    if (editId) {
      startEdit(state.vehicles.find((v) => v.id === Number(editId)));
    } else if (removeId) {
      const vehicle = state.vehicles.find((v) => v.id === Number(removeId));
      if (!window.confirm(`Remove ${vehicle.plate} from your account?`)) return;
      message.textContent = "";
      try {
        await api(`/api/v1/vehicles/${vehicle.id}`, { method: "DELETE" });
        if (state.editingId === vehicle.id) resetForm();
        await load();
      } catch (error) {
        message.textContent = error.message;
      }
    }
  });

  async function start() {
    if (!(await requireDriver(message))) return;
    renderTypes();
    try { await load(); } catch (error) { message.textContent = error.message; }
  }
  start();
})();
