/* Profile page: every role sees and edits their details; drivers also see their
   licence, papers and vehicles, hosts the slots they added. */

(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
  const when = (iso) => (iso ? new Date(iso).toLocaleDateString([], { dateStyle: "medium" }) : "");
  const message = $("message");
  const form = $("details-form");
  const ROLE_LABEL = { driver: "Driver", host: "Host", attendant: "Attendant", admin: "System admin" };
  let profile = null;
  let photoUrl = null;

  function say(text, ok = false) {
    message.textContent = text;
    message.classList.toggle("is-success", ok);
  }

  async function request(path, options = {}) {
    let response;
    try {
      response = await ParkingLagbeAPI.request(path, { cache: "no-store", ...options });
    } catch {
      throw new Error("Cannot reach the server. Is the API running?");
    }
    if (response.status === 401) {
      location.assign(`auth.html?mode=login&next=${encodeURIComponent(location.pathname)}`);
      throw new Error("Sign in to continue.");
    }
    if (response.status === 204) return null;
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = data.detail;
      const error = new Error(Array.isArray(detail)
        ? detail.map((d) => (d.msg || "Invalid value").replace(/^Value error, /, "")).join(" ")
        : (typeof detail === "string" ? detail : `Request failed (${response.status})`));
      error.fields = Array.isArray(detail) ? detail.map((d) => d.loc?.[d.loc.length - 1]) : [];
      throw error;
    }
    return data;
  }

  /* ------------------------------------------------------------ rendering */

  const initials = (name) => name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join("");

  async function renderPhoto() {
    const avatar = $("avatar");
    if (photoUrl) { URL.revokeObjectURL(photoUrl); photoUrl = null; }
    if (profile.has_photo) {
      try {
        const response = await ParkingLagbeAPI.request("/api/v1/profile/photo", { cache: "no-store" });
        if (response.ok) {
          photoUrl = URL.createObjectURL(await response.blob());
          avatar.innerHTML = `<img src="${photoUrl}" alt="${esc(profile.full_name)}">`;
        }
      } catch { /* fall back to initials */ }
    }
    if (!photoUrl) avatar.textContent = initials(profile.full_name);
    $("photo-label").textContent = profile.has_photo ? "Change photo" : "Upload photo";
    $("photo-remove").hidden = !profile.has_photo;
  }

  function fact(label, value, hint = "") {
    return `<div><dt>${label}</dt><dd>${value ? esc(value) : `<span class="empty-value">${esc(hint || "Not added yet")}</span>`}</dd></div>`;
  }

  function renderDetails() {
    const att = profile.attendant;
    // Attendants see their details but only their host can change them.
    $("edit").hidden = Boolean(att);
    $("readonly-note").hidden = !att;
    document.querySelector(".photo-actions").hidden = Boolean(att);
    if (att) {
      $("details-view").innerHTML = [
        fact("Full name", profile.full_name),
        fact("Phone number (sign-in)", profile.phone),
        fact("NID number", att.nid_no, "Not given"),
        fact("Address", att.address, "Not given"),
        fact("Shift", att.shift, "Not set"),
        fact("Works for", att.host_name ? `${att.host_name}${att.host_phone ? ` · ${att.host_phone}` : ""}` : ""),
        fact("User ID", String(profile.id)),
      ].join("");
      return;
    }
    $("details-view").innerHTML = [
      fact("Full name", profile.full_name),
      fact("Phone number", profile.phone),
      fact("NID number", profile.nid_no, "Not added yet — press Edit to add it"),
      fact("Email", profile.email),
      fact("User ID", String(profile.id)),
    ].join("");
  }

  function renderDriver() {
    const driver = profile.driver;
    $("driver-panel").hidden = !driver;
    if (!driver) return;
    const papers = driver.papers.vehicles_with_papers
      ? `Submitted for ${driver.papers.vehicles_with_papers} vehicle${driver.papers.vehicles_with_papers === 1 ? "" : "s"} (last on ${when(driver.papers.last_submitted_at)})`
      : "";
    $("driver-facts").innerHTML = [
      fact("Licence no.", driver.license_no, "Filled in when you register a vehicle"),
      fact("Papers", papers, "Filled in when you register a vehicle"),
    ].join("");
    $("vehicle-empty").hidden = driver.vehicles.length > 0;
    const STATUS = { approved: "Approved", pending: "Waiting for approval", rejected: "Rejected" };
    $("vehicle-list").innerHTML = driver.vehicles.map((v) => `
      <li>
        <span class="plate">${esc(v.plate)}</span>
        <span class="tags"><span class="pill">${esc(v.vehicle_type)}</span>
          <span class="pill is-${esc(v.status)}">${esc(STATUS[v.status] || v.status)}</span></span>
      </li>`).join("");
  }

  // Fill a filter <select> with the values present in the host's slots, keeping the choice.
  function fillOptions(select, values, allLabel) {
    const chosen = select.value;
    select.innerHTML = `<option value="">${allLabel}</option>`
      + values.map((v) => `<option value="${esc(v)}">${esc(v)}</option>`).join("");
    select.value = values.includes(chosen) ? chosen : "";
  }

  function renderHost() {
    const host = profile.host;
    $("host-panel").hidden = !host;
    if (!host) return;
    const slots = host.slots;
    const byText = (a, b) => a.localeCompare(b, undefined, { numeric: true });
    fillOptions($("slot-area"), [...new Set(slots.map((s) => s.area))].sort(byText), "All Areas");
    fillOptions($("slot-floor"), [...new Set(slots.map((s) => s.floor))].sort(byText), "All Floors");
    $("slot-filters").hidden = slots.length === 0;
    renderSlotRows();
  }

  function renderSlotRows() {
    const slots = profile.host.slots;
    const q = $("slot-search").value.trim().toLowerCase();
    const area = $("slot-area").value;
    const floor = $("slot-floor").value;
    const type = $("slot-type").value;
    const status = $("slot-status").value;
    const rows = slots.filter((s) => (!q || s.code.toLowerCase().includes(q))
      && (!area || s.area === area) && (!floor || s.floor === floor)
      && (!type || s.slot_type === type) && (!status || s.status === status));
    $("slot-rows").innerHTML = rows.map((s) => `
      <tr>
        <td class="code">${esc(s.code)}</td>
        <td>${esc(s.area)}</td>
        <td>${esc(s.road_no || "—")}</td>
        <td>${esc(s.building_name || "—")}</td>
        <td>${esc(s.floor)}</td>
        <td>${esc(s.slot_type)}</td>
        <td class="rate">${s.hourly_rate == null ? `<span class="empty-value">Not set</span>`
          : `BDT ${esc(Number(s.hourly_rate).toLocaleString("en-US", { maximumFractionDigits: 2 }))}/hr`}</td>
        <td><span class="pill is-${esc(s.status)}">${esc(s.status)}</span></td>
      </tr>`).join("");
    const empty = $("slot-empty");
    empty.hidden = rows.length > 0;
    empty.textContent = slots.length
      ? "No slots match these filters."
      : "No slots yet. Add them from Parking Slots in the sidebar.";
  }

  ["slot-search", "slot-area", "slot-floor", "slot-type", "slot-status"].forEach((id) => {
    $(id).addEventListener(id === "slot-search" ? "input" : "change", () => renderSlotRows());
  });

  /* Sidebar: the same items as each role's dashboard, with Profile highlighted.
     [label, href] — no href means "coming soon" (shown greyed out). */
  const PROFILE = ["Profile", "profile.html"];
  const SIDEBAR = {
    host: {
      panel: "Host Panel", home: "members/member_2/host-dashboard.html",
      items: [["Dashboard", "members/member_2/host-dashboard.html"], PROFILE,
        ["Parking Slots", "members/member_2/host-slots.html"],
        ["Attendants", "members/member_2/host-attendants.html"],
        ["Rates & Fines", "members/member_4/fines.html"], ["Reviews", "members/member_4/reviews.html"],
        ["Support", "members/member_4/support.html"],
        ["Vouchers", "members/member_2/host-vouchers.html"],
        ["Analytics", "members/member_2/host-analytics.html"]], // Vouchers and Analytics links: Member 2 (Humaira)'s part
    },
    driver: {
      panel: "Driver Panel", home: "driver.html",
      items: [["Dashboard", "driver.html"], PROFILE,
        ["My Vehicles", "members/member_1/vehicles.html"],
        ["My Bookings", "members/member_3/my-bookings.html"], // Member 2 (Humaira): same menu as every driver page
        ["Pre-book a Slot", "members/member_1/prebook.html"],
        ["Live Availability", "members/member_3/availability.html"],
        ["Auto-assign Slot", "members/member_2/auto-assign.html"],
        ["Parking History", "members/member_4/vehicle-history.html"],
        ["Vouchers", "members/member_2/driver-vouchers.html"], // Member 2 (Humaira)'s part
        ["Fines", "members/member_4/fines.html"], ["Payments", "members/member_4/payments.html"],
        ["Invoices", "members/member_1/invoices.html"], // Member 1 (Nora)'s part
        ["Reviews", "members/member_4/reviews.html"], ["Support", "members/member_4/support.html"]],
    },
    attendant: {
      panel: "Attendant Panel", home: "attendant.html",
      items: [["Dashboard", "attendant.html#dashboard"], PROFILE,
        ["Entry & Exit", "attendant.html#entry-exit"], ["Parked Now", "attendant.html#parked"],
        ["Expected Arrivals", "attendant.html#arrivals"], ["Recently Left", "attendant.html#recent"]],
    },
    admin: {
      panel: "System Admin", home: "index.html",
      items: [["Home", "index.html"], PROFILE,
        ["Vehicle Approvals", "admin/vehicle-requests.html"], ["Users", "admin/users.html"],
        ["Support Tickets", "members/member_4/support.html"]],
    },
  };

  function renderSidebar() {
    const side = SIDEBAR[profile.role] || { panel: "My Profile", home: "index.html", items: [["Home", "index.html"], PROFILE] };
    $("panel-name").textContent = side.panel;
    $("brand-link").href = side.home;
    $("side-nav").innerHTML = side.items.map(([label, href]) => {
      if (href === "profile.html") {
        return `<a class="nav-item is-active" href="profile.html" aria-current="page" data-profile-link>${esc(label)}</a>`;
      }
      return href
        ? `<a class="nav-item" href="${esc(href)}">${esc(label)}</a>`
        : `<a class="nav-item is-disabled" aria-disabled="true">${esc(label)}</a>`;
    }).join("");
  }

  function render() {
    $("layout").hidden = false;
    renderSidebar();
    $("signed-in-user").textContent = `Signed in as ${profile.full_name}`;
    $("card-name").textContent = profile.full_name;
    $("card-role").textContent = ROLE_LABEL[profile.role] || profile.role;
    $("card-email").textContent = profile.email || "";
    $("card-joined").textContent = profile.created_at ? `Member since ${when(profile.created_at)}` : "";
    renderDetails();
    renderDriver();
    renderHost();
    renderPhoto();
  }

  /* ------------------------------------------------------------ editing */

  function setEditing(on) {
    form.hidden = !on;
    $("details-view").hidden = on;
    $("edit").hidden = on;
    if (on) {
      $("full-name").value = profile.full_name;
      $("phone").value = profile.phone;
      $("nid").value = profile.nid_no || "";
      form.querySelectorAll("input").forEach((input) => input.removeAttribute("aria-invalid"));
      $("full-name").focus();
    }
  }
  $("edit").addEventListener("click", () => { say(""); setEditing(true); });
  $("cancel").addEventListener("click", () => { say(""); setEditing(false); });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    say("");
    const body = {
      full_name: $("full-name").value.trim(),
      phone: $("phone").value.trim(),
      nid_no: $("nid").value.replace(/[\s-]/g, "") || null,
    };
    const problems = [];
    if (body.full_name.length < 2) problems.push(["full-name", "Enter your full name."]);
    if (body.phone.replace(/\D/g, "").length < 7) problems.push(["phone", "Enter a valid phone number."]);
    if (body.nid_no && !/^(\d{10}|\d{13}|\d{17})$/.test(body.nid_no)) problems.push(["nid", "NID number must be 10, 13 or 17 digits."]);
    form.querySelectorAll("input").forEach((input) => input.removeAttribute("aria-invalid"));
    if (problems.length) {
      problems.forEach(([id]) => $(id).setAttribute("aria-invalid", "true"));
      $(problems[0][0]).focus();
      say(problems.map((p) => p[1]).join(" "));
      return;
    }
    const button = $("save");
    button.disabled = true;
    try {
      profile = (await request("/api/v1/profile", {
        method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      })).profile;
      setEditing(false);
      render();
      say("Your details were saved.", true);
    } catch (error) {
      const map = { full_name: "full-name", phone: "phone", nid_no: "nid" };
      (error.fields || []).forEach((f) => map[f] && $(map[f]).setAttribute("aria-invalid", "true"));
      say(error.message);
    } finally {
      button.disabled = false;
    }
  });

  /* ------------------------------------------------------------ photo */

  $("photo-input").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    say("");
    if (file.size > 5 * 1024 * 1024) { say("The picture must be 5 MB or smaller."); return; }
    const data = new FormData();
    data.append("photo", file);
    $("photo-label").textContent = "Uploading…";
    try {
      await request("/api/v1/profile/photo", { method: "POST", body: data });
      profile.has_photo = true;
      await renderPhoto();
      say("Profile picture updated.", true);
    } catch (error) {
      say(error.message);
      $("photo-label").textContent = profile.has_photo ? "Change photo" : "Upload photo";
    }
  });

  $("photo-remove").addEventListener("click", async () => {
    if (!window.confirm("Remove your profile picture?")) return;
    say("");
    try {
      await request("/api/v1/profile/photo", { method: "DELETE" });
      profile.has_photo = false;
      await renderPhoto();
      say("Profile picture removed.", true);
    } catch (error) {
      say(error.message);
    }
  });

  $("logout-button").addEventListener("click", async () => {
    await ParkingLagbeAPI.request("/api/v1/auth/logout", { method: "POST" });
    location.assign("auth.html?mode=login");
  });

  async function start() {
    try {
      profile = (await request("/api/v1/profile")).profile;
      render();
    } catch (error) {
      say(error.message);
    }
  }
  start();
})();
