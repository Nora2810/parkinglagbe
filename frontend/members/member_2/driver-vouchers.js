/* Humaira (23201567) · Member 2: discount vouchers drivers can use right now.
   The list comes from GET /api/v1/vouchers/available and refreshes every
   minute, so a voucher disappears once it ends or the host turns it off.
   Each voucher shows the exact slots it works at (slot ID, area, road,
   house/building, floor) in a dropdown; the Area filter narrows the list. */

(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
  const toDate = (iso) => new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  const when = (iso) => toDate(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const DAY = 24 * 3600 * 1000;

  // One area: just its name. More: a dropdown ("Dhanmondi +4") that opens the full list.
  function areasDropdown(areas) {
    if (areas.length <= 1) return `<span class="area-chip">${esc(areas[0] || "—")}</span>`;
    return `
      <details class="areas-dd">
        <summary>${esc(areas[0])} <span class="more">+${areas.length - 1}</span></summary>
        <ul>${areas.map((a) => `<li>${esc(a)}</li>`).join("")}</ul>
      </details>`;
  }

  function card(v) {
    const endsSoon = toDate(v.valid_until) - Date.now() < DAY;
    return `
      <article class="voucher-card" data-code="${esc(v.code)}">
        <div class="voucher-top">
          <p class="voucher-off">${esc(v.label)}</p>
          ${endsSoon ? '<span class="tag ends-soon">Ends soon</span>' : ""}
        </div>
        <div class="voucher-code">
          <strong>${esc(v.code)}</strong>
          <button class="btn btn-sm" type="button" data-copy="${esc(v.code)}">Copy</button>
        </div>
        <dl class="voucher-facts">
          <div><dt>Offered by</dt><dd>${esc(v.host_name)}</dd></div>
          <div class="fact-areas"><dt>Areas</dt><dd>${areasDropdown(v.areas)}</dd></div>
          <div><dt>Vehicles</dt><dd>${v.vehicle_types.length ? esc(v.vehicle_types.join(", ")) : "All types"}</dd></div>
          <div><dt>Valid until</dt><dd>${esc(when(v.valid_until))}</dd></div>
        </dl>
        <details class="places">
          <summary>
            <span class="places-head">${v.all_slots ? "Valid at all of this host’s slots" : "Valid only at these slots"}${filters().area ? ` in ${esc(filters().area)}` : ""}</span>
            <span class="places-count">${v.places.length === 1 ? esc(v.places[0].code) : `${v.places.length} slots`}</span>
          </summary>
          <ul>${v.places.map((p) => `
            <li>
              <span class="place-code">${esc(p.code)}</span>
              <span class="place-text"><strong>${esc(p.address)}</strong>
                <small>Floor ${esc(p.floor)} · ${esc(p.type)} slot</small></span>
            </li>`).join("")}</ul>
        </details>
      </article>`;
  }

  const filters = () => ({ area: $("area").value, vehicle_type: $("vtype").value });

  async function load() {
    let response;
    try {
      const params = new URLSearchParams(Object.entries(filters()).filter(([, v]) => v));
      response = await ParkingLagbeAPI.request(`/api/v1/vouchers/available${params.toString() ? `?${params}` : ""}`, { cache: "no-store" });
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
    // Area choices: every area that has a voucher (keep the current choice).
    const chosen = $("area").value;
    $("area").innerHTML = `<option value="">All areas</option>${data.areas.map((a) =>
      `<option ${a === chosen ? "selected" : ""}>${esc(a)}</option>`).join("")}`;
    if (chosen && !data.areas.includes(chosen)) $("area").insertAdjacentHTML("beforeend", `<option selected>${esc(chosen)}</option>`);
    // Keep open slot lists open across the one-minute refresh.
    const openOf = (sel) => new Set([...document.querySelectorAll(`${sel}[open]`)].map((d) => d.closest(".voucher-card").dataset.code));
    const open = { places: openOf(".places"), areas: openOf(".areas-dd") };
    $("vouchers").innerHTML = data.vouchers.map(card).join("");
    document.querySelectorAll(".voucher-card").forEach((c) => {
      if (open.places.has(c.dataset.code)) c.querySelector(".places").open = true;
      if (open.areas.has(c.dataset.code) && c.querySelector(".areas-dd")) c.querySelector(".areas-dd").open = true;
    });
    $("empty").hidden = data.vouchers.length > 0;
    $("empty").textContent = chosen || $("vtype").value
      ? "No vouchers for this area or vehicle right now. Try “All areas”."
      : "No vouchers are available right now. Check back later.";
    $("updated").textContent = `${data.vouchers.length} available${chosen ? ` in ${chosen}` : ""} · updated ${new Date().toLocaleTimeString([], { timeStyle: "short" })}`;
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

  // A click outside an open area list, or Esc, closes it.
  document.addEventListener("click", (e) => {
    document.querySelectorAll(".areas-dd[open]").forEach((d) => { if (!d.contains(e.target)) d.open = false; });
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") document.querySelectorAll(".areas-dd[open]").forEach((d) => { d.open = false; });
  });

  $("area").addEventListener("change", load);
  $("vtype").addEventListener("change", load);
  load();
  setInterval(load, 60 * 1000);
})();
