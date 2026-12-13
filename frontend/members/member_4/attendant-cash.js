/* Member 4 (Module 4 F4): walk-in cash at entry and remaining payment at exit.
   Adds a "Cash at exit" panel to the attendant's Entry & Exit page, using the
   page's own styles. Lists vehicles that left in the last 24 hours and still
   owe a walk-in balance or an overstay fine, with a "Cash received" button. */
(() => {
  "use strict";
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
  const toDate = (iso) => new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  const time = (iso) => toDate(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const money = (n) => `BDT ${Number(n).toLocaleString(undefined, { maximumFractionDigits: 2 })}`;

  const view = document.querySelector('[data-view="entry-exit"]');
  if (!view) return;
  const panel = document.createElement("section");
  panel.className = "panel entry-panel";
  panel.innerHTML = `
    <h2>Cash at exit</h2>
    <p class="muted small">Vehicles that left in the last 24 hours and still owe money (remaining walk-in balance or overstay fine).
      Take the cash, then press <strong>Cash received</strong>.</p>
    <div class="table-wrap">
      <table>
        <thead><tr><th>Vehicle</th><th>Slot ID</th><th>Left</th><th>Walk-in balance</th><th>Fine</th><th>Total</th><th></th></tr></thead>
        <tbody id="m4-cash-rows"></tbody>
      </table>
      <p class="empty" id="m4-cash-empty">Loading…</p>
    </div>
    <p class="err" id="m4-cash-error" role="alert"></p>`;
  view.append(panel);
  const rows = panel.querySelector("#m4-cash-rows");
  const empty = panel.querySelector("#m4-cash-empty");
  const error = panel.querySelector("#m4-cash-error");

  async function request(path, options = {}) {
    const response = await ParkingLagbeAPI.request(path, { cache: "no-store", ...options });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : `Request failed (${response.status})`);
    return body;
  }

  async function load() {
    try {
      const { dues } = await request("/api/v1/payments/attendant/dues");
      rows.innerHTML = dues.map((d) => `
        <tr>
          <td class="code">${esc(d.vehicle_plate)}${d.walk_in ? ' <span class="muted small">walk-in</span>' : ""}</td>
          <td class="code">${esc(d.slot_code)}</td>
          <td class="when">${esc(time(d.exit_at))}</td>
          <td>${d.walkin_fee ? esc(money(d.walkin_fee)) : "—"}</td>
          <td>${d.fine ? esc(money(d.fine)) : "—"}</td>
          <td><strong>${esc(money(d.total))}</strong></td>
          <td><button class="btn btn-sm btn-primary" type="button" data-cash="${d.session_id}">Cash received</button></td>
        </tr>`).join("");
      empty.hidden = dues.length > 0;
      empty.textContent = "Nobody owes cash right now.";
      error.textContent = "";
    } catch (e) {
      empty.textContent = "Could not load cash dues.";
      error.textContent = e.message;
    }
  }

  rows.addEventListener("click", async (e) => {
    const button = e.target.closest("[data-cash]");
    if (!button) return;
    button.disabled = true;
    try {
      const r = await request(`/api/v1/payments/attendant/cash/${button.dataset.cash}`, { method: "POST" });
      const toast = document.getElementById("toast");
      if (toast) {
        toast.textContent = `Cash ${money(r.received)} recorded for ${r.vehicle_plate}.`;
        toast.classList.add("is-visible");
        setTimeout(() => toast.classList.remove("is-visible"), 4000);
      }
      await load();
    } catch (err) {
      error.textContent = err.message;
      button.disabled = false;
    }
  });

  // Refresh when the page redraws its parked list (after every entry/exit), and every 20 seconds.
  const parkedRows = document.getElementById("parked-rows");
  let pending = null;
  if (parkedRows) {
    new MutationObserver(() => {
      clearTimeout(pending);
      pending = setTimeout(load, 400);
    }).observe(parkedRows, { childList: true });
  }
  setInterval(load, 20000);
  load();
})();
