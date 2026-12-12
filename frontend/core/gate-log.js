/* Nora (23201263) · Module 3 F1 – the gate-wise vehicle log, shared by the host's slot page
   and the attendant's "Gate History" page.

   GateLog.mount(root, load, initialRange) draws date filters, a summary and the log table.
   `load({ start, end })` must resolve to the JSON of GET .../history (see gates.py).
   Each row combines the recorded entry/exit times with the stay, the overstay minutes,
   the parking fee and the overstay fine. */

(() => {
  "use strict";

  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
  const toDate = (iso) => new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  const when = (iso) => (iso ? toDate(iso).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "");
  const mins = (m) => (m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`);
  const money = (v, currency = "BDT") => `${currency} ${Number(v || 0).toLocaleString("en-US", { maximumFractionDigits: 2 })}`;
  const pad = (n) => String(n).padStart(2, "0");
  const isoDay = (d = new Date()) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

  const PRESETS = [["today", "Today"], ["week", "Last 7 days"], ["month", "This month"], ["all", "All time"]];

  function presetRange(name) {
    const now = new Date();
    if (name === "today") return { start: isoDay(now), end: isoDay(now) };
    if (name === "week") return { start: isoDay(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 6)), end: isoDay(now) };
    if (name === "month") return { start: isoDay(new Date(now.getFullYear(), now.getMonth(), 1)), end: isoDay(now) };
    return { start: "", end: "" };
  }

  const FINE_LABEL = { pending: "Unpaid", paid: "Paid", waived: "Waived", expected: "Expected" };

  function summaryHtml(data) {
    const s = data.summary;
    const cur = data.currency;
    const card = (label, value, note = "", dark = false) =>
      `<div class="stat ${dark ? "is-dark" : ""}"><p>${esc(label)}</p><strong>${value}</strong><span>${esc(note)}</span></div>`;
    return `<div class="gl-stats">
      ${card("Entries logged", s.entries, "at this gate", true)}
      ${card("Exits logged", s.exits, "at this gate")}
      ${card("Overstays", s.overstays, s.parked_now ? `${s.parked_now} still inside` : "past the booking")}
      ${card("Parking fees", `<small>${esc(money(s.parking_total, cur))}</small>`, "booked + walk-in")}
      ${card("Overstay fines", `<small>${esc(money(s.fine_total, cur))}</small>`, `${money(data.fine_settings.per_hour, cur)}/hr after ${data.fine_settings.grace_minutes} min`)}
    </div>`;
  }

  function rowHtml(r, cur) {
    const over = r.overstay_minutes > 0
      ? `<span class="gl-late">${esc(mins(r.overstay_minutes))}</span>${r.overstaying ? `<small>still inside</small>` : r.within_grace ? `<small>within grace period</small>` : ""}`
      : `<span class="muted">${r.walk_in ? "n/a" : "On time"}</span>`;
    const fine = r.fine_amount > 0
      ? `${esc(money(r.fine_amount, cur))}<small class="gl-fine is-${esc(r.fine_status)}">${esc(FINE_LABEL[r.fine_status] || r.fine_status)}</small>`
      : `<span class="muted">—</span>`;
    return `<tr>
      <td class="code">${esc(r.vehicle_plate)}</td>
      <td class="code">${esc(r.slot_code)}<small>${esc(r.area)}</small></td>
      <td>${r.walk_in ? `<span class="tag s-walkin">Walk-in</span>` : `<span class="code">#${esc(r.booking_id)}</span>`}</td>
      <td><span class="gl-at at-${r.at_entry && r.at_exit ? "both" : r.at_entry ? "entry" : "exit"}">${esc(r.at_gate)}</span></td>
      <td class="when">${esc(when(r.entry_at))}<small>${esc([r.entry_gate, r.entry_by].filter(Boolean).join(" · "))}</small></td>
      <td class="when">${r.exit_at ? `${esc(when(r.exit_at))}<small>${esc([r.exit_gate, r.exit_by].filter(Boolean).join(" · "))}</small>` : `<span class="tag s-parked">Still parked</span>`}</td>
      <td class="num">${esc(mins(r.stay_minutes))}</td>
      <td>${over}</td>
      <td class="num">${esc(money(r.parking_fee, cur))}<small>${esc(r.fee_kind)}${r.fee_estimate ? " · so far" : ""}</small></td>
      <td class="num">${fine}</td>
      <td class="num"><strong>${esc(money(r.total, cur))}</strong></td>
    </tr>`;
  }

  function tableHtml(data) {
    const cur = data.currency;
    if (!data.rows.length) {
      return `<p class="empty">No vehicles were logged at this gate${data.range.start || data.range.end ? " in this date range" : " yet"}.</p>`;
    }
    return `<div class="table-wrap"><table class="gl-table">
      <thead><tr><th>Vehicle</th><th>Slot</th><th>Booking</th><th>At this gate</th><th>Entered</th><th>Left</th>
        <th>Stay</th><th>Overstay</th><th>Parking fee</th><th>Fine</th><th>Total</th></tr></thead>
      <tbody>${data.rows.map((r) => rowHtml(r, cur)).join("")}</tbody></table></div>
      ${data.truncated ? `<p class="muted gl-note">Showing the latest ${data.limit} vehicles. Narrow the dates to see older ones.</p>` : ""}
      <p class="muted gl-note">Fees: a pre-booked vehicle pays its booking amount; a walk-in pays the hourly rate for every started hour
        (“so far” while it is still inside). An overstay is charged by the host's fine rate after the grace period.</p>`;
  }

  function filtersHtml(state) {
    return `<div class="gl-filters">
      <div class="gl-dates">
        <label>From <input class="input" type="date" data-gl="start" value="${esc(state.start)}"></label>
        <label>To <input class="input" type="date" data-gl="end" value="${esc(state.end)}"></label>
        <button class="btn btn-primary btn-sm" type="button" data-gl="apply">Show</button>
      </div>
      <div class="gl-chips">${PRESETS.map(([k, label]) => `<button class="chip" type="button" data-gl-preset="${k}">${label}</button>`).join("")}</div>
      <p class="err" data-gl="error"></p>
    </div>`;
  }

  async function mount(root, load, initial = presetRange("all")) {
    const state = { start: initial.start || "", end: initial.end || "" };
    root.innerHTML = `${filtersHtml(state)}<div class="gl-result" aria-live="polite"></div>`;
    const result = root.querySelector(".gl-result");
    const field = (name) => root.querySelector(`[data-gl="${name}"]`);

    function markChips() {
      root.querySelectorAll("[data-gl-preset]").forEach((chip) => {
        const p = presetRange(chip.dataset.glPreset);
        chip.classList.toggle("is-on", p.start === state.start && p.end === state.end);
      });
    }

    let token = 0;
    async function refresh() {
      const mine = ++token;
      field("error").textContent = "";
      result.innerHTML = `<p class="muted">Loading the log…</p>`;
      markChips();
      try {
        const data = await load({ start: state.start, end: state.end });
        if (mine !== token) return;
        result.innerHTML = summaryHtml(data) + tableHtml(data);
      } catch (error) {
        if (mine !== token) return;
        result.innerHTML = "";
        field("error").textContent = error.message;
      }
    }

    function apply() {
      const start = field("start").value;
      const end = field("end").value;
      if (start && end && end < start) {
        field("error").textContent = "The end date is before the start date.";
        return;
      }
      state.start = start;
      state.end = end;
      refresh();
    }

    field("apply").addEventListener("click", apply);
    root.querySelectorAll("[data-gl-preset]").forEach((chip) => chip.addEventListener("click", () => {
      const p = presetRange(chip.dataset.glPreset);
      field("start").value = p.start;
      field("end").value = p.end;
      apply();
    }));
    refresh();
  }

  window.GateLog = { mount, presetRange, isoDay, esc, when, mins, money, summaryHtml, tableHtml };
})();
