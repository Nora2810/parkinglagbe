/* Attendant panel: record vehicles entering and leaving their host's slots.
   Each sidebar link selects a view by changing the URL hash.

   JavaScript notes for this page:
   - getElement() finds a page element by its id.
   - async/await waits for API responses before updating the page.
   - Event listeners connect buttons and forms to their actions. */
function startAttendantPage() {
  "use strict";

  function getElement(id) {
    return document.getElementById(id);
  }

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

  function toDate(value) {
    const hasTimezone = /[zZ]|[+-]\d\d:?\d\d$/.test(value);
    if (hasTimezone) {
      return new Date(value);
    }
    return new Date(`${value}Z`);
  }

  function formatTime(value) {
    return toDate(value).toLocaleString([], {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
  }

  function formatDuration(minutes) {
    if (minutes >= 60) {
      const hours = Math.floor(minutes / 60);
      const remainingMinutes = minutes % 60;
      return `${hours} h ${remainingMinutes} min`;
    }
    return `${minutes} min`;
  }

  function normalizePlate(value) {
    return String(value ?? "").replace(/[^a-z0-9]/gi, "").toUpperCase();
  }
  const STATE_LABEL = { free: "Free", occupied: "Occupied", booked: "Booked now", maintenance: "Maintenance" };
  const VIEWS = {
    dashboard: "Dashboard",
    "entry-exit": "Entry & Exit",
    parked: "Parked Now",
    arrivals: "Expected Arrivals",
    recent: "Recently Left",
    "gate-history": "Gate History",
  };
  let data = null;
  let toastTimer = null;
  let logMounted = false;
  let walkinQuote = null;
  let quoteRequest = 0;
  let quoteDelay = null;

  function currentView() {
    const view = location.hash.slice(1);
    return Object.hasOwn(VIEWS, view) ? view : "dashboard";
  }

  function showView() {
    const view = currentView();
    document.querySelectorAll("[data-view]").forEach((section) => {
      section.hidden = section.dataset.view !== view;
    });
    document.querySelectorAll("[data-nav]").forEach((link) => {
      const active = link.dataset.nav === view;
      link.classList.toggle("is-active", active);
      if (active) link.setAttribute("aria-current", "page"); else link.removeAttribute("aria-current");
    });
    getElement("page-title").textContent = VIEWS[view];
    document.title = `${VIEWS[view]} · Attendant Panel · ParkingLagbe?`;
    getElement("message").textContent = "";
    if (view === "gate-history") mountGateLog();
  }

  // The vehicles logged at this attendant's gate (shared view with the host: core/gate-log.js).
  function mountGateLog() {
    if (!data) return; // load() mounts it as soon as the overview arrives
    logMounted = true;
    const root = getElement("gate-log");
    if (!data.gate) {
      root.innerHTML = `<p class="empty">You are not assigned to a gate yet, so there is no gate log.</p>`;
      return;
    }
    GateLog.mount(root, ({ start, end }) => {
      const params = new URLSearchParams();
      if (start) params.set("start", start);
      if (end) params.set("end", end);
      return api(`/api/v1/attendant/gate-history${params.toString() ? `?${params}` : ""}`);
    }, GateLog.presetRange("today"));
  }

  function toast(text, isError = false) {
    const el = getElement("toast");
    el.textContent = text;
    el.classList.toggle("is-error", isError);
    el.classList.add("is-visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("is-visible"), 4500);
  }

  async function api(path, options = {}) {
    let response;
    try {
      response = await ParkingLagbeAPI.request(path, {
        cache: "no-store", headers: { "Content-Type": "application/json" }, ...options,
      });
    } catch {
      throw new Error("Cannot reach the server. Check the connection and try again.");
    }
    if (response.status === 401) {
      location.replace(`auth.html?mode=login&next=${encodeURIComponent(location.pathname)}`);
      throw new Error("Sign in to continue.");
    }
    const body = await response.json().catch(() => ({}));
    if (response.status === 403 && path.endsWith("/overview")) {
      if (body.detail && !/does not have access/.test(body.detail)) throw new Error(body.detail);
      location.replace("index.html");
      throw new Error("This page is for attendants.");
    }
    if (!response.ok) {
      const detail = body.detail;
      throw new Error(typeof detail === "string" ? detail
        : Array.isArray(detail) ? detail.map((d) => (d.msg || "").replace(/^Value error, /, "")).join(" ")
          : `Request failed (${response.status})`);
    }
    return body;
  }

  async function recognizeImage(inputId, statusId) {
    const input = getElement(inputId);
    let image = null;
    if (input.files && input.files.length > 0) {
      image = input.files[0];
    }
    const status = getElement(statusId);
    if (!image) {
      return;
    }

    // Send the image to the backend; the server calls Plate Recognizer.
    status.textContent = "Recognizing plate…";
    try {
      const form = new FormData();
      form.append("image", image);
      const result = await api("/api/v1/attendant/recognize-plate", {
        method: "POST",
        body: form,
        headers: {},
      });

      if (inputId === "entry-plate-image") {
        getElement("entry-plate").value = result.plate;
        getElement("entry-error").textContent = "Check the recognized plate and correct it if needed before recording entry.";
        let confidenceText = "";
        if (Number.isFinite(result.confidence)) {
          confidenceText = ` (${Math.round(result.confidence * 100)}% confidence)`;
        }
        status.textContent = `Recognized ${result.plate}${confidenceText}.`;
        getElement("entry-plate").focus();
      } else {
        let match = null;
        for (let index = 0; index < data.parked.length; index += 1) {
          const parkedVehicle = data.parked[index];
          if (normalizePlate(parkedVehicle.vehicle_plate) === normalizePlate(result.plate)) {
            match = parkedVehicle;
            break;
          }
        }
        if (!match) {
          throw new Error(`Recognized ${result.plate}, but it is not parked at your gate. Select the correct vehicle manually.`);
        }

        getElement("exit-session").value = String(match.id);
        getElement("exit-error").textContent = "";
        status.textContent = `Matched ${result.plate} · slot ${match.slot_code}.`;
      }
    } catch (err) {
      status.textContent = err.message;
    } finally {
      input.value = "";
    }
  }

  /* ------------------------------------------------------------ rendering */

  function render() {
    const { attendant, slots, parked, arrivals, recent, gate } = data;
    getElement("signed-in-user").textContent = `Signed in as ${attendant.full_name}`;
    getElement("eyebrow").textContent = `Attendant Panel · ${attendant.host_name}'s parking${gate ? ` · ${gate.name}` : ""}`;

    // Which gate am I at, and what may it do?
    const KIND_TEXT = { both: "entry and exit", entry: "entry only", exit: "exit only" };
    const banner = getElement("gate-banner");
    banner.hidden = false;
    banner.classList.toggle("is-warn", !gate || !gate.is_active);
    banner.textContent = !gate
      ? "You are not assigned to a gate yet. Ask your host to choose your gate; until then you cannot log vehicles."
      : !gate.is_active
        ? `Your gate (${gate.name}) is turned off. Ask your host to turn it on.`
        : `Your gate: ${gate.name} · ${gate.area} · ${KIND_TEXT[gate.kind] || gate.kind}`;
    const canEnter = Boolean(gate && gate.can_enter);
    const canExit = Boolean(gate && gate.can_exit);
    const blocked = (what) => (!gate ? "Ask your host to assign you a gate first."
      : !gate.is_active ? "Your gate is turned off."
        : `${gate.name} is ${what === "entry" ? "an exit" : "an entry"}-only gate. Log ${what === "entry" ? "entries" : "exits"} at ${what === "entry" ? "an entry" : "an exit"} gate.`);
    getElement("board-title").textContent = gate ? `Slots at ${gate.area}` : "Slots at your gate";
    const free = slots.filter((s) => s.state === "free").length;
    getElement("stat-parked").textContent = parked.length;
    getElement("stat-free").textContent = free;
    getElement("stat-free-note").textContent = `of ${slots.length} slot${slots.length === 1 ? "" : "s"}`;
    getElement("stat-arrivals").textContent = arrivals.length;
    getElement("stat-shift").textContent = attendant.shift || "Not set";
    getElement("nav-parked").textContent = parked.length || "";
    getElement("nav-arrivals").textContent = arrivals.length || "";

    // Entry mode: app arrivals are explicitly selected and validated server-side;
    // walk-ins may only pick a currently free slot and must give an expected stay.
    const select = getElement("entry-slot");
    const chosen = select.value;
    const usable = slots.filter((s) => s.state === "free");
    select.innerHTML = usable.length
      ? `<option value="">Choose a slot…</option>` + usable.map((s) => `<option value="${s.id}">${escapeHtml(s.code)} · ${escapeHtml(s.area)} · Floor ${escapeHtml(s.floor)} · ${escapeHtml(s.type)}</option>`).join("")
      : `<option value="">No free slot right now</option>`;
    if (usable.some((s) => String(s.id) === chosen)) select.value = chosen;
    const bookingSelect = getElement("entry-booking");
    const chosenBooking = bookingSelect.value;
    bookingSelect.innerHTML = arrivals.length
      ? `<option value="">Choose an app booking…</option>` + arrivals.map((a) => `<option value="${a.id}">#${a.id} · ${escapeHtml(a.vehicle_plate)} · ${escapeHtml(a.slot_code)} · ${a.status === "confirmed" ? "confirmed" : "pending"}</option>`).join("")
      : `<option value="">No upcoming app bookings</option>`;
    if (arrivals.some((a) => String(a.id) === chosenBooking)) bookingSelect.value = chosenBooking;
    syncEntryMode();
    refreshWalkinQuote();
    if (!canEnter) getElement("entry-error").textContent = blocked("entry");
    else if (getElement("entry-error").textContent === blocked("entry")) getElement("entry-error").textContent = "";

    // Exit form: vehicles parked now.
    const exitSelect = getElement("exit-session");
    const chosenExit = exitSelect.value;
    exitSelect.innerHTML = parked.length
      ? `<option value="">Choose a vehicle…</option>` + parked.map((p) => `<option value="${p.id}">${escapeHtml(p.vehicle_plate)} · slot ${escapeHtml(p.slot_code)} · since ${escapeHtml(formatTime(p.entry_at))}</option>`).join("")
      : `<option value="">No vehicle is parked right now</option>`;
    if (parked.some((p) => String(p.id) === chosenExit)) exitSelect.value = chosenExit;
    getElement("exit-save").disabled = parked.length === 0 || !canExit;
    if (!canExit) getElement("exit-error").textContent = blocked("exit");
    else if (getElement("exit-error").textContent === blocked("exit")) getElement("exit-error").textContent = "";

    getElement("parked-rows").innerHTML = parked.map((p) => {
      const late = p.overstay_minutes > 0;
      return `
      <tr>
        <td class="code">${escapeHtml(p.vehicle_plate)}</td>
        <td class="code">${escapeHtml(p.slot_code)}</td>
        <td class="when">${escapeHtml(formatTime(p.entry_at))}</td>
        <td>${p.booking_id
          ? `<span class="code">#${escapeHtml(p.booking_id)}</span> <span class="${late ? "late" : "muted small"}">${late ? `overstay ${escapeHtml(formatDuration(p.overstay_minutes))}` : "until"} ${escapeHtml(formatTime(p.booking_end))}</span>`
          : `<span class="tag s-walkin">Walk-in</span>${p.booking_end ? ` <span class="${late ? "late" : "muted small"}">${late ? `overstay ${escapeHtml(formatDuration(p.overstay_minutes))}` : "until"} ${escapeHtml(formatTime(p.booking_end))}</span>` : ""}`}</td>
        <td>${escapeHtml(p.entry_by || "—")}</td>
        <td><button class="btn btn-sm btn-primary" type="button" data-exit="${p.id}">Record exit</button></td>
      </tr>`;
    }).join("");
    getElement("parked-empty").hidden = parked.length > 0;
    getElement("parked-empty").textContent = "No vehicles parked right now.";

    const parkedSlots = new Set(parked.map((p) => p.slot_id));
    getElement("arrival-rows").innerHTML = arrivals.map((a) => {
      const paid = a.status === "confirmed";
      return `
      <tr>
        <td class="code">#${escapeHtml(a.id)}</td>
        <td class="code">${escapeHtml(a.vehicle_plate)}</td>
        <td class="code">${escapeHtml(a.slot_code)}</td>
        <td class="when">${escapeHtml(formatTime(a.start_at))}</td>
        <td class="when">${escapeHtml(formatTime(a.end_at))}</td>
        <td><span class="tag ${paid ? "s-paid" : "s-unpaid"}">${paid ? "Paid" : "Not paid"}</span></td>
        <td>${paid && !parkedSlots.has(a.slot_id)
          ? `<button class="btn btn-sm" type="button" data-checkin="${a.id}">Check in</button>` : ""}</td>
      </tr>`;
    }).join("");
    getElement("arrival-empty").hidden = arrivals.length > 0;
    getElement("arrival-empty").textContent = "No bookings expected in the next 12 hours.";

    getElement("slot-board").innerHTML = slots.length ? slots.map((s) => `
      <div class="slot-card is-${escapeHtml(s.state)}">
        <span class="code">${escapeHtml(s.code)}</span>
        <small>${escapeHtml(s.area)} · Floor ${escapeHtml(s.floor)} · ${escapeHtml(s.type)}</small>
        <span class="state">${escapeHtml(STATE_LABEL[s.state])}${
          s.parked ? ` · ${escapeHtml(s.parked.vehicle_plate)}` : s.booking ? ` · ${escapeHtml(s.booking.vehicle_plate)}` : ""}</span>
      </div>`).join("") : `<p class="empty">${gate ? "There are no slots at your gate's area." : "No slots to show until your host assigns you a gate."}</p>`;

    getElement("recent-rows").innerHTML = recent.map((r) => `
      <tr>
        <td class="code">${escapeHtml(r.vehicle_plate)}</td>
        <td class="code">${escapeHtml(r.slot_code)}</td>
        <td class="when">${escapeHtml(formatTime(r.entry_at))}</td>
        <td class="when">${escapeHtml(formatTime(r.exit_at))}</td>
        <td>${escapeHtml(r.exit_by || "—")}</td>
      </tr>`).join("");
    getElement("recent-empty").hidden = recent.length > 0;
    getElement("recent-empty").textContent = "No vehicles have left yet.";
  }

  async function load() {
    data = await api("/api/v1/attendant/overview");
    getElement("message").textContent = "";
    render();
    if (currentView() === "gate-history" && !logMounted) mountGateLog();
  }

  /* ------------------------------------------------------------ actions */

  function syncEntryMode() {
    const walkIn = getElement("entry-mode").value === "walk_in";
    getElement("entry-booking-field").hidden = walkIn;
    getElement("entry-slot-field").hidden = !walkIn;
    getElement("walkin-details-row").hidden = !walkIn;
    getElement("entry-payment-field").hidden = !walkIn;
    let canEnter = false;
    if (data && data.gate && data.gate.can_enter) {
      canEnter = true;
    }

    let chosenSlot = null;
    if (data) {
      const selectedSlotId = getElement("entry-slot").value;
      for (let index = 0; index < data.slots.length; index += 1) {
        const slot = data.slots[index];
        if (String(slot.id) === selectedSlotId && slot.state === "free") {
          chosenSlot = slot;
          break;
        }
      }
    }

    let hasTarget = false;
    if (walkIn) {
      hasTarget = Boolean(chosenSlot);
    } else if (data) {
      hasTarget = data.arrivals.length > 0;
    }
    const paidAtEntry = !walkIn || getElement("entry-payment-received").checked;
    getElement("entry-save").disabled = !canEnter || !hasTarget || (walkIn && (!walkinQuote || !paidAtEntry));
  }

  async function refreshWalkinQuote() {
    const requestId = ++quoteRequest;
    const walkIn = getElement("entry-mode").value === "walk_in";
    const slotId = getElement("entry-slot").value;
    if (!walkIn || !slotId) {
      walkinQuote = null;
      getElement("entry-payment-received").checked = false;
      getElement("entry-fee-total").value = "Choose a slot";
      syncEntryMode();
      return;
    }
    walkinQuote = null;
    getElement("entry-payment-received").checked = false;
    getElement("entry-fee-total").value = "Calculating…";
    syncEntryMode();
    const params = new URLSearchParams({
      slot_id: slotId,
      expected_duration_minutes: getElement("entry-duration").value,
    });
    const plate = getElement("entry-plate").value.trim();
    if (plate) params.set("vehicle_plate", plate);
    try {
      const quote = await api(`/api/v1/attendant/walk-in-quote?${params}`);
      if (requestId !== quoteRequest) {
        return;
      }
      walkinQuote = quote;
      getElement("entry-fee-total").value = `${quote.currency} ${Number(quote.amount).toFixed(2)}`;
    } catch (error) {
      if (requestId !== quoteRequest) {
        return;
      }
      getElement("entry-fee-total").value = error.message;
    }
    syncEntryMode();
  }

  // Validate the selected entry mode, then send one entry request.
  getElement("entry-form").addEventListener("submit", async function (event) {
    event.preventDefault();
    const error = getElement("entry-error");
    error.textContent = "";
    const entryType = getElement("entry-mode").value;
    const selectedBookingId = Number(getElement("entry-booking").value);
    let selectedBooking = null;
    for (let index = 0; index < data.arrivals.length; index += 1) {
      if (data.arrivals[index].id === selectedBookingId) {
        selectedBooking = data.arrivals[index];
        break;
      }
    }

    let slotId = Number(getElement("entry-slot").value);
    if (entryType === "booking" && selectedBooking) {
      slotId = Number(selectedBooking.slot_id);
    }
    const plate = getElement("entry-plate").value.trim();
    if (entryType === "booking" && !selectedBooking) {
      error.textContent = "Choose an app booking.";
      getElement("entry-booking").focus();
      return;
    }
    if (entryType === "walk_in" && !slotId) {
      error.textContent = "Choose a free slot for the walk-in.";
      getElement("entry-slot").focus();
      return;
    }
    if (entryType === "walk_in" && !walkinQuote) {
      error.textContent = "Wait for the walk-in fee to load.";
      return;
    }
    if (entryType === "walk_in" && !getElement("entry-payment-received").checked) {
      error.textContent = "Collect the displayed cash fee before recording entry.";
      getElement("entry-payment-received").focus();
      return;
    }
    if (plate.replace(/[^A-Za-z0-9]/g, "").length < 2) {
      error.textContent = "Enter the vehicle's plate number.";
      getElement("entry-plate").focus();
      return;
    }

    const button = getElement("entry-save");
    button.disabled = true;
    try {
      const { session } = await api("/api/v1/attendant/entry", {
        method: "POST",
        body: JSON.stringify({
          slot_id: slotId,
          vehicle_plate: plate,
          entry_type: entryType,
          booking_id: entryType === "booking" ? selectedBooking.id : null,
          expected_duration_minutes: entryType === "walk_in"
            ? Number(getElement("entry-duration").value)
            : null,
          entry_payment_received: entryType === "walk_in"
            && getElement("entry-payment-received").checked,
        }),
      });

      let entryDetails = `booking #${session.booking_id}`;
      if (session.walk_in) {
        entryDetails = `${session.currency} ${Number(session.upfront_fee).toFixed(2)} collected`;
      }
      toast(`${session.vehicle_plate} entered slot ${session.slot_code} at ${session.gate} · ${entryDetails}.`);
      getElement("entry-plate").value = "";
      getElement("entry-slot").value = "";
      getElement("entry-booking").value = "";
      getElement("entry-payment-received").checked = false;
      await load();
    } catch (requestError) {
      error.textContent = requestError.message;
    } finally {
      button.disabled = false;
    }
  });

  getElement("entry-mode").addEventListener("change", () => {
    syncEntryMode();
    getElement("entry-error").textContent = "";
    refreshWalkinQuote();
  });
  getElement("entry-slot").addEventListener("change", refreshWalkinQuote);
  getElement("entry-duration").addEventListener("change", refreshWalkinQuote);
  getElement("entry-plate").addEventListener("input", () => {
    clearTimeout(quoteDelay);
    quoteDelay = setTimeout(refreshWalkinQuote, 300);
  });
  getElement("entry-payment-received").addEventListener("change", syncEntryMode);
  getElement("entry-booking").addEventListener("change", () => {
    const booking = data.arrivals.find((item) => item.id === Number(getElement("entry-booking").value));
    if (booking) getElement("entry-plate").value = booking.vehicle_plate;
    getElement("entry-error").textContent = "";
  });
  getElement("entry-plate").addEventListener("input", () => { getElement("entry-error").textContent = ""; });
  getElement("entry-recognize").addEventListener("click", () => getElement("entry-plate-image").click());
  getElement("entry-plate-image").addEventListener("change", () => recognizeImage("entry-plate-image", "entry-scan-status"));
  getElement("exit-recognize").addEventListener("click", () => getElement("exit-plate-image").click());
  getElement("exit-plate-image").addEventListener("change", () => recognizeImage("exit-plate-image", "exit-scan-status"));

  async function recordExit(sessionId) {
    let parkedVehicle = null;
    const selectedSessionId = Number(sessionId);
    for (let index = 0; index < data.parked.length; index += 1) {
      if (data.parked[index].id === selectedSessionId) {
        parkedVehicle = data.parked[index];
        break;
      }
    }

    if (!parkedVehicle) {
      return false;
    }
    if (!confirm(`Record that ${parkedVehicle.vehicle_plate} left slot ${parkedVehicle.slot_code}?`)) {
      return false;
    }

    try {
      const { session } = await api(`/api/v1/attendant/exit/${parkedVehicle.id}`, {
        method: "POST",
      });

      let overstayMessage = "";
      if (session.overstay_minutes) {
        overstayMessage = ` (${formatDuration(session.overstay_minutes)} past its expected end)`;
      }
      toast(`${session.vehicle_plate} left ${session.slot_code} at ${session.gate} after ${formatDuration(session.stay_minutes)}${overstayMessage}.`);
      await load();
      return true;
    } catch (requestError) {
      toast(requestError.message, true);
      load().catch(() => {});
      return false;
    }
  }

  // Table rows are rebuilt after refresh, so handle their button clicks here.
  getElement("parked-rows").addEventListener("click", (event) => {
    const button = event.target.closest("[data-exit]");
    const id = button ? button.dataset.exit : null;
    if (id) recordExit(id);
  });

  getElement("exit-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = getElement("exit-session").value;
    getElement("exit-error").textContent = id ? "" : "Choose the vehicle that is leaving.";
    if (!id) {
      getElement("exit-session").focus();
      return;
    }
    const button = getElement("exit-save");
    button.disabled = true;
    const exitRecorded = await recordExit(id);
    if (exitRecorded) {
      getElement("exit-session").value = "";
    }
    button.disabled = data.parked.length === 0;
  });

  getElement("exit-session").addEventListener("change", () => { getElement("exit-error").textContent = ""; });

  getElement("arrival-rows").addEventListener("click", (e) => {
    const id = e.target.closest("[data-checkin]")?.dataset.checkin;
    if (!id) return;
    const a = data.arrivals.find((x) => x.id === Number(id));
    location.hash = "#entry-exit";
    getElement("entry-mode").value = "booking";
    syncEntryMode();
    getElement("entry-booking").value = String(a.id);
    getElement("entry-plate").value = a.vehicle_plate;
    getElement("entry-error").textContent = "";
    getElement("entry-save").focus();
  });

  getElement("refresh").addEventListener("click", () => load().catch((err) => { getElement("message").textContent = err.message; }));

  getElement("logout-button").addEventListener("click", async () => {
    await ParkingLagbeAPI.request("/api/v1/auth/logout", { method: "POST" });
    location.assign("auth.html?mode=login");
  });

  window.addEventListener("hashchange", showView);
  showView();
  load().catch((err) => { getElement("message").textContent = err.message; });
  // Keep the board current while the attendant works (other attendants, new bookings).
  setInterval(() => { if (!document.hidden) load().catch(() => {}); }, 30000);
}

startAttendantPage();
