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
  const isUpcoming = (booking) => ["pending", "confirmed"].includes(booking.status)
    && utcDate(booking.start_at).getTime() > Date.now();

  let bookings = [];
  let editingBookingId = null;
  let activeFilter = "all";
  let alternativesRequest = 0;
  let refreshingExpiredBookings = false;

  function renderSummary() {
    const upcoming = bookings.filter(isUpcoming);
    const pending = upcoming.filter((booking) => booking.status === "pending").length;
    const confirmed = upcoming.filter((booking) => booking.status === "confirmed").length;
    el("booking-summary").innerHTML = `
      <button class="booking-stat ${activeFilter === "upcoming" ? "is-active" : ""}" type="button" data-summary-filter="upcoming" aria-pressed="${activeFilter === "upcoming"}">
        <span class="booking-stat-copy"><span class="booking-stat-label">UPCOMING</span><span class="booking-stat-caption">Reservations ahead</span></span><strong>${upcoming.length}</strong>
      </button>
      <button class="booking-stat ${activeFilter === "pending" ? "is-active" : ""}" type="button" data-summary-filter="pending" aria-pressed="${activeFilter === "pending"}">
        <span class="booking-stat-copy"><span class="booking-stat-label">PENDING</span><span class="booking-stat-caption">Can change time or slot</span></span><strong>${pending}</strong>
      </button>
      <button class="booking-stat ${activeFilter === "confirmed" ? "is-active" : ""}" type="button" data-summary-filter="confirmed" aria-pressed="${activeFilter === "confirmed"}">
        <span class="booking-stat-copy"><span class="booking-stat-label">CONFIRMED</span><span class="booking-stat-caption">Ready for your visit</span></span><strong>${confirmed}</strong>
      </button>`;
  }

  function renderBookings() {
    const list = el("booking-list");
    const visible = bookings.filter((booking) => activeFilter === "all"
      || (activeFilter === "upcoming" ? isUpcoming(booking)
        : activeFilter === "past" ? !isUpcoming(booking)
          : booking.status === activeFilter && isUpcoming(booking)));
    if (!bookings.length) {
      list.innerHTML = '<p class="booking-empty">You don’t have any bookings yet. Book a slot from live availability.</p>';
      return;
    }
    if (!visible.length) {
      list.innerHTML = `<p class="booking-empty">No ${activeFilter} bookings to show.</p>`;
      return;
    }
    list.innerHTML = visible.map((booking) => {
      const cancellable = canCancel(booking);
      const modifiable = canModify(booking);
      const displayStatus = booking.checked_in ? "Checked in" : booking.status;
      const statusClass = booking.checked_in ? "is-checked-in"
        : booking.status === "confirmed" ? "is-confirmed"
        : booking.status === "cancelled" ? "is-cancelled"
          : booking.status === "completed" ? "is-completed" : "";
      const payBy = booking.status === "pending" && booking.created_at
        ? Date.parse(utcDate(booking.created_at)) + 5 * 60 * 1000 : null;
      return `<article class="booking-card" data-booking-id="${Number(booking.id)}">
        <div class="booking-card-main">
          <div class="booking-card-heading"><div><p class="booking-overline">BOOKING #${Number(booking.id)}</p><h2>${escapeHtml(booking.slot_code)}</h2></div></div>
          <p class="booking-subtitle">${escapeHtml(booking.area_name)} · ${escapeHtml(booking.vehicle_plate)}</p>
          <div class="booking-time-grid">
            <div><span>STARTS</span><strong>${escapeHtml(formatDateTime(booking.start_at))}</strong></div>
            <div><span>ENDS</span><strong>${escapeHtml(formatDateTime(booking.end_at))}</strong></div>
          </div>
        </div>
        <aside class="booking-card-side">
          <span class="booking-state ${statusClass}">${escapeHtml(displayStatus)}</span>
          ${(modifiable || cancellable || booking.status === "pending") ? `<div class="booking-actions">
          ${booking.status === "pending" ? '<button class="book-button" type="button" data-action="pay">Pay now</button>' : ""}
          ${modifiable ? '<button class="secondary-button" type="button" data-action="edit">Change time</button>' : ""}
          ${cancellable ? '<button class="cancel-button" type="button" data-action="cancel">Cancel booking</button>' : ""}
          </div>` : '<span class="booking-readonly">No changes available</span>'}
          ${payBy != null ? `<p class="booking-note payment-countdown" data-payment-deadline="${payBy}">Pay within 5:00 or this booking will be cancelled.</p>` : ""}
          ${booking.status === "confirmed" && cancellable ? '<p class="booking-note">Confirmed bookings cannot be edited.</p>' : ""}
          ${modifiable ? '<p class="booking-note">You can change the time or parking slot.</p>' : ""}
        </aside>
      </article>`;
    }).join("");
    updatePendingTimers();
  }

  function updatePendingTimers() {
    let needsRefresh = false;
    document.querySelectorAll("[data-payment-deadline]").forEach((node) => {
      const seconds = Math.max(0, Math.ceil((Number(node.dataset.paymentDeadline) - Date.now()) / 1000));
      if (seconds === 0) {
        node.textContent = "Payment deadline passed. Updating booking status…";
        needsRefresh = true;
      } else {
        node.textContent = `Pay within ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")} or this booking will be cancelled.`;
      }
    });
    if (needsRefresh && !refreshingExpiredBookings) {
      refreshingExpiredBookings = true;
      loadBookings().finally(() => { refreshingExpiredBookings = false; });
    }
  }

  async function loadBookings(silent = false) {
    const refresh = el("refresh-bookings");
    if (!silent) {
      refresh.disabled = true;
      el("bookings-message").textContent = "";
      el("booking-list").innerHTML = '<p class="booking-empty">Loading your bookings…</p>';
    }
    try {
      const response = await api.request("/api/v1/bookings/mine", { cache: "no-store" });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || `Could not load bookings (${response.status}).`);
      bookings = Array.isArray(result.bookings) ? result.bookings : [];
      renderSummary();
      renderBookings();
    } catch (error) {
      if (!silent) {
        el("booking-list").innerHTML = '<p class="booking-empty">Could not load your bookings.</p>';
        el("bookings-message").textContent = typeof error.message === "string"
          ? error.message : "Refresh the page and try again.";
      }
    } finally {
      if (!silent) refresh.disabled = false;
    }
  }

  function openEditDialog(booking) {
    editingBookingId = booking.id;
    const form = el("edit-booking-form");
    form.elements.namedItem("start_at").value = localInputValue(booking.start_at);
    form.elements.namedItem("end_at").value = localInputValue(booking.end_at);
    form.elements.namedItem("slot_id").value = "";
    el("edit-message").textContent = "";
    el("edit-dialog").showModal();
    loadSlotOptions(booking.slot_id);
  }

  async function loadSlotOptions(preferredSlotId) {
    const form = el("edit-booking-form");
    const slotSelect = form.elements.namedItem("slot_id");
    const start = new Date(form.elements.namedItem("start_at").value);
    const end = new Date(form.elements.namedItem("end_at").value);
    const requestId = ++alternativesRequest;
    if (!Number.isFinite(start.getTime()) || !Number.isFinite(end.getTime()) || end <= start) {
      slotSelect.disabled = true;
      slotSelect.innerHTML = '<option value="">Choose a valid time window first</option>';
      return;
    }
    slotSelect.disabled = true;
    slotSelect.innerHTML = '<option value="">Checking available slots…</option>';
    el("edit-message").textContent = "";
    try {
      const params = new URLSearchParams({ start_at: start.toISOString(), end_at: end.toISOString() });
      const response = await api.request(`/api/v1/bookings/${editingBookingId}/alternatives?${params}`,
        { cache: "no-store" });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail = typeof result.detail === "string" ? result.detail : result.detail?.message;
        throw new Error(`Could not load available slots (${response.status})${detail ? `: ${detail}` : "."}`);
      }
      if (requestId !== alternativesRequest) return;
      const options = [result.current_slot, ...(result.alternatives || [])].filter(Boolean);
      slotSelect.innerHTML = options.map((slot) => `<option value="${Number(slot.id)}">${escapeHtml(slot.code)} · ${escapeHtml(slot.area_name)} · Floor ${escapeHtml(slot.floor)}${slot.is_current ? " (current)" : ""}</option>`).join("");
      if (!options.length) {
        slotSelect.innerHTML = '<option value="">No compatible slots available</option>';
        return;
      }
      slotSelect.value = String(preferredSlotId || options[0].id);
      slotSelect.disabled = false;
    } catch (error) {
      if (requestId !== alternativesRequest) return;
      slotSelect.innerHTML = '<option value="">Could not load available slots</option>';
      el("edit-message").textContent = error.message || "Could not load available slots.";
    }
  }

  async function saveBookingChanges(event) {
    event.preventDefault();
    if (!editingBookingId) return;
    const form = event.currentTarget;
    const start = new Date(form.elements.namedItem("start_at").value);
    const end = new Date(form.elements.namedItem("end_at").value);
    const slotId = Number(form.elements.namedItem("slot_id").value);
    if (!Number.isFinite(start.getTime()) || !Number.isFinite(end.getTime()) || end <= start) {
      el("edit-message").textContent = "Choose a valid start and end time.";
      return;
    }
    if (!Number.isInteger(slotId) || slotId < 1) {
      el("edit-message").textContent = "Choose an available parking slot.";
      return;
    }
    const saveButton = el("save-edit");
    saveButton.disabled = true;
    el("edit-message").textContent = "";
    try {
      const response = await api.request(`/api/v1/bookings/${editingBookingId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ slot_id: slotId, start_at: start.toISOString(), end_at: end.toISOString() }),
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

  function payBooking(booking) {
    window.location.assign(`../member_1/prebook.html?pay=${encodeURIComponent(booking.id)}`);
  }

  el("booking-list").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-action]");
    if (!button) return;
    const card = button.closest("[data-booking-id]");
    const booking = bookings.find((item) => String(item.id) === card?.dataset.bookingId);
    if (!booking) return;
    if (button.dataset.action === "pay") payBooking(booking);
    if (button.dataset.action === "edit") openEditDialog(booking);
    if (button.dataset.action === "cancel") cancelBooking(booking);
  });

  el("edit-booking-form").addEventListener("submit", saveBookingChanges);
  ["start_at", "end_at"].forEach((name) => {
    el("edit-booking-form").elements.namedItem(name).addEventListener("change", () => {
      const booking = bookings.find((item) => Number(item.id) === Number(editingBookingId));
      loadSlotOptions(booking?.slot_id);
    });
  });
  document.querySelectorAll(".booking-filter").forEach((button) => button.addEventListener("click", () => {
    activeFilter = button.dataset.filter;
    document.querySelectorAll(".booking-filter").forEach((item) => item.classList.toggle("is-active", item === button));
    renderSummary();
    renderBookings();
  }));
  el("booking-summary").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-summary-filter]");
    if (!button) return;
    activeFilter = button.dataset.summaryFilter;
    document.querySelectorAll(".booking-filter").forEach((item) => item.classList.remove("is-active"));
    renderSummary();
    renderBookings();
  });
  el("close-edit").addEventListener("click", () => el("edit-dialog").close());
  el("refresh-bookings").addEventListener("click", () => loadBookings());
  setInterval(updatePendingTimers, 1000);
  setInterval(() => {
    if (document.visibilityState === "visible" && !refreshingExpiredBookings) loadBookings(true);
  }, 15000);
  loadBookings();
})();
