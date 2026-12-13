/* Attendant panel (common workflow): record vehicles entering and leaving the
   slots of the host this attendant works for. Attendants cannot change slots,
   bookings or their own profile.
   Each sidebar item is its own page of this panel, chosen by the URL hash
   (attendant.html#entry-exit, #parked, ...), so links from other pages work. */

(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
  const toDate = (iso) => new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  const time = (iso) => toDate(iso).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
  const duration = (minutes) => (minutes >= 60 ? `${Math.floor(minutes / 60)} h ${minutes % 60} min` : `${minutes} min`);
  const plateKey = (value) => String(value ?? "").replace(/[^a-z0-9]/gi, "").toUpperCase();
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
    $("page-title").textContent = VIEWS[view];
    document.title = `${VIEWS[view]} · Attendant Panel · ParkingLagbe?`;
    $("message").textContent = "";
    if (view === "gate-history") mountGateLog();
  }

  // The vehicles logged at this attendant's gate (shared view with the host: core/gate-log.js).
  function mountGateLog() {
    if (!data) return; // load() mounts it as soon as the overview arrives
    logMounted = true;
    const root = $("gate-log");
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
    const el = $("toast");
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
    const input = $(inputId);
    const image = input.files?.[0];
    const status = $(statusId);
    if (!image) return;
    status.textContent = "Recognizing plate…";
    try {
      const form = new FormData();
      form.append("image", image);
      const result = await api("/api/v1/attendant/recognize-plate", {
        method: "POST", body: form, headers: {},
      });
      if (inputId === "entry-plate-image") {
        $("entry-plate").value = result.plate;
        $("entry-error").textContent = "Check the recognized plate and correct it if needed before recording entry.";
        status.textContent = `Recognized ${result.plate}${Number.isFinite(result.confidence) ? ` (${Math.round(result.confidence * 100)}% confidence)` : ""}.`;
        $("entry-plate").focus();
      } else {
        const match = data.parked.find((item) => plateKey(item.vehicle_plate) === plateKey(result.plate));
        if (!match) throw new Error(`Recognized ${result.plate}, but it is not parked at your gate. Select the correct vehicle manually.`);
        $("exit-session").value = String(match.id);
        $("exit-error").textContent = "";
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
    $("signed-in-user").textContent = `Signed in as ${attendant.full_name}`;
    $("eyebrow").textContent = `Attendant Panel · ${attendant.host_name}'s parking${gate ? ` · ${gate.name}` : ""}`;

    // Which gate am I at, and what may it do?
    const KIND_TEXT = { both: "entry and exit", entry: "entry only", exit: "exit only" };
    const banner = $("gate-banner");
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
    $("board-title").textContent = gate ? `Slots at ${gate.area}` : "Slots at your gate";
    const free = slots.filter((s) => s.state === "free").length;
    $("stat-parked").textContent = parked.length;
    $("stat-free").textContent = free;
    $("stat-free-note").textContent = `of ${slots.length} slot${slots.length === 1 ? "" : "s"}`;
    $("stat-arrivals").textContent = arrivals.length;
    $("stat-shift").textContent = attendant.shift || "Not set";
    $("nav-parked").textContent = parked.length || "";
    $("nav-arrivals").textContent = arrivals.length || "";

    // Entry mode: app arrivals are explicitly selected and validated server-side;
    // walk-ins may only pick a currently free slot and must give an expected stay.
    const select = $("entry-slot");
    const chosen = select.value;
    const usable = slots.filter((s) => s.state === "free");
    select.innerHTML = usable.length
      ? `<option value="">Choose a slot…</option>` + usable.map((s) => `<option value="${s.id}">${esc(s.code)} · ${esc(s.area)} · Floor ${esc(s.floor)} · ${esc(s.type)}</option>`).join("")
      : `<option value="">No free slot right now</option>`;
    if (usable.some((s) => String(s.id) === chosen)) select.value = chosen;
    const bookingSelect = $("entry-booking");
    const chosenBooking = bookingSelect.value;
    bookingSelect.innerHTML = arrivals.length
      ? `<option value="">Choose an app booking…</option>` + arrivals.map((a) => `<option value="${a.id}">#${a.id} · ${esc(a.vehicle_plate)} · ${esc(a.slot_code)} · ${a.status === "confirmed" ? "confirmed" : "pending"}</option>`).join("")
      : `<option value="">No upcoming app bookings</option>`;
    if (arrivals.some((a) => String(a.id) === chosenBooking)) bookingSelect.value = chosenBooking;
    syncEntryMode();
    refreshWalkinQuote();
    if (!canEnter) $("entry-error").textContent = blocked("entry");
    else if ($("entry-error").textContent === blocked("entry")) $("entry-error").textContent = "";

    // Exit form: vehicles parked now.
    const exitSelect = $("exit-session");
    const chosenExit = exitSelect.value;
    exitSelect.innerHTML = parked.length
      ? `<option value="">Choose a vehicle…</option>` + parked.map((p) => `<option value="${p.id}">${esc(p.vehicle_plate)} · slot ${esc(p.slot_code)} · since ${esc(time(p.entry_at))}</option>`).join("")
      : `<option value="">No vehicle is parked right now</option>`;
    if (parked.some((p) => String(p.id) === chosenExit)) exitSelect.value = chosenExit;
    $("exit-save").disabled = parked.length === 0 || !canExit;
    if (!canExit) $("exit-error").textContent = blocked("exit");
    else if ($("exit-error").textContent === blocked("exit")) $("exit-error").textContent = "";

    $("parked-rows").innerHTML = parked.map((p) => {
      const late = p.overstay_minutes > 0;
      return `
      <tr>
        <td class="code">${esc(p.vehicle_plate)}</td>
        <td class="code">${esc(p.slot_code)}</td>
        <td class="when">${esc(time(p.entry_at))}</td>
        <td>${p.booking_id
          ? `<span class="code">#${esc(p.booking_id)}</span> <span class="${late ? "late" : "muted small"}">${late ? `overstay ${esc(duration(p.overstay_minutes))}` : "until"} ${esc(time(p.booking_end))}</span>`
          : `<span class="tag s-walkin">Walk-in</span>${p.booking_end ? ` <span class="${late ? "late" : "muted small"}">${late ? `overstay ${esc(duration(p.overstay_minutes))}` : "until"} ${esc(time(p.booking_end))}</span>` : ""}`}</td>
        <td>${esc(p.entry_by || "—")}</td>
        <td><button class="btn btn-sm btn-primary" type="button" data-exit="${p.id}">Record exit</button></td>
      </tr>`;
    }).join("");
    $("parked-empty").hidden = parked.length > 0;
    $("parked-empty").textContent = "No vehicles parked right now.";

    const parkedSlots = new Set(parked.map((p) => p.slot_id));
    $("arrival-rows").innerHTML = arrivals.map((a) => {
      const paid = a.status === "confirmed";
      return `
      <tr>
        <td class="code">#${esc(a.id)}</td>
        <td class="code">${esc(a.vehicle_plate)}</td>
        <td class="code">${esc(a.slot_code)}</td>
        <td class="when">${esc(time(a.start_at))}</td>
        <td class="when">${esc(time(a.end_at))}</td>
        <td><span class="tag ${paid ? "s-paid" : "s-unpaid"}">${paid ? "Paid" : "Not paid"}</span></td>
        <td>${paid && !parkedSlots.has(a.slot_id)
          ? `<button class="btn btn-sm" type="button" data-checkin="${a.id}">Check in</button>` : ""}</td>
      </tr>`;
    }).join("");
    $("arrival-empty").hidden = arrivals.length > 0;
    $("arrival-empty").textContent = "No bookings expected in the next 12 hours.";

    $("slot-board").innerHTML = slots.length ? slots.map((s) => `
      <div class="slot-card is-${esc(s.state)}">
        <span class="code">${esc(s.code)}</span>
        <small>${esc(s.area)} · Floor ${esc(s.floor)} · ${esc(s.type)}</small>
        <span class="state">${esc(STATE_LABEL[s.state])}${
          s.parked ? ` · ${esc(s.parked.vehicle_plate)}` : s.booking ? ` · ${esc(s.booking.vehicle_plate)}` : ""}</span>
      </div>`).join("") : `<p class="empty">${gate ? "There are no slots at your gate's area." : "No slots to show until your host assigns you a gate."}</p>`;

    $("recent-rows").innerHTML = recent.map((r) => `
      <tr>
        <td class="code">${esc(r.vehicle_plate)}</td>
        <td class="code">${esc(r.slot_code)}</td>
        <td class="when">${esc(time(r.entry_at))}</td>
        <td class="when">${esc(time(r.exit_at))}</td>
        <td>${esc(r.exit_by || "—")}</td>
      </tr>`).join("");
    $("recent-empty").hidden = recent.length > 0;
    $("recent-empty").textContent = "No vehicles have left yet.";
  }

  async function load() {
    data = await api("/api/v1/attendant/overview");
    $("message").textContent = "";
    render();
    if (currentView() === "gate-history" && !logMounted) mountGateLog();
  }

  /* ------------------------------------------------------------ actions */

  function syncEntryMode() {
    const walkIn = $("entry-mode").value === "walk_in";
    $("entry-booking-field").hidden = walkIn;
    $("entry-slot-field").hidden = !walkIn;
    $("walkin-details-row").hidden = !walkIn;
    $("entry-payment-field").hidden = !walkIn;
    const canEnter = Boolean(data?.gate?.can_enter);
    const chosenSlot = data?.slots.find((slot) => String(slot.id) === $("entry-slot").value && slot.state === "free");
    const hasTarget = walkIn ? Boolean(chosenSlot) : data?.arrivals.length > 0;
    const paidAtEntry = !walkIn || $("entry-payment-received").checked;
    $("entry-save").disabled = !canEnter || !hasTarget || (walkIn && (!walkinQuote || !paidAtEntry));
  }

  async function refreshWalkinQuote() {
    const requestId = ++quoteRequest;
    const walkIn = $("entry-mode").value === "walk_in";
    const slotId = $("entry-slot").value;
    if (!walkIn || !slotId) {
      walkinQuote = null;
      $("entry-payment-received").checked = false;
      $("entry-fee-total").value = "Choose a slot";
      syncEntryMode();
      return;
    }
    walkinQuote = null;
    $("entry-payment-received").checked = false;
    $("entry-fee-total").value = "Calculating…";
    syncEntryMode();
    const params = new URLSearchParams({
      slot_id: slotId,
      expected_duration_minutes: $("entry-duration").value,
    });
    const plate = $("entry-plate").value.trim();
    if (plate) params.set("vehicle_plate", plate);
    try {
      const quote = await api(`/api/v1/attendant/walk-in-quote?${params}`);
      if (requestId !== quoteRequest) return;
      walkinQuote = quote;
      $("entry-fee-total").value = `${quote.currency} ${Number(quote.amount).toFixed(2)}`;
    } catch (error) {
      if (requestId !== quoteRequest) return;
      $("entry-fee-total").value = error.message;
    }
    syncEntryMode();
  }

  $("entry-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const error = $("entry-error");
    error.textContent = "";
    const entryType = $("entry-mode").value;
    const selectedBooking = data.arrivals.find((item) => item.id === Number($("entry-booking").value));
    const slotId = entryType === "booking" ? Number(selectedBooking?.slot_id) : Number($("entry-slot").value);
    const plate = $("entry-plate").value.trim();
    if (entryType === "booking" && !selectedBooking) { error.textContent = "Choose an app booking."; $("entry-booking").focus(); return; }
    if (entryType === "walk_in" && !slotId) { error.textContent = "Choose a free slot for the walk-in."; $("entry-slot").focus(); return; }
    if (entryType === "walk_in" && !walkinQuote) { error.textContent = "Wait for the walk-in fee to load."; return; }
    if (entryType === "walk_in" && !$("entry-payment-received").checked) { error.textContent = "Collect the displayed cash fee before recording entry."; $("entry-payment-received").focus(); return; }
    if (plate.replace(/[^A-Za-z0-9]/g, "").length < 2) { error.textContent = "Enter the vehicle's plate number."; $("entry-plate").focus(); return; }
    const button = $("entry-save");
    button.disabled = true;
    try {
      const { session } = await api("/api/v1/attendant/entry", {
        method: "POST", body: JSON.stringify({
          slot_id: slotId, vehicle_plate: plate, entry_type: entryType,
          booking_id: entryType === "booking" ? selectedBooking.id : null,
          expected_duration_minutes: entryType === "walk_in" ? Number($("entry-duration").value) : null,
          entry_payment_received: entryType === "walk_in" && $("entry-payment-received").checked,
        }),
      });
      toast(`${session.vehicle_plate} entered slot ${session.slot_code} at ${session.gate}${session.walk_in ? ` · ${session.currency} ${Number(session.upfront_fee).toFixed(2)} collected` : ` · booking #${session.booking_id}`}.`);
      $("entry-plate").value = "";
      $("entry-slot").value = "";
      $("entry-booking").value = "";
      $("entry-payment-received").checked = false;
      await load();
    } catch (err) {
      error.textContent = err.message;
    } finally {
      button.disabled = false;
    }
  });

  $("entry-mode").addEventListener("change", () => {
    syncEntryMode();
    $("entry-error").textContent = "";
    refreshWalkinQuote();
  });
  $("entry-slot").addEventListener("change", refreshWalkinQuote);
  $("entry-duration").addEventListener("change", refreshWalkinQuote);
  $("entry-plate").addEventListener("input", () => {
    clearTimeout(quoteDelay);
    quoteDelay = setTimeout(refreshWalkinQuote, 300);
  });
  $("entry-payment-received").addEventListener("change", syncEntryMode);
  $("entry-booking").addEventListener("change", () => {
    const booking = data.arrivals.find((item) => item.id === Number($("entry-booking").value));
    if (booking) $("entry-plate").value = booking.vehicle_plate;
    $("entry-error").textContent = "";
  });
  $("entry-plate").addEventListener("input", () => { $("entry-error").textContent = ""; });
  $("entry-recognize").addEventListener("click", () => $("entry-plate-image").click());
  $("entry-plate-image").addEventListener("change", () => recognizeImage("entry-plate-image", "entry-scan-status"));
  $("exit-recognize").addEventListener("click", () => $("exit-plate-image").click());
  $("exit-plate-image").addEventListener("change", () => recognizeImage("exit-plate-image", "exit-scan-status"));

  async function recordExit(sessionId) {
    const p = data.parked.find((x) => x.id === Number(sessionId));
    if (!p || !confirm(`Record that ${p.vehicle_plate} left slot ${p.slot_code}?`)) return false;
    try {
      const { session } = await api(`/api/v1/attendant/exit/${p.id}`, { method: "POST" });
      toast(`${session.vehicle_plate} left ${session.slot_code} at ${session.gate} after ${duration(session.stay_minutes)}${
        session.overstay_minutes ? ` (${duration(session.overstay_minutes)} past its expected end)` : ""}.`);
      await load();
      return true;
    } catch (err) {
      toast(err.message, true);
      load().catch(() => {});
      return false;
    }
  }

  $("parked-rows").addEventListener("click", (e) => {
    const id = e.target.closest("[data-exit]")?.dataset.exit;
    if (id) recordExit(id);
  });

  $("exit-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const id = $("exit-session").value;
    $("exit-error").textContent = id ? "" : "Choose the vehicle that is leaving.";
    if (!id) { $("exit-session").focus(); return; }
    const button = $("exit-save");
    button.disabled = true;
    if (await recordExit(id)) $("exit-session").value = "";
    button.disabled = data.parked.length === 0;
  });

  $("exit-session").addEventListener("change", () => { $("exit-error").textContent = ""; });

  $("arrival-rows").addEventListener("click", (e) => {
    const id = e.target.closest("[data-checkin]")?.dataset.checkin;
    if (!id) return;
    const a = data.arrivals.find((x) => x.id === Number(id));
    location.hash = "#entry-exit";
    $("entry-mode").value = "booking";
    syncEntryMode();
    $("entry-booking").value = String(a.id);
    $("entry-plate").value = a.vehicle_plate;
    $("entry-error").textContent = "";
    $("entry-save").focus();
  });

  $("refresh").addEventListener("click", () => load().catch((err) => { $("message").textContent = err.message; }));

  $("logout-button").addEventListener("click", async () => {
    await ParkingLagbeAPI.request("/api/v1/auth/logout", { method: "POST" });
    location.assign("auth.html?mode=login");
  });

  window.addEventListener("hashchange", showView);
  showView();
  load().catch((err) => { $("message").textContent = err.message; });
  // Keep the board current while the attendant works (other attendants, new bookings).
  setInterval(() => { if (!document.hidden) load().catch(() => {}); }, 30000);
})();
