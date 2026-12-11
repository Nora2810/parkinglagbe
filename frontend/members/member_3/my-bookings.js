/* Booking list, time changes, and cancellation for Member 3. */
(() => {
  "use strict";

  const api = window.ParkingLagbeAPI;
  const el = (id) => document.getElementById(id);
  const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[char]);
  const utcDate = (value) => {
    const text = String(value ?? "");
    return new Date(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(text) ? text : `${text}Z`);
  };
  const localInputValue = (value) => {
    const date = utcDate(value);
    return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  };
  const formatDateTime = (value) => utcDate(value).toLocaleString(undefined, {
    weekday: "short", month: "short", day: "numeric", year: "numeric",
    hour: "numeric", minute: "2-digit",
  });
  const canCancel = (booking) => ["pending", "confirmed"].includes(booking.status)
    && utcDate(booking.start_at).getTime() > Date.now();
  const canModify = (booking) => booking.status === "pending"
    && utcDate(booking.start_at).getTime() > Date.now();

  let bookings = [];
  let editingBookingId = null;

  function renderBookings() {
    const list = el("booking-list");
    if (!bookings.length) {
      list.innerHTML = '<p class="booking-empty">You don’t have any bookings yet. Book a slot from live availability.</p>';
      return;
    }
    list.innerHTML = bookings.map((booking) => {
      const cancellable = canCancel(booking);
      const modifiable = canModify(booking);
      const statusClass = booking.status === "confirmed" ? "is-confirmed"
        : booking.status === "cancelled" ? "is-cancelled" : "";
      return `<article class="booking-card" data-booking-id="${Number(booking.id)}">
        <div>
          <div class="booking-card-heading"><h2>${escapeHtml(booking.slot_code)}</h2>
            <span class="booking-state ${statusClass}">${escapeHtml(booking.status)}</span></div>
          <p class="booking-subtitle">${escapeHtml(booking.area_name)}</p>
          <dl class="booking-details">
            <div><dt>Vehicle</dt><dd>${escapeHtml(booking.vehicle_plate)}</dd></div>
            <div><dt>Start</dt><dd>${escapeHtml(formatDateTime(booking.start_at))}</dd></div>
            <div><dt>End</dt><dd>${escapeHtml(formatDateTime(booking.end_at))}</dd></div>
          </dl>
        </div>
        ${(modifiable || cancellable) ? `<div class="booking-actions">
          ${modifiable ? '<button class="secondary-button" type="button" data-action="edit">Change time</button>' : ""}
          ${cancellable ? '<button class="cancel-button" type="button" data-action="cancel">Cancel booking</button>' : ""}
        </div>` : ""}
        ${booking.status === "confirmed" && cancellable ? '<p class="booking-note">Confirmed bookings can be cancelled, but their times cannot be changed.</p>' : ""}
      </article>`;
    }).join("");
  }

  async function loadBookings() {
    const refresh = el("refresh-bookings");
    refresh.disabled = true;
    el("bookings-message").textContent = "";
    el("booking-list").innerHTML = '<p class="booking-empty">Loading your bookings…</p>';
    try {
      const response = await api.request("/api/v1/bookings/mine", { cache: "no-store" });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || `Could not load bookings (${response.status}).`);
      bookings = Array.isArray(result.bookings) ? result.bookings : [];
      renderBookings();
    } catch (error) {
      el("booking-list").innerHTML = '<p class="booking-empty">Could not load your bookings.</p>';
      el("bookings-message").textContent = typeof error.message === "string"
        ? error.message : "Refresh the page and try again.";
    } finally {
      refresh.disabled = false;
    }
  }

  function openEditDialog(booking) {
    editingBookingId = booking.id;
    const form = el("edit-booking-form");
    form.elements.namedItem("start_at").value = localInputValue(booking.start_at);
    form.elements.namedItem("end_at").value = localInputValue(booking.end_at);
    el("edit-message").textContent = "";
    el("edit-dialog").showModal();
  }

  async function saveBookingChanges(event) {
    event.preventDefault();
    if (!editingBookingId) return;
    const form = event.currentTarget;
    const start = new Date(form.elements.namedItem("start_at").value);
    const end = new Date(form.elements.namedItem("end_at").value);
    if (!Number.isFinite(start.getTime()) || !Number.isFinite(end.getTime()) || end <= start) {
      el("edit-message").textContent = "Choose a valid start and end time.";
      return;
    }
    const saveButton = el("save-edit");
    saveButton.disabled = true;
    el("edit-message").textContent = "";
    try {
      const response = await api.request(`/api/v1/bookings/${editingBookingId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ start_at: start.toISOString(), end_at: end.toISOString() }),
      });
      const result = await response.json();
      if (!response.ok) {
        const detail = result.detail;
        throw new Error(typeof detail === "string" ? detail : detail?.message || "Could not change this booking.");
      }
      el("edit-dialog").close();
      await loadBookings();
    } catch (error) {
      el("edit-message").textContent = error.message || "Could not change this booking.";
    } finally {
      saveButton.disabled = false;
    }
  }

  async function cancelBooking(booking) {
    if (!window.confirm(`Cancel your booking for ${booking.slot_code}?`)) return;
    const card = document.querySelector(`[data-booking-id="${Number(booking.id)}"]`);
    card?.querySelectorAll("button").forEach((button) => { button.disabled = true; });
    el("bookings-message").textContent = "";
    try {
      const response = await api.request(`/api/v1/bookings/${booking.id}`, { method: "DELETE" });
      const result = await response.json();
      if (!response.ok) {
        const detail = result.detail;
        throw new Error(typeof detail === "string" ? detail : "Could not cancel this booking.");
      }
      await loadBookings();
    } catch (error) {
      el("bookings-message").textContent = error.message || "Could not cancel this booking.";
      card?.querySelectorAll("button").forEach((button) => { button.disabled = false; });
    }
  }

  el("booking-list").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-action]");
    if (!button) return;
    const card = button.closest("[data-booking-id]");
    const booking = bookings.find((item) => String(item.id) === card?.dataset.bookingId);
    if (!booking) return;
    if (button.dataset.action === "edit") openEditDialog(booking);
    if (button.dataset.action === "cancel") cancelBooking(booking);
  });

  el("edit-booking-form").addEventListener("submit", saveBookingChanges);
  el("close-edit").addEventListener("click", () => el("edit-dialog").close());
  el("refresh-bookings").addEventListener("click", loadBookings);
  loadBookings();
})();
