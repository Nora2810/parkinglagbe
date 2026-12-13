/* Humaira (23201567) · Member 2: the green driver sidebar on driver pages that
   were built with a top bar instead (Pre-book, My Vehicles, Auto-assign and the
   two booking-result pages), so every driver page has the same left bar.
   The page's own "signed in" text and Log out button are moved into the bar,
   so the page's script keeps working with them. */

(() => {
  "use strict";

  // This file lives in frontend/members/member_2/, so the site root is two levels up.
  const ROOT = new URL("../../", document.currentScript.src);
  const NAV = [
    ["Dashboard", "driver.html"],
    ["Profile", "profile.html"],
    ["My Vehicles", "members/member_1/vehicles.html"],
    ["My Bookings", "members/member_3/my-bookings.html"],
    ["Pre-book a Slot", "members/member_1/prebook.html"],
    ["Live Availability", "members/member_3/availability.html"],
    ["Auto-assign Slot", "members/member_2/auto-assign.html"],
    ["Parking History", "members/member_4/vehicle-history.html"],
    ["Vouchers", "members/member_2/driver-vouchers.html"],
    ["Fines", "members/member_4/fines.html"],
    ["Payments", "members/member_4/payments.html"],
    ["Invoices", "members/member_1/invoices.html"], // Member 1 (Nora)'s part
    ["Reviews", "members/member_4/reviews.html"],
    ["Support", "members/member_4/support.html"],
  ];
  // Pages reached from another menu item light up that item.
  const SAME_AS = {
    "members/member_3/booking-conflict.html": "members/member_3/availability.html",
    "members/member_3/booking-resolved.html": "members/member_3/availability.html",
  };

  const here = location.pathname.replace(/\/+$/, "");
  const pathOf = (href) => new URL(href, ROOT).pathname;
  const current = Object.keys(SAME_AS).find((href) => pathOf(href) === here);
  const activePath = current ? pathOf(SAME_AS[current]) : here;

  const side = document.createElement("aside");
  side.className = "m2-side";
  side.setAttribute("aria-label", "Driver menu");

  const brand = document.createElement("a");
  brand.className = "m2-brand";
  brand.href = new URL("driver.html", ROOT).href;
  brand.innerHTML = '<span class="m2-mark" aria-hidden="true">P</span><span class="m2-name">ParkingLagbe?</span>';

  const nav = document.createElement("nav");
  nav.className = "m2-nav";
  nav.setAttribute("aria-label", "Driver navigation");
  NAV.forEach(([label, href]) => {
    const link = document.createElement("a");
    link.className = "m2-item";
    link.href = new URL(href, ROOT).href;
    link.textContent = label;
    // Marks the profile link, so core/api.js does not add its own "My profile" button.
    if (href === "profile.html") link.dataset.profileLink = "";
    if (pathOf(href) === activePath) {
      link.classList.add("is-active");
      link.setAttribute("aria-current", "page");
    }
    nav.append(link);
  });

  const foot = document.createElement("div");
  foot.className = "m2-foot";
  let userNode = document.getElementById("signed-in-user");
  let logout = document.getElementById("logout-button");
  const oldHeader = userNode?.closest("header");
  if (userNode && logout) {
    // Keep the page's own elements (its script fills the name and handles Log out).
    foot.append(userNode, logout);
  } else {
    userNode = document.createElement("p");
    userNode.id = "signed-in-user";
    userNode.textContent = "Checking account…";
    logout = document.createElement("button");
    logout.id = "logout-button";
    logout.type = "button";
    logout.textContent = "Log out";
    foot.append(userNode, logout);
    ParkingLagbeAPI.request("/api/v1/auth/me", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => { userNode.textContent = data ? `Signed in as ${data.user.full_name}` : ""; })
      .catch(() => { userNode.textContent = ""; });
    logout.addEventListener("click", async () => {
      await ParkingLagbeAPI.request("/api/v1/auth/logout", { method: "POST" }).catch(() => {});
      location.assign(new URL("auth.html?mode=login", ROOT).href);
    });
  }
  if (oldHeader) oldHeader.style.display = "none"; // the sidebar replaces the old top bar

  // core/api.js may already have put a "My profile" button by Log out: the menu has Profile.
  document.querySelectorAll("a[data-profile-link]").forEach((a) => {
    if (!a.closest(".m2-side") && !a.classList.contains("m2-item")) a.remove();
  });
  side.append(brand, nav, foot);
  document.body.prepend(side);
  document.body.classList.add("has-m2-side");
})();
