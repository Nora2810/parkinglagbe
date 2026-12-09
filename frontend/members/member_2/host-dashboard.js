/* Host Dashboard: slot counts, who is parked now, the next bookings and slots
   per area. Same sidebar as the Parking Slots page. */

(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
  // The API sends UTC times without a zone; mark them as UTC before showing local time.
  const toDate = (iso) => new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  const when = (iso) => toDate(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });

  async function getJson(path) {
    const response = await ParkingLagbeAPI.request(path, { cache: "no-store" });
    if (response.status === 401) {
      location.replace(`../../auth.html?mode=login&next=${encodeURIComponent(location.pathname)}`);
      throw new Error("Sign in to continue.");
    }
    if (response.status === 403) {
      location.replace("../../index.html");
      throw new Error("This page is for hosts.");
    }
    if (!response.ok) throw new Error(`Request failed (${response.status})`);
    return response.json();
  }

  function render({ summary, areas, next_bookings: bookings }) {
    $("stat-total").textContent = summary.total;
    $("stat-total-note").textContent = `${summary.active} active · ${summary.maintenance} in maintenance`;
    $("stat-occupied").textContent = summary.occupied_now;
    $("stat-occupied-note").textContent = summary.active
      ? `${Math.max(summary.active - summary.occupied_now, 0)} free right now` : "";
    $("stat-upcoming").textContent = summary.upcoming_bookings;
    $("stat-pending").textContent = summary.pending_bookings;

    $("booking-rows").innerHTML = bookings.map((b) => `
      <tr>
        <td class="code">#${esc(b.id)}</td>
        <td class="code">${esc(b.slot_code)}</td>
        <td>${esc(b.area)}</td>
        <td>${esc(b.slot_type)}</td>
        <td class="code">${esc(b.vehicle_plate)}</td>
        <td>${esc(b.driver_name || "—")}</td>
        <td class="when">${esc(when(b.start_at))}</td>
        <td class="when">${esc(when(b.end_at))}</td>
        <td><span class="tag s-${esc(b.status)}">${esc(b.status)}</span></td>
      </tr>`).join("");
    $("booking-empty").hidden = bookings.length > 0;
    $("booking-empty").textContent = "No upcoming bookings on your slots.";

    $("area-rows").innerHTML = areas.map((a) => `
      <tr>
        <td>${esc(a.area)}</td>
        <td class="num">${esc(a.slots)}</td>
        <td><span class="tag s-active">${esc(a.active)}</span></td>
        <td>${a.maintenance ? `<span class="tag s-maintenance">${esc(a.maintenance)}</span>` : "0"}</td>
        <td class="num">${esc(a.upcoming_bookings)}</td>
      </tr>`).join("");
    $("area-empty").hidden = areas.length > 0;
    $("area-empty").textContent = "No slots yet. Use “+ Add New Slot” to add your first one.";
  }

  $("logout-button").addEventListener("click", async () => {
    await ParkingLagbeAPI.request("/api/v1/auth/logout", { method: "POST" });
    location.assign("../../auth.html?mode=login");
  });

  async function start() {
    try {
      // Both requests at once: each is a round trip to the cloud database.
      // The dashboard route itself answers 403 to anyone who is not a host.
      const [{ user }, data] = await Promise.all([
        getJson("/api/v1/auth/me"), getJson("/api/v1/host/slots/dashboard"),
      ]);
      $("signed-in-user").textContent = `Signed in as ${user.full_name}`;
      render(data);
    } catch (error) {
      $("message").textContent = error instanceof TypeError
        ? "Cannot reach the server. Is the API running?" : error.message;
      ["booking-empty", "area-empty"].forEach((id) => { $(id).textContent = "Could not load."; });
    }
  }
  start();
})();
