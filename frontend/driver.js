/* Driver panel: overview of the driver's vehicles and bookings, with the same
   sidebar layout as the host panel. */

(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
  // The API sends UTC times without a zone; mark them as UTC before showing local time.
  const toDate = (iso) => new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  const when = (iso) => toDate(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
  const VEHICLE_STATUS = { approved: "Approved", pending: "Waiting for approval", rejected: "Rejected" };
  let bookings = [];
  let filter = "all";

  async function getJson(path) {
    const response = await ParkingLagbeAPI.request(path, { cache: "no-store" });
    if (response.status === 401) {
      location.replace(`auth.html?mode=login&next=${encodeURIComponent(location.pathname)}`);
      throw new Error("Sign in to continue.");
    }
    if (!response.ok) throw new Error(`Request failed (${response.status})`);
    return response.json();
  }

  const isUpcoming = (b) => toDate(b.end_at) > new Date() && ["pending", "confirmed"].includes(b.status);

  function renderBookings() {
    const rows = bookings.filter((b) => filter === "all" || (filter === "upcoming") === isUpcoming(b));
    $("booking-rows").innerHTML = rows.map((b) => `
      <tr>
        <td class="code">#${esc(b.id)}</td>
        <td class="code">${esc(b.slot_code)}</td>
        <td>${esc(b.area_name)}</td>
        <td class="code">${esc(b.vehicle_plate || "—")}</td>
        <td class="when">${esc(when(b.start_at))}</td>
        <td class="when">${esc(when(b.end_at))}</td>
        <td><span class="tag s-${esc(b.status)}">${esc(b.status)}</span></td>
      </tr>`).join("");
    const empty = $("booking-empty");
    empty.hidden = rows.length > 0;
    empty.textContent = bookings.length
      ? `No ${filter} bookings.`
      : "No bookings yet. Use Pre-book, Live Availability or Auto-assign in the sidebar to book a slot.";
  }

  function renderVehicles(vehicles) {
    $("vehicle-rows").innerHTML = vehicles.map((v) => `
      <tr>
        <td class="code">${esc(v.plate)}</td>
        <td>${esc(v.vehicle_type)}</td>
        <td>${v.papers_submitted ? "Submitted" : "—"}</td>
        <td><span class="tag s-${esc(v.status)}">${esc(VEHICLE_STATUS[v.status] || v.status)}</span></td>
      </tr>`).join("");
    $("vehicle-empty").hidden = vehicles.length > 0;
    $("vehicle-empty").textContent = "No vehicles yet. Use “+ Register Vehicle” to add one with its papers.";
  }

  document.querySelectorAll(".chip[data-filter]").forEach((chip) => {
    chip.addEventListener("click", () => {
      filter = chip.dataset.filter;
      document.querySelectorAll(".chip[data-filter]").forEach((c) => c.classList.toggle("is-on", c === chip));
      renderBookings();
    });
  });

  $("logout-button").addEventListener("click", async () => {
    await ParkingLagbeAPI.request("/api/v1/auth/logout", { method: "POST" });
    location.assign("auth.html?mode=login");
  });

  async function start() {
    try {
      // Both requests at once: each is a round trip to the cloud database.
      const [{ profile }, mine] = await Promise.all([
        getJson("/api/v1/profile"),
        getJson("/api/v1/bookings/mine").catch(() => null),  // 403 for non-drivers
      ]);
      if (profile.role !== "driver") {
        location.replace("index.html");
        return;
      }
      $("signed-in-user").textContent = `Signed in as ${profile.full_name}`;
      const vehicles = profile.driver.vehicles;
      renderVehicles(vehicles);
      $("stat-vehicles").textContent = vehicles.length;
      $("stat-approved").textContent = vehicles.filter((v) => v.status === "approved").length;

      if (!mine) throw new Error("Could not load your bookings.");
      bookings = mine.bookings;
      $("stat-upcoming").textContent = bookings.filter(isUpcoming).length;
      renderBookings();
    } catch (error) {
      $("message").textContent = error instanceof TypeError
        ? "Cannot reach the server. Is the API running?" : error.message;
      ["booking-empty", "vehicle-empty"].forEach((id) => {
        if (!$(id).hidden && $(id).textContent.startsWith("Loading")) $(id).textContent = "Could not load.";
      });
    }
  }
  start();
})();
