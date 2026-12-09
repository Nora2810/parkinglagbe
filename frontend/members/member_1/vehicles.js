/* Nora (23201263) · Module 1 F1 – vehicle registration (driver). */

(() => {
  "use strict";

  const { $, esc, api, requireDriver } = Member1;
  const TYPES = ["Car", "Bike", "Electric", "Handicap"];

  const form = $("vehicle-form");
  const message = $("form-message");
  const state = { type: "Car", editingId: null, editingApproved: false, vehicles: [], requests: [] };
  const success = $("form-success");
  const when = (iso) => (iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "");

  /* Multipart upload: Member1.api() always sends JSON, so call the shared helper directly. */
  async function sendForm(path, formData, method = "POST") {
    let response;
    try {
      response = await ParkingLagbeAPI.request(path, { method, body: formData, cache: "no-store" });
    } catch {
      throw new Error("Cannot reach the server. Is the API running?");
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = data.detail;
      throw new Error(Array.isArray(detail)
        ? detail.map((d) => (d.msg || "Invalid value").replace(/^Value error, /, "")).join(" ")
        : (typeof detail === "string" ? detail : `Request failed (${response.status})`));
    }
    return data;
  }

  function renderRequests() {
    $("requests-panel").hidden = state.requests.length === 0;
    $("request-count").textContent = state.requests.length
      ? `${state.requests.length} request${state.requests.length === 1 ? "" : "s"}` : "";
    $("request-list").innerHTML = state.requests.map((r) => {
      const rejected = r.status === "rejected";
      return `
      <li class="vehicle ${r.id === state.editingId ? "is-editing" : ""}">
        <div class="vehicle-meta">
          <span class="plate">${esc(r.plate)}</span>
          <span><span class="pill">${esc(r.vehicle_type)}</span>
            <span class="pill ${rejected ? "is-rejected" : "is-pending"}">${rejected ? "Rejected" : "Waiting for approval"}</span></span>
          <span class="muted">Sent ${esc(when(r.submitted_at))}${r.license_no ? ` · Licence ${esc(r.license_no)}` : ""}</span>
          ${rejected ? `<p class="review-note">Reason: ${esc(r.review_note || "not given")}. Press Edit to fix it and send it again.</p>` : ""}
        </div>
        <div class="vehicle-actions">
          <button class="btn btn-sm" type="button" data-edit-request="${r.id}">Edit</button>
          <button class="btn btn-sm btn-danger" type="button" data-withdraw="${r.id}">${rejected ? "Remove" : "Withdraw"}</button>
        </div>
      </li>`;
    }).join("");
  }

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
    const [vehicles, requests] = await Promise.all([
      api("/api/v1/vehicles"), api("/api/v1/vehicle-requests/mine"),
    ]);
    state.vehicles = vehicles.vehicles;
    state.requests = requests.requests;
    renderList();
    renderRequests();
  }

  /* Edit works on a request that is still waiting (or was rejected) and on an
     approved vehicle. Either way the change goes to the admin: an approved
     vehicle cannot be booked again until the admin approves it. */
  function startEdit(vehicle, approved) {
    state.editingId = vehicle.id;
    state.editingApproved = approved;
    state.type = vehicle.vehicle_type;
    $("plate").value = vehicle.plate;
    $("license").value = vehicle.license_no || "";
    $("driver-photo").value = "";
    $("papers").value = "";
    $("form-title").textContent = approved ? "Edit vehicle" : "Edit request";
    $("save").textContent = "Send changes for approval";
    $("cancel-edit").hidden = false;
    $("files-hint").hidden = false;
    const note = $("edit-note");
    note.textContent = approved
      ? "Saving sends this vehicle to the admin again. You cannot book with it until the admin approves the change."
      : "Your changes are sent to the admin with this request.";
    note.hidden = false;
    message.textContent = "";
    success.hidden = true;
    renderTypes();
    renderList();
    renderRequests();
    $("plate").focus();
  }

  function resetForm() {
    state.editingId = null;
    state.editingApproved = false;
    $("plate").value = "";
    $("form-title").textContent = "Add a vehicle";
    $("save").textContent = "Send for approval";
    $("cancel-edit").hidden = true;
    $("files-hint").hidden = true;
    $("edit-note").hidden = true;
    $("license").value = "";
    $("driver-photo").value = "";
    $("papers").value = "";
    renderList();
    renderRequests();
  }
  $("cancel-edit").addEventListener("click", () => { message.textContent = ""; resetForm(); });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    message.textContent = "";
    success.hidden = true;
    const plate = $("plate").value.trim();
    if (plate.length < 2) { message.textContent = "Enter the vehicle's plate number."; $("plate").focus(); return; }
    const editing = state.editingId !== null;
    const photo = $("driver-photo").files[0];
    const papers = $("papers").files[0];
    // Registering needs every document; an edit may keep the files already sent
    // (the server says when new papers are needed, e.g. for a new plate).
    const missing = $("license").value.trim().length < 5 ? ["license", "Enter your driving licence number."]
      : !editing && !photo ? ["driver-photo", "Attach a photo of yourself."]
        : !editing && !papers ? ["papers", "Attach the vehicle's papers."] : null;
    if (missing) { message.textContent = missing[1]; $(missing[0]).focus(); return; }
    const tooBig = [photo, papers].find((file) => file && file.size > 5 * 1024 * 1024);
    if (tooBig) { message.textContent = `${tooBig.name} is larger than 5 MB.`; return; }
    const button = $("save");
    button.disabled = true;
    try {
      const form = new FormData();
      form.append("plate", plate);
      form.append("vehicle_type", state.type);
      form.append("license_no", $("license").value.trim());
      if (photo) form.append("driver_photo", photo);
      if (papers) form.append("papers", papers);
      if (editing) {
        await sendForm(`/api/v1/vehicle-requests/${state.editingId}`, form, "PUT");
        success.textContent = `Your changes to ${plate.toUpperCase()} were sent to the system admin. `
          + "You can book with it once they are approved.";
      } else {
        await sendForm("/api/v1/vehicle-requests", form);
        success.textContent = `${plate.toUpperCase()} was sent to the system admin. You can book with it once it is approved.`;
      }
      success.hidden = false;
      resetForm();
      await load();
    } catch (error) {
      message.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });

  $("request-list").addEventListener("click", async (e) => {
    const editId = e.target.closest("[data-edit-request]")?.dataset.editRequest;
    if (editId) {
      startEdit(state.requests.find((r) => r.id === Number(editId)), false);
      return;
    }
    const id = e.target.closest("[data-withdraw]")?.dataset.withdraw;
    if (!id) return;
    const request = state.requests.find((r) => r.id === Number(id));
    if (!window.confirm(`Withdraw the request for ${request.plate}? Its papers will be deleted.`)) return;
    message.textContent = "";
    try {
      await api(`/api/v1/vehicle-requests/${request.id}`, { method: "DELETE" });
      if (state.editingId === request.id) resetForm();
      await load();
    } catch (error) {
      message.textContent = error.message;
    }
  });

  $("vehicle-list").addEventListener("click", async (e) => {
    const editId = e.target.closest("[data-edit]")?.dataset.edit;
    const removeId = e.target.closest("[data-remove]")?.dataset.remove;
    if (editId) {
      startEdit(state.vehicles.find((v) => v.id === Number(editId)), true);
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
