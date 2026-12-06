/* Booking resolved screen for Module 2 F3. */
(() => {
  "use strict";

  const key = "parkinglagbe.bookingResolved";
  let data = null;
  try { data = JSON.parse(sessionStorage.getItem(key) || "null"); } catch { /* use the empty state */ }
  const el = (id) => document.getElementById(id);
  const dateOf = (value) => new Date(value);
  const dateText = (value) => dateOf(value).toLocaleDateString(undefined, {
    weekday: "short", day: "numeric", month: "short", year: "numeric",
  });
  const timeText = (value) => dateOf(value).toLocaleTimeString(undefined, {
    hour: "numeric", minute: "2-digit",
  });
  const range = (from, to) => `${timeText(from)} – ${timeText(to)}`;

  if (!data) {
    el("resolved-layout").innerHTML = '<div class="resolved-empty">No recent booking details were found. <a href="availability.html">Return to live availability</a> and book a slot to see its details.</div>';
    el("success-title").textContent = "No booking to show";
    el("success-description").textContent = "Your booking details are not available in this browser session.";
    return;
  }

  const slot = data.slot || {};
  const start = dateOf(data.startAt);
  const end = dateOf(data.endAt);
  const durationMs = end.getTime() - start.getTime();
  const durationHours = durationMs / (60 * 60 * 1000);
  const duration = durationHours % 1 === 0 ? `${durationHours} ${durationHours === 1 ? "hour" : "hours"}` : `${durationHours.toFixed(1)} hours`;
  el("success-title").textContent = `No conflict on slot ${slot.code || data.booking?.slot_code || "confirmed"}`;
  el("success-description").textContent = `${range(data.startAt, data.endAt)} is free. Adjacent bookings are allowed when the times only touch.`;
  el("booking-vehicle").textContent = `${data.vehiclePlate || data.booking?.vehicle_plate || "Vehicle"} · ${slot.type || ""}`.trim();
  el("booking-area").textContent = data.area?.name || "Parking area";
  el("booking-date").textContent = dateText(data.startAt);
  el("booking-slot").textContent = `${slot.code || data.booking?.slot_code || "Slot"} · Floor ${slot.floor ?? "—"} · ${slot.type || ""}`;
  el("booking-start").textContent = timeText(data.startAt);
  el("booking-end").textContent = timeText(data.endAt);
  el("fee-duration").textContent = duration;

  const minsAfterNoon = (value) => {
    const d = dateOf(value);
    return d.getHours() * 60 + d.getMinutes() - 12 * 60;
  };
  const left = Math.max(0, Math.min(100, minsAfterNoon(data.startAt) / 480 * 100));
  const right = Math.max(0, Math.min(100, minsAfterNoon(data.endAt) / 480 * 100));
  const width = Math.max(3, right - left);
  el("timeline-track").innerHTML = `<div class="timeline-request" style="left:${left}%;width:${width}%">Your booking ${range(data.startAt, data.endAt)}</div>`;
})();
