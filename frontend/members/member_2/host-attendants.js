/* Host Attendants page (common workflow): the host creates attendant accounts,
   keeps their details, turns them on/off, sets new passwords and sees who
   recorded each vehicle entry and exit on their slots. */

(() => {
  "use strict";

  const API = "/api/v1/host/attendants";
  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
  const toDate = (iso) => new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  const when = (iso) => (iso ? toDate(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "");
  const form = $("form");
  const FIELDS = ["full_name", "phone", "password", "shift", "nid_no", "address", "gate_id"];
  let attendants = [];
  let gates = []; // the host's gates, for the "where this attendant works" choice
  let editing = null; // attendant being edited, or null when adding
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
      response = await ParkingLagbeAPI.request(`${API}${path}`, {
        cache: "no-store", headers: { "Content-Type": "application/json" }, ...options,
      });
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
    if (response.status === 204) return null;
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = data.detail;
      const error = new Error(typeof detail === "string" ? detail : "Please check the form.");
      error.fields = {};
      if (Array.isArray(detail)) {
        detail.forEach((d) => {
          const key = d.loc?.[d.loc.length - 1];
          error.fields[key === "new_password" ? "password" : key] = (d.msg || "Invalid value.").replace(/^Value error, /, "");
        });
      }
      throw error;
    }
    return data;
  }

  /* ------------------------------------------------------------ rendering */

  const KIND_NOTE = { both: "entry & exit", entry: "entry only", exit: "exit only" };

  // "Main Gate · Dhanmondi · entry & exit" (grouped by area in the dropdown).
  function gateOptions(selected) {
    if (!gates.length) return `<option value="">No gate yet</option>`;
    const byArea = {};
    gates.forEach((g) => (byArea[g.area] = byArea[g.area] || []).push(g));
    return `<option value="">No gate yet (cannot log vehicles)</option>` + Object.entries(byArea).map(([area, list]) =>
      `<optgroup label="${esc(area)}">${list.map((g) =>
        `<option value="${g.id}" ${Number(selected) === g.id ? "selected" : ""}>${esc(g.name)} · ${esc(KIND_NOTE[g.kind] || g.kind)}${g.is_active ? "" : " (off)"}</option>`).join("")}</optgroup>`).join("");
  }

  function render(data) {
    attendants = data.attendants;
    gates = data.gates || [];
    const on = attendants.filter((a) => a.is_active).length;
    $("stat-total").textContent = attendants.length;
    $("stat-total-note").textContent = attendants.length ? `${on} on · ${attendants.length - on} off` : "";
    $("stat-parked").textContent = data.parked_now;
    $("stat-in").textContent = attendants.reduce((n, a) => n + a.entries_today, 0);
    $("stat-out").textContent = attendants.reduce((n, a) => n + a.exits_today, 0);

    $("rows").innerHTML = attendants.map((a) => `
      <tr>
        <td class="name"><strong>${esc(a.full_name)}</strong><span class="small">Added ${esc(when(a.created_at))}</span></td>
        <td class="phone">${esc(a.phone)}</td>
        <td>${esc(a.shift || "—")}</td>
        <td>${a.gate_name
          ? `<strong>${esc(a.gate_name)}</strong><span class="small">${esc(a.gate_area)} · ${esc(KIND_NOTE[a.gate_kind] || a.gate_kind)}</span>`
          : `<span class="tag s-off">No gate</span>`}</td>
        <td class="code">${esc(a.nid_no || "—")}</td>
        <td>${esc(a.address || "—")}</td>
        <td><span class="tag ${a.is_active ? "s-on" : "s-off"}">${a.is_active ? "On" : "Off"}</span></td>
        <td class="num">${a.entries_today} in · ${a.exits_today} out</td>
        <td class="when">${a.last_activity ? esc(when(a.last_activity)) : `<span class="small">No activity yet</span>`}</td>
        <td class="actions">
          <button class="btn btn-sm" type="button" data-edit="${a.id}">Edit</button>
          <button class="btn btn-sm btn-danger" type="button" data-remove="${a.id}">Remove</button>
        </td>
      </tr>`).join("");
    $("empty").hidden = attendants.length > 0;
    $("empty").textContent = "No attendants yet. Use “+ Add Attendant” to create the first account.";

    $("activity-rows").innerHTML = data.activity.map((s) => `
      <tr>
        <td class="code">${esc(s.vehicle_plate)}</td>
        <td class="code">${esc(s.slot_code)}</td>
        <td>${esc(s.area)}</td>
        <td>${s.booking_id ? `<span class="code">#${esc(s.booking_id)}</span>` : `<span class="tag s-walkin">Walk-in</span>`}</td>
        <td>${esc(s.entry_gate ? (s.exit_gate && s.exit_gate !== s.entry_gate ? `${s.entry_gate} → ${s.exit_gate}` : s.entry_gate) : (s.exit_gate || "—"))}</td>
        <td class="when">${esc(when(s.entry_at))}</td>
        <td>${esc(s.entry_by || "—")}</td>
        <td class="when">${s.exit_at ? esc(when(s.exit_at)) : `<span class="tag s-parked">Still parked</span>`}</td>
        <td>${esc(s.exit_by || "—")}</td>
      </tr>`).join("");
    $("activity-empty").hidden = data.activity.length > 0;
    $("activity-empty").textContent = "No entries or exits recorded yet.";
  }

  async function load() {
    render(await api());
  }

  /* ------------------------------------------------------------ add / edit */

  function clearErrors() {
    form.querySelectorAll("[data-err]").forEach((n) => (n.textContent = ""));
    form.querySelectorAll(".input").forEach((n) => n.classList.remove("is-invalid"));
  }

  function showErrors(errors) {
    let first = null;
    for (const [field, text] of Object.entries(errors)) {
      const slot = form.querySelector(`[data-err="${field}"]`);
      if (!slot) continue;
      slot.textContent = text;
      $(field).classList.add("is-invalid");
      first = first || $(field);
    }
    first?.focus();
    return Boolean(first);
  }

  function openForm(attendant = null) {
    editing = attendant;
    clearErrors();
    form.reset();
    $("form-title").textContent = attendant ? `Edit ${attendant.full_name}` : "Add attendant";
    $("save").textContent = attendant ? "Save changes" : "Create account";
    $("password-label").textContent = attendant ? "NEW PASSWORD (LEAVE EMPTY TO KEEP)" : "PASSWORD";
    $("active-row").hidden = !attendant;
    $("gate_id").innerHTML = gateOptions(attendant ? attendant.gate_id : "");
    $("gate-note").textContent = gates.length
      ? "The attendant logs entries and exits at this gate, for the slots of its area only."
      : "You have no gates yet. Open a slot in Parking Slots and use “Check gate history” to add the first gate.";
    $("form-note").textContent = attendant
      ? "Setting a new password or turning the account off signs the attendant out right away."
      : "The attendant signs in with this phone number and password. Give them the password yourself; they cannot change their own details.";
    if (attendant) {
      $("full_name").value = attendant.full_name;
      $("phone").value = attendant.phone;
      $("shift").value = attendant.shift || "";
      $("nid_no").value = attendant.nid_no || "";
      $("address").value = attendant.address || "";
      $("is_active").checked = attendant.is_active;
    }
    form.hidden = false;
    form.scrollIntoView({ behavior: "smooth", block: "start" });
    $("full_name").focus();
  }

  function closeForm() {
    form.hidden = true;
    editing = null;
  }

  function collect() {
    const v = (id) => $(id).value.trim();
    const body = {
      full_name: v("full_name"), phone: v("phone"), shift: v("shift") || null,
      nid_no: v("nid_no").replace(/[\s-]/g, "") || null, address: v("address") || null,
      gate_id: v("gate_id") ? Number(v("gate_id")) : null,
    };
    const password = $("password").value;
    if (editing) {
      body.is_active = $("is_active").checked;
      body.new_password = password || null;
    } else {
      body.password = password;
    }
    const errors = {};
    if (body.full_name.length < 2) errors.full_name = "Enter the attendant's full name.";
    if (!/^(\+?880|0)1[3-9]\d{8}$/.test(body.phone.replace(/[\s()-]/g, ""))) {
      errors.phone = "Enter a Bangladeshi mobile number, e.g. 01712345678.";
    }
    if ((!editing || password) && password.length < 10) errors.password = "Password must be at least 10 characters.";
    if (body.nid_no && !/^(\d{10}|\d{13}|\d{17})$/.test(body.nid_no)) errors.nid_no = "NID number must be 10, 13 or 17 digits.";
    return { body, errors };
  }

  form.addEventListener("input", (e) => {
    if (!FIELDS.includes(e.target.id)) return;
    e.target.classList.remove("is-invalid");
    const slot = form.querySelector(`[data-err="${e.target.id}"]`);
    if (slot) slot.textContent = "";
  });

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearErrors();
    const { body, errors } = collect();
    if (showErrors(errors)) return;
    const save = $("save");
    save.disabled = true;
    try {
      const result = await api(editing ? `/${editing.id}` : "", {
        method: editing ? "PUT" : "POST", body: JSON.stringify(body),
      });
      toast(editing ? `${result.attendant.full_name}'s details were saved.`
        : `Account created for ${result.attendant.full_name}. They sign in with ${result.attendant.phone}.`);
      closeForm();
      await load();
    } catch (error) {
      if (!showErrors(error.fields || {})) {
        if (/phone/i.test(error.message)) showErrors({ phone: error.message });
        else toast(error.message, true);
      }
    } finally {
      save.disabled = false;
    }
  });

  $("add").addEventListener("click", () => openForm());
  $("cancel").addEventListener("click", closeForm);

  $("rows").addEventListener("click", async (e) => {
    const editId = e.target.closest("[data-edit]")?.dataset.edit;
    if (editId) { openForm(attendants.find((a) => a.id === Number(editId))); return; }
    const removeId = e.target.closest("[data-remove]")?.dataset.remove;
    if (!removeId) return;
    const attendant = attendants.find((a) => a.id === Number(removeId));
    if (!confirm(`Remove ${attendant.full_name}'s account? They will no longer be able to sign in. `
      + "The entries and exits they recorded stay in the log.")) return;
    try {
      await api(`/${attendant.id}`, { method: "DELETE" });
      if (editing?.id === attendant.id) closeForm();
      toast(`${attendant.full_name}'s account was removed.`);
      await load();
    } catch (error) {
      toast(error.message, true);
    }
  });

  $("logout-button").addEventListener("click", async () => {
    await ParkingLagbeAPI.request("/api/v1/auth/logout", { method: "POST" });
    location.assign("../../auth.html?mode=login");
  });

  async function start() {
    try {
      const [me] = await Promise.all([
        ParkingLagbeAPI.request("/api/v1/auth/me", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)),
        load(),
      ]);
      if (me) $("signed-in-user").textContent = `Signed in as ${me.user.full_name}`;
    } catch (error) {
      $("message").textContent = error.message;
    }
  }
  start();
})();
