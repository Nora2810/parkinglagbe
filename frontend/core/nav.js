/* Draws the sidebar menu so every page lists the same links in the same order.

   <nav class="nav" data-nav="driver" data-active="members/member_1/vehicles.html"></nav>

   data-nav     driver | admin       (host pages keep their own menu; see host-slots.html)
   data-active  the path of the current page from the frontend root */

(() => {
  "use strict";

  const MENUS = {
    driver: [
      ["Dashboard", "driver.html"], ["Profile", "profile.html"],
      ["My Vehicles", "members/member_1/vehicles.html"],
      ["My Bookings", "members/member_3/my-bookings.html"],
      ["Saved Presets", "members/member_3/booking-presets.html"],
      ["Pre-book a Slot", "members/member_1/prebook.html"],
      ["Live Availability", "members/member_3/availability.html"],
      ["Auto-assign Slot", "members/member_2/auto-assign.html"],
      ["Parking History", "members/member_4/vehicle-history.html"],
      ["Vouchers", "members/member_2/driver-vouchers.html"], // Member 2 (Humaira)'s part
      ["Fines", "members/member_4/fines.html"],
      ["Payments", "members/member_4/payments.html"],
      ["Invoices", "members/member_1/invoices.html"], // Member 1 (Nora)'s part
      ["Reviews", "members/member_4/reviews.html"],
      ["Support", "members/member_4/support.html"],
    ],
    admin: [
      ["Home", "index.html"], ["Profile", "profile.html"],
      ["Vehicle Approvals", "admin/vehicle-requests.html"], ["Users", "admin/users.html"],
      ["Support Tickets", "admin/support-tickets.html"], // Member 4 (Shishir)'s part
    ],
  };

  const script = document.currentScript;
  const root = new URL("../", script.src).href; // .../frontend/
  const esc = (v) => String(v).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

  document.querySelectorAll("nav[data-nav]").forEach((nav) => {
    const items = MENUS[nav.dataset.nav] || [];
    nav.innerHTML = items.map(([label, path]) => {
      const active = path === nav.dataset.active;
      const profile = path === "profile.html" ? " data-profile-link" : "";
      return `<a class="nav-item${active ? " is-active" : ""}" href="${root}${path}"${active ? ' aria-current="page"' : ""}${profile}>${esc(label)}</a>`;
    }).join("");
    const brand = document.querySelector(".sidebar .brand");
    if (brand && nav.dataset.nav === "driver") brand.href = `${root}driver.html`;
  });
})();
