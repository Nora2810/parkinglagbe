/* Booking resolved screen for Module 2 F3. */
(() => {
  "use strict";

  const key = "parkinglagbe.bookingResolved";
  let data = null;
  try { data = JSON.parse(sessionStorage.getItem(key) || "null"); } catch { /* use the empty state */ }
  const el = (id) => document.getElementById(id);
  const dateOf = (value) => {
    if (value instanceof Date) return value;
    const text = String(value ?? "");
    return new Date(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(text) ? text : `${text}Z`);
  };
  const dateText = (value) => dateOf(value).toLocaleDateString(undefined, {
    weekday: "short", day: "numeric", month: "short", year: "numeric",
  });
  const timeText = (value) => dateOf(value).toLocaleTimeString(undefined, {
    hour: "numeric", minute: "2-digit",
  });
  const range = (from, to) => `${timeText(from)} – ${timeText(to)}`;
  const shortRange = (from, to) => `${dateOf(from).toLocaleTimeString(undefined, { hour: "numeric" })}–${dateOf(to).toLocaleTimeString(undefined, { hour: "numeric" })}`;
  const barLabel = (prefix, from, to, barWidth) => {
    const full = `${prefix} ${range(from, to)}`;
    const compact = `${prefix} ${shortRange(from, to)}`;
    const fits = (label) => barWidth >= label.length * 5.2 + 14;
    if (fits(full)) return full;
    if (fits(compact)) return compact;
    return fits(prefix) ? prefix : "";
  };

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

  const hourMs = 60 * 60 * 1000;
  const axisStart = new Date(start);
  axisStart.setHours(0, 0, 0, 0);
  axisStart.setDate(axisStart.getDate() - 1);
  const axisEnd = new Date(axisStart);
  axisEnd.setDate(axisEnd.getDate() + 3);
  const axisDuration = axisEnd.getTime() - axisStart.getTime();
  const canvasWidth = Math.max(2400, Math.ceil(axisDuration / hourMs) * 100);
  const position = (value) => ((dateOf(value).getTime() - axisStart.getTime()) / axisDuration) * canvasWidth;
  const width = (from, to) => Math.max(2, position(to) - position(from));
  const canvas = el("timeline-canvas");
  canvas.style.width = `${canvasWidth}px`;
  const labels = [];
  for (let tick = axisStart.getTime(); tick <= axisEnd.getTime(); tick += 2 * hourMs) {
    const date = new Date(tick);
    const time = date.toLocaleTimeString(undefined, { hour: "numeric" });
    const label = date.getHours() === 0
      ? `${date.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })} ${time}`
      : time;
    const align = tick === axisStart.getTime() ? "tick-start" : tick >= axisEnd.getTime() ? "tick-end" : "";
    labels.push(`<span class="${align}" style="left:${position(date)}px">${label}</span>`);
  }
  el("timeline-labels").innerHTML = labels.join("");

  const renderTimeline = (bookings) => {
    const bars = bookings.map((booking) => {
      const barWidth = width(booking.start_at, booking.end_at);
      const title = `Booked ${range(booking.start_at, booking.end_at)}`;
      return `<div class="timeline-booking" title="${title}" aria-label="${title}" style="left:${position(booking.start_at)}px;width:${barWidth}px">${barLabel("Booked", booking.start_at, booking.end_at, barWidth)}</div>`;
    });
    const requestWidth = width(data.startAt, data.endAt);
    const requestTitle = `Your booking ${range(data.startAt, data.endAt)}`;
    bars.push(`<div class="timeline-request" title="${requestTitle}" aria-label="${requestTitle}" style="left:${position(data.startAt)}px;width:${requestWidth}px">${barLabel("Your booking", data.startAt, data.endAt, requestWidth)}</div>`);
    el("timeline-track").innerHTML = bars.join("");
  };
  renderTimeline([]);

  const scroller = el("timeline-scroll");
  const panLeft = el("timeline-pan-left");
  const panRight = el("timeline-pan-right");
  const updatePanButtons = () => {
    panLeft.disabled = scroller.scrollLeft <= 1;
    panRight.disabled = scroller.scrollLeft + scroller.clientWidth >= scroller.scrollWidth - 1;
  };
  scroller.addEventListener("scroll", updatePanButtons, { passive: true });
  panLeft.addEventListener("click", () => scroller.scrollBy({ left: -scroller.clientWidth * 0.7, behavior: "smooth" }));
  panRight.addEventListener("click", () => scroller.scrollBy({ left: scroller.clientWidth * 0.7, behavior: "smooth" }));

  requestAnimationFrame(async () => {
    const bookingCenter = (position(data.startAt) + position(data.endAt)) / 2;
    scroller.scrollLeft = Math.max(0, bookingCenter - scroller.clientWidth / 2);
    updatePanButtons();
    if (!slot.id) return;
    const from = new Date(axisStart.getTime() - hourMs).toISOString();
    const to = new Date(axisEnd.getTime() + hourMs).toISOString();
    try {
      const params = new URLSearchParams({ start_at: from, end_at: to });
      if (data.booking?.id) params.set("exclude_booking_id", data.booking.id);
      const response = await window.ParkingLagbeAPI.request(`/api/v1/slots/${encodeURIComponent(slot.id)}/timeline?${params}`);
      if (!response.ok) return;
      const result = await response.json();
      renderTimeline(Array.isArray(result.bookings) ? result.bookings : []);
    } catch (error) {
      console.error("Could not load nearby slot bookings:", error);
    }
  });
})();
