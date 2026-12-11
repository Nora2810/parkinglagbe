/* Humaira (23201567) · Member 2: Host Analytics Dashboard & Parking Alerts.
   Peak hours, most-used slots and daily / weekly / monthly revenue for the
   chosen dates; live alerts (full areas, overstaying vehicles, slots in
   maintenance); and a map (Leaflet + OpenStreetMap) with one marker per
   parking area, located with the OpenStreetMap Nominatim API on the server. */

(() => {
  "use strict";

  const API = "/api/v1/host/analytics";
  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
  const pad = (n) => String(n).padStart(2, "0");
  const isoDate = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const money = (n) => `BDT ${Number(n || 0).toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
  const short = (n) => (n >= 1000 ? `${(n / 1000).toLocaleString(undefined, { maximumFractionDigits: 1 })}k` : `${Math.round(n)}`);
  const when = (iso) => new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const duration = (min) => (min < 60 ? `${min} min` : `${Math.floor(min / 60)} h ${min % 60} min`);
  const STATE = { ok: "Spaces free", almost_full: "Almost full", full: "Full", closed: "All in maintenance" };
  const COLOR = { ok: "#1f7a4d", almost_full: "#9a6212", full: "#c0392b", closed: "#66736b" };

  let analytics = null;
  let live = null;
  let group = "daily";
  let map = null;
  let markers = null;
  let fitted = false;
  let toastTimer = null;

  function toast(text, isError = false) {
    const el = $("toast");
    el.textContent = text;
    el.classList.toggle("is-error", isError);
    el.classList.add("is-visible");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("is-visible"), 3500);
  }

  async function api(path = "", options = {}) {
    let response;
    try {
      response = await ParkingLagbeAPI.request(`${API}${path}`, { cache: "no-store", ...options });
    } catch {
      throw new Error("Cannot reach the server. Is the API running?");
    }
    if (response.status === 401) {
      location.replace(`../../auth.html?mode=login&next=${encodeURIComponent(location.pathname)}`);
      throw new Error("Sign in to continue.");
    }
    if (response.status === 403) {
      location.replace("../../index.html");
      throw new Error("This page is for hosts.");
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const d = data.detail;
      throw new Error(typeof d === "string" ? d : Array.isArray(d) ? "Check the dates." : `Request failed (${response.status})`);
    }
    return data;
  }

  const rangeQuery = () => `?from=${$("from").value}&to=${$("to").value}`;

  /* ------------------------------------------------------------ date filter */

  function setRange(kind) {
    const today = new Date();
    let start = new Date(today);
    if (kind === "month") start = new Date(today.getFullYear(), today.getMonth(), 1);
    else start.setDate(today.getDate() - (Number(kind) - 1));
    $("from").value = isoDate(start);
    $("to").value = isoDate(today);
    markChip(kind);
  }
  function markChip(kind) {
    document.querySelectorAll(".chip").forEach((c) => c.classList.toggle("is-on", c.dataset.range === String(kind)));
  }
  document.querySelectorAll(".chip").forEach((chip) => chip.addEventListener("click", () => {
    setRange(chip.dataset.range);
    loadAll();
  }));
  ["from", "to"].forEach((id) => $(id).addEventListener("input", () => markChip(null)));
  $("filters").addEventListener("submit", (event) => {
    event.preventDefault();
    if ($("from").value > $("to").value) { $("message").textContent = "The From date must be on or before the To date."; return; }
    loadAll();
  });

  /* ---------------------------------------------------------------- charts */

  // Round the top of the y-axis up to a tidy number.
  function niceMax(value) {
    if (value <= 0) return 1;
    const power = 10 ** Math.floor(Math.log10(value));
    const step = [1, 2, 2.5, 5, 10].find((s) => s * power >= value) * power;
    return step;
  }

  const tip = $("tip");
  function showTip(event, html) {
    tip.innerHTML = html;
    tip.hidden = false;
    const r = event.currentTarget.getBoundingClientRect();
    const w = tip.offsetWidth;
    tip.style.left = `${Math.min(window.innerWidth - w - 8, Math.max(8, r.left + r.width / 2 - w / 2))}px`;
    tip.style.top = `${Math.max(8, r.top - tip.offsetHeight - 8)}px`;
  }
  const hideTip = () => { tip.hidden = true; };

  /* One-series bar chart: items = [{label, value, tip}], format(value) for the axis.
     Only the highest bar gets a direct value label; every bar has a tooltip. */
  function barChart(el, items, { format = short, labelEvery = 1, whole = false, emptyText = "No data for these dates." } = {}) {
    const max = Math.max(0, ...items.map((i) => i.value));
    if (!items.length || max === 0) {
      el.innerHTML = `<div class="empty-chart">${esc(emptyText)}</div>`;
      return;
    }
    const top = niceMax(max);
    // Counts (whole = true) only get whole-number lines: a top of 1 shows 0 and 1, not 0, 1, 1.
    const ticks = [0, top / 2, top].filter((t) => !whole || Number.isInteger(t));
    const peak = items.findIndex((i) => i.value === max);
    // The scale column is only as wide as its longest number, so the bars start near the left edge.
    const longest = Math.max(...ticks.map((t) => String(format(t)).length));
    el.style.gridTemplateColumns = `${Math.round(longest * 6.5 + 12)}px 1fr`;
    el.innerHTML = `
      <div class="y-axis" aria-hidden="true">${ticks.map((t) => `<span style="bottom:${(t / top) * 100}%">${esc(format(t))}</span>`).join("")}</div>
      <div class="plot">
        ${ticks.slice(1).map((t) => `<div class="grid" style="bottom:${(t / top) * 100}%"></div>`).join("")}
        <div class="bars">
          ${items.map((item, n) => {
            const h = (item.value / top) * 100;
            return `<button type="button" class="bar ${item.value ? "" : "is-zero"}" style="--h:${h}%"
              data-i="${n}" aria-label="${esc(item.label)}: ${esc(item.tip)}">
              <i style="height:${h}%"></i>${n === peak ? `<b>${esc(format(item.value))}</b>` : ""}</button>`;
          }).join("")}
        </div>
      </div>
      <div class="x-axis" aria-hidden="true">${items.map((item, n) =>
        `<span>${n % labelEvery === 0 ? esc(item.label) : ""}</span>`).join("")}</div>`;
    el.querySelectorAll(".bar").forEach((bar) => {
      const item = items[Number(bar.dataset.i)];
      const html = `<strong>${esc(item.tip)}</strong>${esc(item.label)}`;
      bar.addEventListener("mouseenter", (e) => showTip(e, html));
      bar.addEventListener("focus", (e) => showTip(e, html));
      bar.addEventListener("mouseleave", hideTip);
      bar.addEventListener("blur", hideTip);
    });
  }

  function renderRevenue() {
    if (!analytics) return;
    const rows = analytics.revenue[group] || [];
    const every = Math.max(1, Math.ceil(rows.length / (group === "daily" ? 10 : 8)));
    barChart($("revenue-chart"), rows.map((r) => ({ label: r.label, value: r.amount, tip: money(r.amount) })),
      { format: short, labelEvery: every, emptyText: "No payments received in these dates." });
    $("revenue-rows").innerHTML = rows.map((r) => `<tr><td>${esc(r.label)}</td><td>${esc(money(r.amount))}</td></tr>`).join("");
    document.querySelectorAll(".grp-btn").forEach((b) => {
      const on = b.dataset.group === group;
      b.classList.toggle("is-on", on);
      b.setAttribute("aria-pressed", String(on));
    });
  }
  document.querySelectorAll(".grp-btn").forEach((b) => b.addEventListener("click", () => {
    group = b.dataset.group;
    renderRevenue();
  }));

  function renderAnalytics() {
    const a = analytics;
    const r = a.revenue;
    $("stat-total").textContent = money(r.total);
    $("stat-total-note").textContent = `${r.payments} payment${r.payments === 1 ? "" : "s"} · ${a.range.days} day${a.range.days === 1 ? "" : "s"}`;
    $("stat-today").textContent = money(r.today);
    $("stat-week").textContent = money(r.this_week);
    $("stat-month").textContent = money(r.this_month);
    $("revenue-kinds").innerHTML = `Bookings <strong>${esc(money(r.by_kind.booking))}</strong> · Overstay fines <strong>${
      esc(money(r.by_kind.fine))}</strong> · Walk-in parking <strong>${esc(money(r.by_kind.walkin))}</strong>`;
    renderRevenue();

    barChart($("hours-chart"), a.peak_hours.map((h) => ({
      label: h.label.replace(" ", ""), value: h.count,
      tip: `${h.count} vehicle${h.count === 1 ? "" : "s"} parked`,
    })), { format: (v) => `${v}`, whole: true, labelEvery: 3, emptyText: "No parking in these dates yet." });
    $("hours-rows").innerHTML = a.peak_hours.map((h) => `<tr><td>${esc(h.label)}</td><td>${h.count}</td></tr>`).join("");
    $("busiest").textContent = a.busiest_hour
      ? `Busiest: ${a.busiest_hour.label}–${a.peak_hours[(a.busiest_hour.hour + 1) % 24].label}` : "";

    const u = a.usage;
    $("usage-note").textContent = `${u.stays} stay${u.stays === 1 ? "" : "s"} · ${u.hours} h in ${u.slots_used} slot${u.slots_used === 1 ? "" : "s"}`;
    $("slot-rows").innerHTML = a.top_slots.map((s) => `
      <tr>
        <td class="code">${esc(s.code)}</td>
        <td>${esc(s.area)} · Floor ${esc(s.floor)}${s.status === "maintenance" ? ' <span class="src-tag">(maintenance)</span>' : ""}</td>
        <td>${esc(s.type)}</td><td class="num">${s.uses}</td><td>${s.hours}</td><td>${esc(money(s.revenue))}</td>
      </tr>`).join("");
    $("slot-empty").hidden = a.top_slots.length > 0;
    $("slot-empty").textContent = "No slot was used in these dates.";
  }

  /* ----------------------------------------------------------------- alerts */

  function setCard(id, items, html, okText) {
    $(`count-${id}`).textContent = items.length;
    $(`alert-${id}`).classList.toggle("has-items", items.length > 0);
    $(`list-${id}`).innerHTML = items.length ? items.map(html).join("") : `<li class="ok">✓ ${esc(okText)}</li>`;
  }

  function renderAlerts() {
    const al = live.alerts;
    const full = [...al.full_areas, ...al.almost_full_areas];
    $("count-full").textContent = al.full_areas.length;
    $("alert-full").classList.toggle("has-items", al.full_areas.length > 0);
    $("list-full").innerHTML = full.length ? full.map((a) => `
      <li><strong>${esc(a.name)}</strong> ${a.status === "full"
        ? `— full, ${a.occupied} of ${a.active} slots taken`
        : `<span class="warn">— almost full</span>, ${a.vacant} of ${a.active} free`}
        ${a.maintenance ? `<small>${a.maintenance} more slot${a.maintenance === 1 ? "" : "s"} in maintenance</small>` : ""}</li>`).join("")
      : '<li class="ok">✓ Every area has free slots.</li>';

    setCard("overstay", al.overstays, (o) => `
      <li><span class="plate">${esc(o.vehicle_plate)}</span> · ${esc(o.slot_code)}, ${esc(o.area)}
        <span class="warn">${esc(duration(o.minutes_over))} over</span>
        <small>Booking ended ${esc(when(o.booking_end))}${o.driver_name ? ` · ${esc(o.driver_name)}` : ""}</small></li>`,
      "No vehicle is overstaying.");

    setCard("maintenance", al.maintenance, (s) => `
      <li><strong>${esc(s.code)}</strong> · ${esc(s.area)}, Floor ${esc(s.floor)} · ${esc(s.type)}
        ${s.since ? `<small>Since ${esc(when(s.since))}</small>` : ""}</li>`,
      "No slot is in maintenance.");

    $("alerts-updated").textContent = `Live · checked ${new Date(live.checked_at).toLocaleTimeString([], { timeStyle: "short" })}`;
  }

  /* -------------------------------------------------------------------- map */

  const SOURCE = { osm: "OpenStreetMap", host_pin: "Host’s pin", dhaka_list: "Dhaka list" };

  function popupHtml(a) {
    const src = a.location_source === "osm"
      ? `Located with OpenStreetMap${a.location_label ? `: ${esc(a.location_label)}` : ""}`
      : a.location_source === "host_pin" ? "Position picked on the map by the host"
      : "Approximate position (built-in Dhaka list)";
    return `<div class="popup">
      <h4>${esc(a.name)}</h4>
      <span class="state" style="background:${COLOR[a.status]}">${esc(STATE[a.status])}</span>
      <dl>
        <dt>Free now</dt><dd>${a.vacant} of ${a.active}</dd>
        <dt>Occupied</dt><dd>${a.occupied}</dd>
        <dt>Overstaying</dt><dd>${a.overstays}</dd>
        <dt>In maintenance</dt><dd>${a.maintenance}</dd>
        <dt>Revenue (chosen dates)</dt><dd>${esc(money(a.revenue))}</dd>
      </dl>
      <p class="src">${src}</p>
    </div>`;
  }

  function renderMap() {
    const located = live.areas.filter((a) => a.located);
    if (window.L && !map) {
      map = L.map("map", { scrollWheelZoom: false }).setView([23.7806, 90.407], 12);
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        maxZoom: 19,
        attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
      }).addTo(map);
      markers = L.layerGroup().addTo(map);
    }
    if (map) {
      markers.clearLayers();
      located.forEach((a) => {
        const icon = L.divIcon({
          className: `area-pin${a.overstays ? " has-overstay" : ""}`,
          html: `<span style="background:${COLOR[a.status]}">${a.status === "closed" ? "–" : a.vacant}</span>`,
          iconSize: [34, 34], iconAnchor: [17, 17], popupAnchor: [0, -16],
        });
        L.marker([a.latitude, a.longitude], {
          icon, title: `${a.name}: ${STATE[a.status]}, ${a.vacant} free`, alt: `${a.name}: ${STATE[a.status]}`,
          riseOnHover: true,
        }).bindPopup(popupHtml(a)).addTo(markers);
      });
      if (!fitted && located.length) {
        map.fitBounds(L.latLngBounds(located.map((a) => [a.latitude, a.longitude])).pad(0.25), { maxZoom: 14 });
        fitted = true;
      }
    } else {
      $("map").innerHTML = '<p class="empty">The map could not load (no internet?). The table below has the same figures.</p>';
    }

    const missing = live.areas.filter((a) => !a.located);
    $("unlocated").innerHTML = missing.length ? `<div class="unlocated">
      <p>Not on the map yet</p>
      <ul>${missing.map((a) => `<li><span>${esc(a.name)}</span>
        <button class="btn btn-sm" type="button" data-locate="${a.id}">Locate</button></li>`).join("")}</ul></div>` : "";

    $("area-rows").innerHTML = live.areas.map((a) => `
      <tr>
        <td><strong>${esc(a.name)}</strong><br><span class="src-tag">${esc(STATE[a.status])}</span></td>
        <td class="num">${a.vacant} of ${a.active}</td><td>${a.occupied}</td><td>${a.maintenance}</td>
        <td>${a.overstays}</td><td>${esc(money(a.revenue))}</td>
        <td class="src-tag">${a.located ? (SOURCE[a.location_source] || "Dhaka list")
          : "Not located"}</td>
      </tr>`).join("") || '<tr><td colspan="7" class="muted">No parking areas yet.</td></tr>';
  }

  $("unlocated").addEventListener("click", async (event) => {
    const button = event.target.closest("[data-locate]");
    if (!button) return;
    button.disabled = true;
    button.textContent = "Looking…";
    try {
      const found = await api(`/areas/${button.dataset.locate}/locate`, { method: "POST" });
      toast(`${found.name} found: ${found.label}`);
      fitted = false;
      await loadLive();
    } catch (error) {
      toast(error.message, true);
      button.disabled = false;
      button.textContent = "Locate";
    }
  });

  /* ---------------------------------------------------------------- loading */

  async function loadLive() {
    live = await api(`/live${rangeQuery()}`);
    renderAlerts();
    renderMap();
  }

  async function loadAll() {
    $("message").textContent = "";
    try {
      const [a] = await Promise.all([api(rangeQuery()), loadLive()]);
      analytics = a;
      renderAnalytics();
    } catch (error) {
      $("message").textContent = error.message;
    }
  }

  $("logout-button").addEventListener("click", async () => {
    await ParkingLagbeAPI.request("/api/v1/auth/logout", { method: "POST" });
    location.assign("../../auth.html?mode=login");
  });

  async function start() {
    setRange(30);
    ParkingLagbeAPI.request("/api/v1/auth/me", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((me) => { if (me) $("signed-in-user").textContent = `Signed in as ${me.user.full_name}`; })
      .catch(() => {});
    await loadAll();
    // Alerts and vacancy are live: refresh them every minute.
    setInterval(() => { loadLive().catch(() => {}); }, 60000);
  }
  start();
})();
