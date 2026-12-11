/* Module 1 F4 - Vehicle Parking History (driver). */
(() => {
  "use strict";
  const { $, esc, when, money, minutes, call } = M4;
  const KIND = { booking: "Booking", session: "Parking", fine: "Fine", payment: "Payment" };
  const state = { vehicles: [], vehicleId: null, events: [], kind: "all" };

  // Local calendar dates -> ISO instants (from = start of day, to = start of the next day).
  const startOfDay = (value) => new Date(`${value}T00:00:00`);
  const isoDate = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

  function renderVehicles() {
    $("vehicle-picker").innerHTML = state.vehicles.map((v) => `
      <button type="button" class="vehicle-card ${v.id === state.vehicleId ? "is-on" : ""}" data-vehicle="${v.id}"
        aria-pressed="${v.id === state.vehicleId}">
        <span class="plate">${esc(v.plate)}</span>
        <small>${esc(v.vehicle_type)} · ${v.sessions} parking${v.sessions === 1 ? "" : "s"} · spent ${esc(money(v.total_spent))}</small>
        ${v.fines_due ? `<small>Fines due: ${esc(money(v.fines_due))}</small>` : ""}
      </button>`).join("");
  }

  function details(e) {
    if (e.kind === "booking") return `${esc(when(e.start_at))} → ${esc(when(e.end_at))}`;
    if (e.kind === "session") return `In ${esc(when(e.entry_at))}${e.exit_at ? ` · Out ${esc(when(e.exit_at))}` : " · still parked"}${e.gate ? ` · Gate ${esc(e.gate)}` : ""}`;
    if (e.kind === "fine") {
      const extra = e.status === "waived" && e.waive_reason ? ` · Waived: ${esc(e.waive_reason)}` : "";
      return `${e.overstay_minutes} min past booking end · ${e.billed_hours} h × ${esc(money(e.fine_per_hour))}${extra}`;
    }
    return `${esc(e.method || "")}${e.reference ? ` · Ref ${esc(e.reference)}` : ""}`;
  }

  function renderEvents() {
    const rows = state.events.filter((e) => state.kind === "all" || e.kind === state.kind);
    $("rows").innerHTML = rows.map((e) => `
      <tr>
        <td class="when">${esc(when(e.at))}</td>
        <td><span class="tag k-${esc(e.kind)}">${esc(KIND[e.kind])}</span></td>
        <td>${esc(e.title)}<span class="sub">${details(e)}</span></td>
        <td class="code">${esc(e.slot_code || "—")}<span class="sub">${esc(e.area_name || "")}${e.floor ? ` · floor ${esc(e.floor)}` : ""}</span></td>
        <td class="num">${e.duration_minutes != null ? esc(minutes(e.duration_minutes)) : e.kind === "fine" ? esc(minutes(e.overstay_minutes)) : "—"}</td>
        <td class="num">${e.amount != null ? esc(money(e.amount)) : "—"}</td>
        <td><span class="tag s-${esc(e.status)}">${esc(String(e.status).replace("_", " "))}</span></td>
      </tr>`).join("");
    $("empty").hidden = rows.length > 0;
    $("empty").textContent = state.events.length
      ? "Nothing of this type in the selected dates."
      : "No history for this vehicle in the selected dates.";
  }

  function rangeParams() {
    const params = new URLSearchParams();
    const from = $("date-from").value;
    const to = $("date-to").value;
    if (from) params.set("date_from", startOfDay(from).toISOString());
    if (to) {
      const end = startOfDay(to);
      end.setDate(end.getDate() + 1);
      params.set("date_to", end.toISOString());
    }
    return params;
  }

  async function loadHistory() {
    if (!state.vehicleId) return;
    $("message").textContent = "";
    $("empty").hidden = false;
    $("empty").textContent = "Loading…";
    $("rows").innerHTML = "";
    try {
      const query = rangeParams().toString();
      const data = await call(`/api/v1/history/vehicles/${state.vehicleId}${query ? `?${query}` : ""}`);
      state.events = data.events;
      const s = data.summary;
      $("timeline-title").textContent = `Timeline · ${data.vehicle.plate}`;
      $("stat-paid").textContent = money(s.total_paid, s.currency);
      $("stat-bookings").textContent = s.bookings;
      $("stat-time").textContent = minutes(s.parked_minutes);
      $("stat-sessions").textContent = `${s.sessions} parking session${s.sessions === 1 ? "" : "s"}`;
      $("stat-due").textContent = money(s.fines_due, s.currency);
      $("stat-fines").textContent = `${money(s.fines_total, s.currency)} in fines`;
      renderEvents();
    } catch (error) {
      $("message").textContent = error.message;
      $("empty").textContent = "Could not load the history.";
    }
  }

  $("vehicle-picker").addEventListener("click", (e) => {
    const id = Number(e.target.closest("[data-vehicle]")?.dataset.vehicle);
    if (!id || id === state.vehicleId) return;
    state.vehicleId = id;
    history.replaceState(null, "", `?vehicle=${id}`);
    renderVehicles();
    loadHistory();
  });

  document.querySelectorAll("[data-kind]").forEach((chip) => chip.addEventListener("click", () => {
    state.kind = chip.dataset.kind;
    document.querySelectorAll("[data-kind]").forEach((c) => c.classList.toggle("is-on", c === chip));
    renderEvents();
  }));

  document.querySelectorAll("[data-range]").forEach((chip) => chip.addEventListener("click", () => {
    document.querySelectorAll("[data-range]").forEach((c) => c.classList.toggle("is-on", c === chip));
    if (chip.dataset.range === "all") {
      $("date-from").value = "";
      $("date-to").value = "";
    } else {
      const from = new Date();
      from.setDate(from.getDate() - Number(chip.dataset.range) + 1);
      $("date-from").value = isoDate(from);
      $("date-to").value = isoDate(new Date());
    }
    loadHistory();
  }));

  $("filter-form").addEventListener("submit", (e) => {
    e.preventDefault();
    if ($("date-from").value && $("date-to").value && $("date-to").value < $("date-from").value) {
      $("message").textContent = "The 'to' date must be on or after the 'from' date.";
      return;
    }
    document.querySelectorAll("[data-range]").forEach((c) => c.classList.remove("is-on"));
    loadHistory();
  });

  (async () => {
    try {
      await M4.start({ roles: ["driver"], active: "members/member_4/vehicle-history.html" });
      const data = await call("/api/v1/history/vehicles");
      state.vehicles = data.vehicles;
      if (!state.vehicles.length) {
        $("vehicle-picker").innerHTML = '<p class="empty">No vehicles yet. <a href="../member_1/vehicles.html">Register a vehicle</a> to start building its history.</p>';
        $("empty").textContent = "No vehicle selected.";
        return;
      }
      const wanted = Number(new URLSearchParams(location.search).get("vehicle"));
      state.vehicleId = state.vehicles.some((v) => v.id === wanted) ? wanted : state.vehicles[0].id;
      renderVehicles();
      await loadHistory();
    } catch (error) {
      $("message").textContent = error.message;
      $("empty").textContent = "Could not load.";
    }
  })();
})();
