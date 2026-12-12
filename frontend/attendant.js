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

    // Entry form: only slots that can take a vehicle now.
    const select = $("entry-slot");
    const chosen = select.value;
    const usable = slots.filter((s) => s.state === "free" || s.state === "booked");
    select.innerHTML = usable.length
      ? `<option value="">Choose a slot…</option>` + usable.map((s) => `<option value="${s.id}">${esc(s.code)} · ${esc(s.area)} · Floor ${esc(s.floor)} · ${esc(s.type)}${
        s.state === "booked" ? ` · booked for ${esc(s.booking.vehicle_plate)}` : ""}</option>`).join("")
      : `<option value="">No free slot right now</option>`;
    if (usable.some((s) => String(s.id) === chosen)) select.value = chosen;
    $("entry-save").disabled = usable.length === 0 || !canEnter;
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
      const late = p.booking_end && toDate(p.booking_end) < new Date();
      return `
      <tr>
        <td class="code">${esc(p.vehicle_plate)}</td>
        <td class="code">${esc(p.slot_code)}</td>
        <td class="when">${esc(time(p.entry_at))}</td>
        <td>${p.booking_id
          ? `<span class="code">#${esc(p.booking_id)}</span> <span class="${late ? "late" : "muted small"}">${late ? "booking ended" : "until"} ${esc(time(p.booking_end))}</span>`
          : `<span class="tag s-walkin">Walk-in</span>`}</td>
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

  $("entry-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const error = $("entry-error");
    error.textContent = "";
    const slotId = Number($("entry-slot").value);
    const plate = $("entry-plate").value.trim();
    if (!slotId) { error.textContent = "Choose a slot."; $("entry-slot").focus(); return; }
    if (plate.replace(/[^A-Za-z0-9]/g, "").length < 2) { error.textContent = "Enter the vehicle's plate number."; $("entry-plate").focus(); return; }
    const button = $("entry-save");
    button.disabled = true;
    try {
      const { session } = await api("/api/v1/attendant/entry", {
        method: "POST", body: JSON.stringify({ slot_id: slotId, vehicle_plate: plate }),
      });
      toast(`${session.vehicle_plate} entered slot ${session.slot_code} at ${session.gate}${session.walk_in ? " (walk-in)" : ` · booking #${session.booking_id}`}.`);
      $("entry-plate").value = "";
      $("entry-slot").value = "";
      await load();
    } catch (err) {
      error.textContent = err.message;
    } finally {
      button.disabled = false;
    }
  });

  $("entry-plate").addEventListener("input", () => { $("entry-error").textContent = ""; });

  async function recordExit(sessionId) {
    const p = data.parked.find((x) => x.id === Number(sessionId));
    if (!p || !confirm(`Record that ${p.vehicle_plate} left slot ${p.slot_code}?`)) return false;
    try {
      const { session } = await api(`/api/v1/attendant/exit/${p.id}`, { method: "POST" });
      toast(`${session.vehicle_plate} left ${session.slot_code} at ${session.gate} after ${duration(session.stay_minutes)}${
        session.overstay_minutes ? ` (${duration(session.overstay_minutes)} past the booking)` : ""}.`);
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
    const select = $("entry-slot");
    if (![...select.options].some((o) => o.value === String(a.slot_id))) {
      toast(`Slot ${a.slot_code} cannot take a vehicle right now.`, true);
      return;
    }
    location.hash = "#entry-exit";
    select.value = String(a.slot_id);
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
