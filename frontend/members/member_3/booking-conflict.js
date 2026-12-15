/* Module 2 F3: show why a booking conflicts and offer other times or slots.
   This script reads the booking details saved by the availability page,
   builds the timeline, and sends a new booking request when the driver acts. */
function startBookingConflictPage() {
  "use strict";

  const STORAGE_KEY = "parkinglagbe.bookingConflict";
  let data = null;
  try {
    const savedData = sessionStorage.getItem(STORAGE_KEY);
    if (savedData) {
      data = JSON.parse(savedData);
    }
  } catch {
    // Keep the existing empty-state behavior when saved data is invalid.
  }

  // Look up the page element that has this id.
  function getElement(id) {
    return document.getElementById(id);
  }

  // Escape user or database text before placing it inside generated HTML.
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

  // Booking timestamps without a timezone come from MySQL and represent UTC.
  function toDate(value) {
    if (value instanceof Date) {
      return value;
    }

    let text = "";
    if (value !== null && value !== undefined) {
      text = String(value);
    }
    const hasTimezone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(text);
    if (!hasTimezone) {
      text += "Z";
    }
    return new Date(text);
  }

  function formatDate(value) {
    return toDate(value).toLocaleDateString(undefined, {
      weekday: "short",
      day: "numeric",
      month: "short",
      year: "numeric",
    });
  }

  function formatTime(value) {
    return toDate(value).toLocaleTimeString(undefined, {
      hour: "numeric",
      minute: "2-digit",
    });
  }

  function formatTimeRange(start, end) {
    return `${formatTime(start)} – ${formatTime(end)}`;
  }

  function formatShortTimeRange(start, end) {
    const startTime = toDate(start).toLocaleTimeString(undefined, { hour: "numeric" });
    const endTime = toDate(end).toLocaleTimeString(undefined, { hour: "numeric" });
    return `${startTime}–${endTime}`;
  }

  // Use the longest time label that fits inside a timeline bar.
  function makeBarLabel(prefix, startAt, endAt, barWidth) {
    const full = `${prefix} ${formatTimeRange(startAt, endAt)}`;
    const compact = `${prefix} ${formatShortTimeRange(startAt, endAt)}`;
    const fullLabelFits = barWidth >= full.length * 5.2 + 14;
    const compactLabelFits = barWidth >= compact.length * 5.2 + 14;
    const prefixFits = barWidth >= prefix.length * 5.2 + 14;

    if (fullLabelFits) return full;
    if (compactLabelFits) return compact;
    if (prefixFits) return prefix;
    return "";
  }

  if (!data) {
    document.querySelector(".conflict-layout").innerHTML = '<div class="conflict-empty">There is no active booking conflict. <a href="availability.html">Return to availability</a>.</div>';
    getElement("conflict-message").textContent = "Return to availability and submit a booking that overlaps an existing booking to see alternatives.";
    return;
  }

  const start = toDate(data.startAt);
  const end = toDate(data.endAt);
  const requestedDuration = end.getTime() - start.getTime();
  const conflict = data.conflict;
  const slot = data.slot || {};
  const area = data.area || {};

  getElement("conflict-message").textContent = conflict
    ? `${slot.code || "This slot"} is already booked from ${formatTimeRange(conflict.start_at, conflict.end_at)}. Choose a free slot or move your time.`
    : (data.message || "Choose a free slot or move your time.");
  getElement("booking-vehicle").textContent = `${data.vehiclePlate || "Vehicle"} · ${slot.type || ""}`.trim();
  getElement("booking-area").textContent = area.name || "Selected parking area";
  getElement("booking-date").textContent = formatDate(data.startAt);
  getElement("booking-slot").textContent = `${slot.code || "Selected slot"} · Floor ${slot.floor ?? "—"} · ${slot.type || ""}`;
  getElement("booking-start").textContent = formatTime(data.startAt);
  getElement("booking-end").textContent = formatTime(data.endAt);
  getElement("timeline-title").textContent = `Slot ${slot.code || "availability"} · ${toDate(data.startAt).toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" })}`;

  const hourMs = 60 * 60 * 1000;
  const timelinePoints = [start, end];
  if (conflict) {
    timelinePoints.push(toDate(conflict.start_at));
    timelinePoints.push(toDate(conflict.end_at));
  }

  let earliestTime = timelinePoints[0].getTime();
  let latestTime = timelinePoints[0].getTime();
  for (let index = 1; index < timelinePoints.length; index += 1) {
    const pointTime = timelinePoints[index].getTime();
    if (pointTime < earliestTime) earliestTime = pointTime;
    if (pointTime > latestTime) latestTime = pointTime;
  }

  const earliest = new Date(earliestTime);
  const latest = new Date(latestTime);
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
    const timestamp = value instanceof Date ? value.getTime() : toDate(value).getTime();
    return ((timestamp - axisStart.getTime()) / axisDuration) * canvasWidth;
  };
  const width = (from, to) => Math.max(2, position(to) - position(from));
  const canvas = getElement("timeline-canvas");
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
    labels.push(`<span class="${alignment}" style="left:${position(date)}px">${escapeHtml(label)}</span>`);
  }
  getElement("timeline-labels").innerHTML = labels.join("");

  const track = getElement("timeline-track");
  const overlapStart = conflict ? new Date(Math.max(start.getTime(), toDate(conflict.start_at).getTime())) : null;
  const overlapEnd = conflict ? new Date(Math.min(end.getTime(), toDate(conflict.end_at).getTime())) : null;
  // Build one timeline bar for each existing booking.
  function makeBookingBar(booking) {
    const barWidth = width(booking.start_at, booking.end_at);
    const title = `Booked ${formatTimeRange(booking.start_at, booking.end_at)}`;
    const label = escapeHtml(makeBarLabel("Booked", booking.start_at, booking.end_at, barWidth));

    return `<div class="timeline-booking" title="${escapeHtml(title)}" aria-label="${escapeHtml(title)}" style="left:${position(booking.start_at)}px;width:${barWidth}px">${label}</div>`;
  }

  function renderTimeline(bookings) {
    const bars = [];
    let conflictIsInResults = false;

    for (let index = 0; index < bookings.length; index += 1) {
      const booking = bookings[index];
      bars.push(makeBookingBar(booking));

      if (conflict
        && toDate(booking.start_at).getTime() === toDate(conflict.start_at).getTime()
        && toDate(booking.end_at).getTime() === toDate(conflict.end_at).getTime()) {
        conflictIsInResults = true;
      }
    }

    // The timeline request may not include the booking returned by the 409
    // response, so add that booking when it was not in the timeline results.
    if (conflict && !conflictIsInResults) {
      const barWidth = width(conflict.start_at, conflict.end_at);
      const title = `Booked ${formatTimeRange(conflict.start_at, conflict.end_at)}`;
      bars.push(`<div class="timeline-booking" title="${escapeHtml(title)}" aria-label="${escapeHtml(title)}" style="left:${position(conflict.start_at)}px;width:${barWidth}px">${escapeHtml(makeBarLabel("Booked", conflict.start_at, conflict.end_at, barWidth))}</div>`);
    }
    if (conflict && overlapEnd > overlapStart) {
      bars.push(`<div class="timeline-overlap" style="left:${position(overlapStart)}px;width:${width(overlapStart, overlapEnd)}px"></div>`);
    }
    const requestWidth = width(data.startAt, data.endAt);
    const requestTitle = `Your request ${formatTimeRange(data.startAt, data.endAt)}`;
    bars.push(`<div class="timeline-request" title="${escapeHtml(requestTitle)}" aria-label="${escapeHtml(requestTitle)}" style="left:${position(data.startAt)}px;width:${requestWidth}px">${escapeHtml(makeBarLabel("Your request", data.startAt, data.endAt, requestWidth))}</div>`);
    track.innerHTML = bars.join("");
  }
  renderTimeline([]);

  const scroller = getElement("timeline-scroll");
  const panLeft = getElement("timeline-pan-left");
  const panRight = getElement("timeline-pan-right");
  const updatePanButtons = () => {
    panLeft.disabled = scroller.scrollLeft <= 1;
    panRight.disabled = scroller.scrollLeft + scroller.clientWidth >= scroller.scrollWidth - 1;
  };
  scroller.addEventListener("scroll", updatePanButtons, { passive: true });
  panLeft.addEventListener("click", function () {
    scroller.scrollBy({ left: -scroller.clientWidth * 0.7, behavior: "smooth" });
  });
  panRight.addEventListener("click", function () {
    scroller.scrollBy({ left: scroller.clientWidth * 0.7, behavior: "smooth" });
  });

  // Center the requested booking in the timeline, then load nearby bookings.
  requestAnimationFrame(async function () {
    const bookingCenter = (position(data.startAt) + position(data.endAt)) / 2;
    scroller.scrollLeft = Math.max(0, bookingCenter - scroller.clientWidth / 2);
    updatePanButtons();
    if (!slot.id) {
      return;
    }

    const params = new URLSearchParams({
      start_at: new Date(axisStart.getTime() - hourMs).toISOString(),
      end_at: new Date(axisEnd.getTime() + hourMs).toISOString(),
    });
    try {
      const response = await window.ParkingLagbeAPI.request(
        `/api/v1/slots/${encodeURIComponent(slot.id)}/timeline?${params}`
      );
      if (!response.ok) {
        return;
      }

      const result = await response.json();
      let bookings = [];
      if (Array.isArray(result.bookings)) {
        bookings = result.bookings;
      }
      renderTimeline(bookings);
    } catch (error) {
      console.error("Could not load nearby slot bookings:", error);
    }
  });
  getElement("overlap-label").textContent = conflict
    ? `Overlap: ${formatTimeRange(new Date(Math.max(start, toDate(conflict.start_at))), new Date(Math.min(end, toDate(conflict.end_at))))}`
    : "Time overlap";

  // Create each alternative card. The first item is nearest to the original area.
  function makeAlternativeCard(alternative, index) {
    const code = escapeHtml(alternative.code);
    const areaName = escapeHtml(alternative.area_name);
    const floor = String(alternative.floor).toUpperCase() === "G"
      ? "Ground floor"
      : `Floor ${escapeHtml(alternative.floor)}`;
    let nearestBadge = "";
    if (index === 0) {
      nearestBadge = '<span class="nearest-badge">NEAREST</span>';
    }

    return `
      <article class="alternative-card">
        <div class="alternative-top">
          <h3>${code}</h3>
          ${nearestBadge}
        </div>
        <p>${areaName} · ${floor} · ${escapeHtml(slot.type)}</p>
        <div class="alternative-bottom">
          <span>Free ${escapeHtml(formatTimeRange(data.startAt, data.endAt))}</span>
          <button type="button" data-book-slot="${Number(alternative.id)}">Book this slot</button>
        </div>
      </article>`;
  }

  const altList = getElement("alternative-list");
  const alternatives = Array.isArray(data.alternatives) ? data.alternatives : [];
  if (!alternatives.length) {
    altList.innerHTML = '<div class="conflict-empty">No other matching slots are free for this time window. Try shifting your time.</div>';
  } else {
    let alternativeMarkup = "";
    for (let index = 0; index < alternatives.length; index += 1) {
      alternativeMarkup += makeAlternativeCard(alternatives[index], index);
    }
    altList.innerHTML = alternativeMarkup;
  }

  const shiftedStart = conflict ? toDate(conflict.end_at) : null;
  const shiftedEnd = shiftedStart ? new Date(shiftedStart.getTime() + requestedDuration) : null;
  getElement("shifted-time").textContent = shiftedStart ? formatTimeRange(shiftedStart, shiftedEnd) : "No suggested time";
  getElement("use-shifted-time").disabled = !shiftedStart || requestedDuration <= 0;
  if (shiftedStart && shiftedStart.toDateString() !== start.toDateString()) {
    getElement("keep-slot-card").querySelector("p:nth-child(2)").textContent = `The other booking ends on ${formatDate(shiftedStart)}. Shift to the next available time; back-to-back is allowed.`;
  }

  async function tryBooking(slotId, startAt, endAt, button) {
    const message = getElement("action-message");
    message.textContent = "";
    if (button) { button.disabled = true; button.textContent = "Checking…"; }
    try {
      const response = await window.ParkingLagbeAPI.request("/api/v1/bookings", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          slot_id: Number(slotId), vehicle_plate: data.vehiclePlate,
          start_at: toDate(startAt).toISOString(), end_at: toDate(endAt).toISOString(),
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
          startAt: toDate(startAt).toISOString(), endAt: toDate(endAt).toISOString(),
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
        startAt: toDate(startAt).toISOString(),
        endAt: toDate(endAt).toISOString(),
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
  getElement("use-shifted-time").addEventListener("click", (event) => {
    if (shiftedStart) tryBooking(slot.id, shiftedStart, shiftedEnd, event.currentTarget);
  });
}

startBookingConflictPage();
