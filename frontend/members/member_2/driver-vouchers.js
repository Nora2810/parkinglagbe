/* Humaira (23201567) · Member 2: discount vouchers drivers can use right now.
   The list comes from GET /api/v1/vouchers/available and refreshes every
   minute, so a voucher disappears once it ends or the host turns it off. */

(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
  const toDate = (iso) => new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  const when = (iso) => toDate(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const DAY = 24 * 3600 * 1000;

  function card(v) {
    const endsSoon = toDate(v.valid_until) - Date.now() < DAY;
    return `
      <article class="voucher-card">
        <div class="voucher-top">
          <p class="voucher-off">${esc(v.label)}</p>
          ${endsSoon ? '<span class="tag ends-soon">Ends soon</span>' : ""}
        </div>
        <div class="voucher-code">
          <strong>${esc(v.code)}</strong>
          <button class="btn btn-sm" type="button" data-copy="${esc(v.code)}">Copy</button>
        </div>
        <dl class="voucher-facts">
          <div><dt>Vehicles</dt><dd>${v.vehicle_types.length ? esc(v.vehicle_types.join(", ")) : "All types"}</dd></div>
          <div><dt>Parking areas</dt><dd>${esc(v.areas.join(", "))}</dd></div>
          <div><dt>Valid until</dt><dd>${esc(when(v.valid_until))}</dd></div>
        </dl>
      </article>`;
  }

  async function load() {
    let response;
    try {
      response = await ParkingLagbeAPI.request("/api/v1/vouchers/available", { cache: "no-store" });
    } catch {
      $("message").textContent = "Cannot reach the server. Is the API running?";
      return;
    }
    if (response.status === 401) {
      location.replace(`../../auth.html?mode=login&next=${encodeURIComponent(location.pathname)}`);
      return;
    }
    if (response.status === 403) { location.replace("../../index.html"); return; }
    if (!response.ok) { $("message").textContent = "Could not load the vouchers."; return; }
    const data = await response.json();
    $("message").textContent = "";
    $("vouchers").innerHTML = data.vouchers.map(card).join("");
    $("empty").hidden = data.vouchers.length > 0;
    $("updated").textContent = `${data.vouchers.length} available · updated ${new Date().toLocaleTimeString([], { timeStyle: "short" })}`;
  }

  $("vouchers").addEventListener("click", async (e) => {
    const button = e.target.closest("[data-copy]");
    if (!button) return;
    try {
      await navigator.clipboard.writeText(button.dataset.copy);
      button.textContent = "Copied";
    } catch {
      button.textContent = "Copy failed";
    }
    setTimeout(() => { button.textContent = "Copy"; }, 1500);
  });

  load();
  setInterval(load, 60 * 1000);
})();
