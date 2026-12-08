/* System admin: directory of every driver, host, attendant and admin. */

(() => {
  "use strict";

  const { $, esc, when, api, fillPhoto, openPapers, requireAdmin } = Admin;
  const message = $("message");
  const ROLES = [["all", "All"], ["driver", "Drivers"], ["host", "Hosts"], ["attendant", "Attendants"], ["admin", "Admins"]];
  const state = { role: "all", q: "", users: [], counts: {}, selected: null };
  let searchTimer = null;

  function renderFilters() {
    const total = Object.values(state.counts).reduce((sum, n) => sum + n, 0);
    $("role-filter").innerHTML = ROLES.map(([value, label]) => {
      const count = value === "all" ? total : (state.counts[value] || 0);
      return `<button type="button" role="radio" data-role="${value}" aria-checked="${value === state.role}"
        class="${value === state.role ? "is-on" : ""}">${label}<span class="count">${count}</span></button>`;
    }).join("");
  }

  function renderRows() {
    $("empty").hidden = state.users.length > 0;
    $("user-rows").innerHTML = state.users.map((u) => `
      <tr class="user-row ${u.id === state.selected ? "is-on" : ""}" data-user="${u.id}" tabindex="0">
        <td><span class="user-name">${esc(u.full_name)}</span><br><span class="muted">${esc(u.email)}</span></td>
        <td><span class="pill">${esc(u.role)}</span>${u.is_active ? "" : ' <span class="pill is-rejected">inactive</span>'}</td>
        <td>${esc(u.phone)}</td>
        <td>${esc(u.nid_no || "—")}</td>
        <td>${u.role === "driver" ? `${u.approved_vehicles}${u.pending_vehicles ? ` <span class="muted">+${u.pending_vehicles} pending</span>` : ""}` : "—"}</td>
        <td>${esc(when(u.created_at))}</td>
      </tr>`).join("");
  }

  function fact(label, value) {
    return `<div><dt>${label}</dt><dd>${esc(value || "—")}</dd></div>`;
  }

  async function showProfilePhoto(userId) {
    const node = $("user-photo");
    try {
      const response = await ParkingLagbeAPI.request(`/api/v1/admin/users/${userId}/photo`, { cache: "no-store" });
      if (!response.ok) throw new Error();
      const img = document.createElement("img");
      img.className = "photo";
      img.alt = "Profile picture";
      img.style.cssText = node.style.cssText;
      img.src = URL.createObjectURL(await response.blob());
      node.replaceWith(img);
    } catch {
      node.textContent = "No photo";
    }
  }

  async function showUser(id) {
    state.selected = id;
    renderRows();
    $("detail").innerHTML = '<p class="muted">Loading…</p>';
    try {
      const { user } = await api(`/api/v1/admin/users/${id}`);
      const vehicles = user.vehicles.map((v) => `
        <li class="detail-vehicle">
          <div class="photo" data-photo="${v.has_documents ? v.id : ""}">${v.has_documents ? "…" : "No photo"}</div>
          <div class="facts">
            <span class="plate">${esc(v.plate)}</span>
            <span><span class="pill">${esc(v.vehicle_type)}</span> <span class="pill is-${esc(v.status)}">${esc(v.status)}</span></span>
            <span class="muted">Licence ${esc(v.license_no || "—")} · sent ${esc(when(v.submitted_at))}</span>
            ${v.review_note ? `<span class="muted">Reason: ${esc(v.review_note)}</span>` : ""}
            ${v.has_documents ? `<button class="btn btn-sm" type="button" data-papers="${v.id}" style="width:fit-content">Open papers</button>` : ""}
          </div>
        </li>`).join("");
      $("detail").innerHTML = `
        <div class="photo" id="user-photo" style="width:96px;height:96px;border-radius:50%;margin-bottom:10px">${user.has_photo ? "…" : "No photo"}</div>
        <h2>${esc(user.full_name)}</h2>
        <dl class="facts">
          ${fact("Role", user.role)}
          ${fact("Email", user.email)}
          ${fact("Phone", user.phone)}
          ${fact("NID no.", user.nid_no)}
          ${fact("Account", user.is_active ? "Active" : "Inactive")}
          ${fact("Joined", when(user.created_at))}
          ${fact("User ID", String(user.id))}
        </dl>
        ${user.role === "driver"
          ? `<h2 style="margin-top:18px">Vehicles</h2>${vehicles ? `<ul class="detail-vehicles">${vehicles}</ul>` : '<p class="muted">No vehicles yet.</p>'}`
          : ""}`;
      if (user.has_photo) showProfilePhoto(user.id);
      document.querySelectorAll("#detail [data-photo]").forEach((node) => {
        if (node.dataset.photo) fillPhoto(node, node.dataset.photo);
      });
    } catch (error) {
      $("detail").innerHTML = `<p class="message">${esc(error.message)}</p>`;
    }
  }

  async function load() {
    message.textContent = "";
    const params = new URLSearchParams({ role: state.role });
    if (state.q) params.set("q", state.q);
    const data = await api(`/api/v1/admin/users?${params}`);
    state.users = data.users;
    state.counts = data.counts;
    renderFilters();
    renderRows();
  }

  $("role-filter").addEventListener("click", (e) => {
    const button = e.target.closest("[data-role]");
    if (!button) return;
    state.role = button.dataset.role;
    load().catch((error) => { message.textContent = error.message; });
  });

  $("search").addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.q = e.target.value.trim();
      load().catch((error) => { message.textContent = error.message; });
    }, 250);
  });

  $("user-rows").addEventListener("click", (e) => {
    const row = e.target.closest("[data-user]");
    if (row) showUser(Number(row.dataset.user));
  });
  $("user-rows").addEventListener("keydown", (e) => {
    const row = e.target.closest("[data-user]");
    if (row && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); showUser(Number(row.dataset.user)); }
  });

  $("detail").addEventListener("click", async (e) => {
    const id = e.target.closest("[data-papers]")?.dataset.papers;
    if (!id) return;
    try { await openPapers(id); } catch (error) { message.textContent = error.message; }
  });

  async function start() {
    if (!(await requireAdmin(message))) return;
    try { await load(); } catch (error) { message.textContent = error.message; }
  }
  start();
})();
