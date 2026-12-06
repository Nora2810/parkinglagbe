/* Booking conflict screen for Module 2 F3. */
(() => {
  "use strict";

  const STORAGE_KEY = "parkinglagbe.bookingConflict";
  const data = (() => {
    try { return JSON.parse(sessionStorage.getItem(STORAGE_KEY) || "null"); }
    catch { return null; }
  })();
  const el = (id) => document.getElementById(id);
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
  const dateOf = (value) => {
    if (value instanceof Date) return value;
    const text = String(value ?? "");
    // Older API responses may contain MySQL DATETIME values without a zone;
    // those values are UTC, just like the booking request timestamps.
    return new Date(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(text) ? text : `${text}Z`);
  };
  const dateText = (value) => dateOf(value).toLocaleDateString(undefined, {
    weekday: "short", day: "numeric", month: "short", year: "numeric",
  });
  const timeText = (value) => dateOf(value).toLocaleTimeString(undefined, {
    hour: "numeric", minute: "2-digit",
  });
  const timeRange = (start, end) => `${timeText(start)} – ${timeText(end)}`;
  const shortTimeRange = (start, end) => `${dateOf(start).toLocaleTimeString(undefined, { hour: "numeric" })}–${dateOf(end).toLocaleTimeString(undefined, { hour: "numeric" })}`;
  const barLabel = (prefix, startAt, endAt, barWidth) => {
    const full = `${prefix} ${timeRange(startAt, endAt)}`;
    const compact = `${prefix} ${shortTimeRange(startAt, endAt)}`;
    const fits = (label) => barWidth >= label.length * 5.2 + 14;
    if (fits(full)) return full;
    if (fits(compact)) return compact;
    return fits(prefix) ? prefix : "";
  };

  if (!data) {
    document.querySelector(".conflict-layout").innerHTML = '<div class="conflict-empty">There is no active booking conflict. <a href="availability.html">Return to availability</a>.</div>';
    el("conflict-message").textContent = "Return to availability and submit a booking that overlaps an existing booking to see alternatives.";
    return;
  }

  const start = dateOf(data.startAt);
  const end = dateOf(data.endAt);
  const requestedDuration = end.getTime() - start.getTime();
  const conflict = data.conflict;
  const slot = data.slot || {};
  const area = data.area || {};

  el("conflict-message").textContent = conflict
    ? `${slot.code || "This slot"} is already booked from ${timeRange(conflict.start_at, conflict.end_at)}. Choose a free slot or move your time.`
    : (data.message || "Choose a free slot or move your time.");
  el("booking-vehicle").textContent = `${data.vehiclePlate || "Vehicle"} · ${slot.type || ""}`.trim();
  el("booking-area").textContent = area.name || "Selected parking area";
  el("booking-date").textContent = dateText(data.startAt);
  el("booking-slot").textContent = `${slot.code || "Selected slot"} · Floor ${slot.floor ?? "—"} · ${slot.type || ""}`;
  el("booking-start").textContent = timeText(data.startAt);
  el("booking-end").textContent = timeText(data.endAt);
  el("timeline-title").textContent = `Slot ${slot.code || "availability"} · ${dateOf(data.startAt).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })}`;

  const hourMs = 60 * 60 * 1000;
  const points = [start, end];
  if (conflict) points.push(dateOf(conflict.start_at), dateOf(conflict.end_at));
  const earliest = new Date(Math.min(...points.map((point) => point.getTime())));
  const latest = new Date(Math.max(...points.map((point) => point.getTime())));
  const axisStart = new Date(earliest);
  axisStart.setHours(0, 0, 0, 0);
  const axisEnd = new Date(latest);
  axisEnd.setHours(24, 0, 0, 0);
  axisStart.setDate(axisStart.getDate() - 1);
  axisEnd.setDate(axisEnd.getDate() + 1);
  const axisDuration = axisEnd.getTime() - axisStart.getTime();
  const pixelsPerHour = 100;
  const canvasWidth = Math.max(740, Math.ceil(axisDuration / hourMs) * pixelsPerHour);
  const position = (value) => {
    const timestamp = value instanceof Date ? value.getTime() : dateOf(value).getTime();
    return ((timestamp - axisStart.getTime()) / axisDuration) * canvasWidth;
  };
  const width = (from, to) => Math.max(2, position(to) - position(from));
  const canvas = el("timeline-canvas");
  canvas.style.width = `${canvasWidth}px`;

  const hasMultipleDays = axisDuration > 24 * hourMs;
  const labels = [];
  for (let tick = axisStart.getTime(); tick <= axisEnd.getTime(); tick += 2 * hourMs) {
    const date = new Date(tick);
    const time = date.toLocaleTimeString(undefined, { hour: "numeric" });
    const label = hasMultipleDays && date.getHours() === 0
      ? `${date.toLocaleDateString(undefined, { weekday: "short", day: "numeric" })} ${time}`
      : time;
    const alignment = tick === axisStart.getTime() ? "tick-start"
      : tick >= axisEnd.getTime() ? "tick-end" : "";
    labels.push(`<span class="${alignment}" style="left:${position(date)}px">${esc(label)}</span>`);
  }
  el("timeline-labels").innerHTML = labels.join("");

  const track = el("timeline-track");
  const overlapStart = conflict ? new Date(Math.max(start.getTime(), dateOf(conflict.start_at).getTime())) : null;
  const overlapEnd = conflict ? new Date(Math.min(end.getTime(), dateOf(conflict.end_at).getTime())) : null;
  const renderTimeline = (bookings) => {
    const bars = bookings.map((booking) => {
      const barWidth = width(booking.start_at, booking.end_at);
      const title = `Booked ${timeRange(booking.start_at, booking.end_at)}`;
      return `<div class="timeline-booking" title="${esc(title)}" aria-label="${esc(title)}" style="left:${position(booking.start_at)}px;width:${barWidth}px">${esc(barLabel("Booked", booking.start_at, booking.end_at, barWidth))}</div>`;
    });
    if (conflict && !bookings.some((booking) => dateOf(booking.start_at).getTime() === dateOf(conflict.start_at).getTime()
      && dateOf(booking.end_at).getTime() === dateOf(conflict.end_at).getTime())) {
      const barWidth = width(conflict.start_at, conflict.end_at);
      const title = `Booked ${timeRange(conflict.start_at, conflict.end_at)}`;
      bars.push(`<div class="timeline-booking" title="${esc(title)}" aria-label="${esc(title)}" style="left:${position(conflict.start_at)}px;width:${barWidth}px">${esc(barLabel("Booked", conflict.start_at, conflict.end_at, barWidth))}</div>`);
    }
    if (conflict && overlapEnd > overlapStart) {
      bars.push(`<div class="timeline-overlap" style="left:${position(overlapStart)}px;width:${width(overlapStart, overlapEnd)}px"></div>`);
    }
    const requestWidth = width(data.startAt, data.endAt);
    const requestTitle = `Your request ${timeRange(data.startAt, data.endAt)}`;
    bars.push(`<div class="timeline-request" title="${esc(requestTitle)}" aria-label="${esc(requestTitle)}" style="left:${position(data.startAt)}px;width:${requestWidth}px">${esc(barLabel("Your request", data.startAt, data.endAt, requestWidth))}</div>`);
    track.innerHTML = bars.join("");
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
  requestAnimationFrame(() => {
    const bookingCenter = (position(data.startAt) + position(data.endAt)) / 2;
    scroller.scrollLeft = Math.max(0, bookingCenter - scroller.clientWidth / 2);
    updatePanButtons();
    if (!slot.id) return;
    const params = new URLSearchParams({
      start_at: new Date(axisStart.getTime() - hourMs).toISOString(),
      end_at: new Date(axisEnd.getTime() + hourMs).toISOString(),
    });
    window.ParkingLagbeAPI.request(`/api/v1/slots/${encodeURIComponent(slot.id)}/timeline?${params}`)
      .then(async (response) => {
        if (!response.ok) return;
        const result = await response.json();
        renderTimeline(Array.isArray(result.bookings) ? result.bookings : []);
      })
      .catch((error) => console.error("Could not load nearby slot bookings:", error));
  });
  el("overlap-label").textContent = conflict
    ? `Overlap: ${timeRange(new Date(Math.max(start, dateOf(conflict.start_at))), new Date(Math.min(end, dateOf(conflict.end_at))))}`
    : "Time overlap";

  const altList = el("alternative-list");
  const alternatives = Array.isArray(data.alternatives) ? data.alternatives : [];
  if (!alternatives.length) {
    altList.innerHTML = '<div class="conflict-empty">No other matching slots are free for this time window. Try shifting your time.</div>';
  } else {
    altList.innerHTML = alternatives.map((alternative, index) => `
      <article class="alternative-card">
        <div class="alternative-top">
          <h3>${esc(alternative.code)}</h3>
          ${index === 0 ? '<span class="nearest-badge">NEAREST</span>' : ""}
        </div>
        <p>${esc(alternative.area_name)} · ${String(alternative.floor).toUpperCase() === "G" ? "Ground floor" : `Floor ${esc(alternative.floor)}`} · ${esc(slot.type)}</p>
        <div class="alternative-bottom">
          <span>Free ${esc(timeRange(data.startAt, data.endAt))}</span>
          <button type="button" data-book-slot="${Number(alternative.id)}">Book this slot</button>
        </div>
      </article>`).join("");
  }

  const shiftedStart = conflict ? dateOf(conflict.end_at) : null;
  const shiftedEnd = shiftedStart ? new Date(shiftedStart.getTime() + requestedDuration) : null;
  el("shifted-time").textContent = shiftedStart ? timeRange(shiftedStart, shiftedEnd) : "No suggested time";
  el("use-shifted-time").disabled = !shiftedStart || requestedDuration <= 0;
  if (shiftedStart && shiftedStart.toDateString() !== start.toDateString()) {
    el("keep-slot-card").querySelector("p:nth-child(2)").textContent = `The other booking ends on ${dateText(shiftedStart)}. Shift to the next available time; back-to-back is allowed.`;
  }

  async function tryBooking(slotId, startAt, endAt, button) {
    const message = el("action-message");
    message.textContent = "";
    if (button) { button.disabled = true; button.textContent = "Checking…"; }
    try {
      const response = await window.ParkingLagbeAPI.request("/api/v1/bookings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          slot_id: Number(slotId), vehicle_plate: data.vehiclePlate,
          start_at: dateOf(startAt).toISOString(), end_at: dateOf(endAt).toISOString(),
        }),
      });
      const result = await response.json();
      if (response.status === 409) {
        const currentSlot = slotId === slot.id ? slot : alternatives.find((item) => Number(item.id) === Number(slotId));
        const nextConflict = {
          ...data,
          message: result.detail?.message || "That time still overlaps another booking.",
          alternatives: result.detail?.alternatives || [],
          conflict: result.detail?.conflict || null,
          slot: currentSlot ? { ...slot, ...currentSlot } : slot,
          startAt: dateOf(startAt).toISOString(), endAt: dateOf(endAt).toISOString(),
        };
        sessionStorage.setItem(STORAGE_KEY, JSON.stringify(nextConflict));
        window.location.reload();
        return;
      }
      if (!response.ok) {
        const detail = result.detail;
        message.textContent = typeof detail === "string" ? detail : "The booking could not be saved. Check your times and try again.";
        return;
      }
      const successfulSlot = slotId === slot.id
        ? slot
        : alternatives.find((item) => Number(item.id) === Number(slotId));
      sessionStorage.removeItem(STORAGE_KEY);
      sessionStorage.setItem("parkinglagbe.bookingResolved", JSON.stringify({
        booking: result,
        slot: { ...slot, ...(successfulSlot || {}), code: result.slot_code },
        area: successfulSlot?.area_name ? { name: successfulSlot.area_name } : area,
        vehiclePlate: data.vehiclePlate,
        startAt: dateOf(startAt).toISOString(),
        endAt: dateOf(endAt).toISOString(),
      }));
      window.location.href = "booking-resolved.html";
    } catch (error) {
      console.error("Booking request failed:", error);
      message.textContent = "Could not reach the booking service. Check the backend and try again.";
    } finally {
      if (button?.isConnected) {
        button.disabled = false;
        button.textContent = "Book this slot";
      }
    }
  }

  altList.addEventListener("click", (event) => {
    const button = event.target.closest("[data-book-slot]");
    if (button) tryBooking(button.dataset.bookSlot, data.startAt, data.endAt, button);
  });
  el("use-shifted-time").addEventListener("click", (event) => {
    if (shiftedStart) tryBooking(slot.id, shiftedStart, shiftedEnd, event.currentTarget);
  });
})();
