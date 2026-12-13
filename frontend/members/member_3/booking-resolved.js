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

  /* ------------------------------------------------------------------------
     Member 2 (Humaira)'s part: the real fee of this booking and a working discount
     voucher box. The server checks the code (active, not expired, right
     vehicle type, this host's slot) and the discounted fee is what is charged.
     ------------------------------------------------------------------------ */
  const bookingId = data.booking?.id;
  const voucherInput = el("voucher-code");
  const voucherButton = el("voucher-apply");
  const voucherMessage = el("voucher-message");
  const payButton = el("pay-button");
  const money = (amount, currency = "BDT") => `${currency} ${Number(amount).toFixed(2)}`;
  const say = (text, ok = false) => {
    voucherMessage.textContent = text;
    voucherMessage.classList.toggle("is-ok", ok);
  };
  const paymentMessage = el("payment-message");
  const deadlineMessage = el("payment-deadline");
  let deadlineAt = null;
  let deadlineTimer = null;
  let deadlineRefresh = false;
  const formatCountdown = (seconds) => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;

  const updateDeadline = () => {
    if (deadlineAt == null) return;
    const seconds = Math.max(0, Math.ceil((deadlineAt - Date.now()) / 1000));
    deadlineMessage.hidden = false;
    deadlineMessage.textContent = seconds > 0
      ? `Pay within ${formatCountdown(seconds)} or this booking will be cancelled.`
      : "Payment time expired. Updating booking status…";
    if (seconds === 0 && !deadlineRefresh) {
      deadlineRefresh = true;
      voucherCall("GET").then(renderFee).then((booking) => {
        if (booking.status === "cancelled") {
          paymentMessage.textContent = "Payment time expired. This booking was cancelled.";
          paymentMessage.classList.remove("is-ok");
        }
      }).catch((error) => { paymentMessage.textContent = error.message; });
    }
  };

  const setDeadline = (booking) => {
    if (deadlineTimer) clearInterval(deadlineTimer);
    deadlineAt = null;
    deadlineMessage.hidden = true;
    deadlineRefresh = false;
    if (booking.status !== "pending" || booking.payment_seconds_left == null) return;
    deadlineAt = Date.now() + Math.max(0, Number(booking.payment_seconds_left)) * 1000;
    updateDeadline();
    deadlineTimer = setInterval(updateDeadline, 1000);
  };

  const voucherCall = async (method, body) => {
    let response;
    try {
      response = await window.ParkingLagbeAPI.request(`/api/v1/vouchers/bookings/${encodeURIComponent(bookingId)}`, {
        method, cache: "no-store", headers: { "Content-Type": "application/json" },
        body: body ? JSON.stringify(body) : undefined,
      });
    } catch {
      throw new Error("Cannot reach the server. Try again.");
    }
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = result.detail;
      throw new Error(typeof detail === "string" ? detail
        : Array.isArray(detail) ? "Enter a voucher code." : "Could not update the voucher.");
    }
    return result;
  };

  const renderFee = (booking) => {
    const fee = booking.fee;
    const voucher = booking.voucher;
    const currency = fee?.currency || "BDT";
    const open = booking.status === "pending" && Boolean(fee);
    const pendingBadge = document.querySelector(".pending-badge");
    const confirmedBadge = document.querySelector(".confirmed-badge");
    const completedBadge = document.querySelector(".completed-badge");
    const cancelledBadge = document.querySelector(".cancelled-badge");
    const statusArrow = document.querySelector(".status-arrow");
    const verifiedCopy = document.querySelector(".verified-copy");
    pendingBadge.hidden = booking.status !== "pending";
    confirmedBadge.hidden = booking.status !== "confirmed";
    completedBadge.hidden = booking.status !== "completed";
    cancelledBadge.hidden = booking.status !== "cancelled";
    statusArrow.hidden = booking.status !== "pending";
    verifiedCopy.textContent = booking.status === "confirmed" ? "payment verified"
      : booking.status === "completed" ? "scheduled end time passed"
        : booking.status === "cancelled" ? "payment deadline passed" : "after payment is verified";
    el("fee-rate").textContent = fee ? `${money(fee.hourly_rate, currency)} / hour` : "Set by host";
    el("fee-subtotal").textContent = fee
      ? `${money(voucher ? voucher.original_amount : fee.amount, currency)} (${fee.billed_hours} h billed)`
      : "Register this vehicle under My vehicles first";
    el("fee-discount-line").hidden = !voucher;
    el("fee-discount").textContent = voucher ? `${voucher.code} −${money(voucher.discount_amount, currency)}` : "";
    el("fee-total-amount").textContent = fee ? money(fee.amount, currency) : "—";
    voucherInput.disabled = !open;
    voucherButton.disabled = !open;
    voucherInput.readOnly = Boolean(voucher);
    if (voucher) voucherInput.value = voucher.code;
    voucherButton.textContent = voucher ? "Remove" : "Apply";
    payButton.removeAttribute("title");
    if (booking.status === "confirmed") {
      payButton.disabled = true;
      payButton.textContent = booking.payment?.method === "Voucher" ? "Paid in full by the voucher" : "Paid";
      el("success-title").textContent = "Booking confirmed";
      el("success-description").textContent = "Payment received. Your parking booking is confirmed.";
    } else if (booking.status !== "pending") {
      payButton.disabled = true;
      payButton.textContent = `Booking ${booking.status}`;
      if (booking.status === "completed") {
        el("success-title").textContent = "Booking completed";
        el("success-description").textContent = "The scheduled end time has passed.";
      } else if (booking.status === "cancelled") {
        el("success-title").textContent = "Booking cancelled";
        el("success-description").textContent = "The payment deadline passed before payment was confirmed.";
      }
    } else {
      payButton.disabled = !fee;
      payButton.textContent = fee ? `Pay ${money(fee.amount, currency)}` : "Payment unavailable";
    }
    setDeadline(booking);
    return booking;
  };

  const voucherAction = async () => {
    const removing = voucherButton.textContent === "Remove";
    const code = voucherInput.value.trim();
    if (!removing && !code) { say("Enter a voucher code."); return; }
    voucherButton.disabled = true;
    try {
      const booking = await voucherCall(removing ? "DELETE" : "POST", removing ? null : { code });
      if (removing) voucherInput.value = "";
      renderFee(booking);
      say(removing ? "Voucher removed."
        : booking.status === "confirmed" ? `Voucher ${booking.voucher.code} covers the whole fee. Your booking is confirmed.`
          : `Voucher ${booking.voucher.code} applied: −${money(booking.voucher.discount_amount, booking.fee.currency)}.`, true);
    } catch (error) {
      voucherButton.disabled = false;
      say(error.message);
    }
  };

  if (bookingId) {
    voucherButton.addEventListener("click", voucherAction);
    voucherInput.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); if (!voucherButton.disabled) voucherAction(); }
    });
    payButton.addEventListener("click", async () => {
      payButton.disabled = true;
      paymentMessage.textContent = "";
      paymentMessage.classList.remove("is-ok");
      try {
        const startResponse = await window.ParkingLagbeAPI.request("/api/v1/payments/start", {
          method: "POST", cache: "no-store", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ kind: "booking", ref_id: Number(bookingId), method: "Card" }),
        });
        const start = await startResponse.json().catch(() => ({}));
        if (!startResponse.ok) {
          const detail = start.detail;
          const error = new Error(typeof detail === "string" ? detail : "Could not start the payment.");
          error.status = startResponse.status;
          throw error;
        }
        if (start.gateway_url) { window.location.assign(start.gateway_url); return; }
        const response = await window.ParkingLagbeAPI.request(`/api/v1/prebook/${encodeURIComponent(bookingId)}/pay`, {
          method: "POST", cache: "no-store", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ method: "Card" }),
        });
        const result = await response.json().catch(() => ({}));
        if (!response.ok) {
          const detail = result.detail;
          const error = new Error(typeof detail === "string" ? detail : "Could not complete the payment.");
          error.status = response.status;
          throw error;
        }
        renderFee(result);
        paymentMessage.textContent = result.status === "confirmed"
          ? `Payment received. Booking #${result.id} is confirmed.` : `Booking status: ${result.status}.`;
        paymentMessage.classList.toggle("is-ok", result.status === "confirmed");
      } catch (error) {
        paymentMessage.textContent = error.message || "Could not complete the payment.";
        if (error.status === 409) voucherCall("GET").then(renderFee).catch(() => {});
        else payButton.disabled = false;
      }
    });
    voucherCall("GET").then(renderFee).catch((error) => say(error.message));
  }
  /* ---------------------------------------------- end of Member 2 (Humaira)'s part */
})();
