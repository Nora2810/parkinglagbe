/* Humaira (23201567) · Member 2: discount voucher management (host).
   Create, edit, activate/deactivate and delete vouchers. Drivers use the code
   when pre-booking one of this host's slots; the server checks it. */

(() => {
  "use strict";

  const API = "/api/v1/host/vouchers";
  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
  const toDate = (iso) => new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  const when = (iso) => (iso ? toDate(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "");
  const money = (n, currency = "BDT") => `${currency} ${Number(n).toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
  const pad = (n) => String(n).padStart(2, "0");
  // ISO from the server -> value for <input type="datetime-local"> (the host's local time)
  const toLocalInput = (iso) => {
    const d = toDate(iso);
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  };
  const STATE = { active: "Active", inactive: "Inactive", scheduled: "Not started", expired: "Expired" };
  const FIELDS = ["code", "discount_type", "discount_value", "valid_from", "valid_until", "vehicle_types", "slot_ids"];
  const form = $("form");
  let vouchers = [];
  let types = [];
  let mySlots = []; // the host's own slots, to pick which ones a voucher covers
  let editing = null; // voucher being edited, or null when adding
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
          const text = (d.msg || "Invalid value.").replace(/^Value error, /, "");
          error.fields[FIELDS.includes(key) ? key : "valid_until"] = text;
        });
      }
      throw error;
    }
    return data;
  }

  /* ------------------------------------------------------------ rendering */

  function render(data) {
    vouchers = data.vouchers;
    types = data.types;
    const s = data.summary;
    $("stat-total").textContent = s.total;
    $("stat-total-note").textContent = s.total ? `${s.total - s.active} not active now` : "";
    $("stat-active").textContent = s.active;
    $("stat-used").textContent = s.times_used;
    $("stat-given").textContent = money(s.discount_given, data.currency);

    mySlots = data.my_slots || [];
    $("rows").innerHTML = vouchers.map((v) => `
      <tr>
        <td class="voucher-code">${esc(v.code)}</td>
        <td><strong>${esc(v.label)}</strong></td>
        <td class="small-cell">${typesText(v.vehicle_types)}</td>
        <td class="where">${whereText(v)}</td>
        <td class="when">${dateTime(v.valid_from)}</td>
        <td class="when">${dateTime(v.valid_until)}</td>
        <td><span class="tag v-${esc(v.state)}">${esc(STATE[v.state])}</span></td>
        <td class="num used">${v.times_used}${v.times_used ? `<span class="sub">${esc(money(v.discount_given, data.currency))} off</span>` : ""}</td>
        <td class="row-actions-cell">
          <details class="dd act-dd">
            <summary aria-label="Actions for ${esc(v.code)}">Actions</summary>
            <div class="act-menu" role="menu">
              <button type="button" role="menuitem" data-edit="${v.id}">Edit</button>
              <button type="button" role="menuitem" data-toggle="${v.id}">${v.is_active ? "Deactivate" : "Activate"}</button>
              <button type="button" role="menuitem" class="is-danger" data-delete="${v.id}">Delete</button>
            </div>
          </details>
        </td>
      </tr>`).join("");
    $("empty").hidden = vouchers.length > 0;
    $("empty").textContent = "No vouchers yet. Use “+ New Voucher” to create the first one.";

    if (!$("vehicle_types").children.length) {
      $("vehicle_types").innerHTML = types.map((t) => `
        <label><input type="checkbox" value="${esc(t)}"> ${esc(t)}</label>`).join("");
    }
  }

  // Under the vehicle boxes: say "All types" when none or every one is ticked.
  function typesHint() {
    const n = $("vehicle_types").querySelectorAll("input:checked").length;
    $("types-hint").textContent = !n ? "Leave all unticked to allow every vehicle type."
      : n === types.length ? "All types: drivers with any vehicle can use it." : "Only the ticked vehicle types can use it.";
  }
  $("vehicle_types").addEventListener("change", typesHint);

  // Every type ticked reads as "All types", like none ticked.
  const typesText = (list) => (!list.length || list.length === types.length ? "All types" : esc(list.join(", ")));
  // Date on one line, time under it.
  const dateTime = (iso) => {
    const d = toDate(iso);
    return `${esc(d.toLocaleDateString([], { dateStyle: "medium" }))}<span class="sub">${esc(d.toLocaleTimeString([], { timeStyle: "short" }))}</span>`;
  };

  // Where a voucher works: a dropdown ("All my slots (14)" / "3 slots") that opens the list of slots.
  function whereText(v) {
    if (!v.places.length) {
      return `<span class="warn-text">${v.all_slots ? "You have no slots yet" : "No matching slots"}</span>`;
    }
    const title = v.all_slots ? `All my slots (${v.places.length})`
      : v.places.length === 1 ? `Only ${v.places[0].code}` : `${v.places.length} chosen slots`;
    return `
      <details class="dd where-dd">
        <summary>${esc(title)}</summary>
        <ul>${v.places.map((p) => `
          <li><span class="where-slot">${esc(p.code)}</span>
            <span>${esc(p.address)}<small>Floor ${esc(p.floor)} · ${esc(p.type)}</small></span></li>`).join("")}</ul>
      </details>`;
  }
  // Only one dropdown (slot list or actions) open at a time; a click elsewhere,
  // Esc, or choosing an action closes it.
  document.addEventListener("click", (e) => {
    document.querySelectorAll(".dd[open]").forEach((d) => {
      if (!d.contains(e.target) || e.target.closest(".act-menu button")) d.open = false;
    });
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") document.querySelectorAll(".dd[open]").forEach((d) => { d.open = false; });
  });

  function drawSlotPicks(selected = []) {
    const box = $("slot_ids");
    box.innerHTML = mySlots.length
      ? mySlots.map((sl) => `
        <label class="slot-pick">
          <input type="checkbox" value="${sl.id}" ${selected.includes(sl.id) ? "checked" : ""}>
          <span><strong>${esc(sl.code)}</strong> · ${esc(sl.type)} · Floor ${esc(sl.floor)}${sl.status !== "active" ? ' <em>(maintenance)</em>' : ""}
            <small>${esc(sl.address)}</small></span>
        </label>`).join("")
      : '<p class="hint">You have no parking slots yet. Add slots under Parking Slots first.</p>';
  }

  function setScope(scope) {
    form.querySelector(`input[name="scope"][value="${scope}"]`).checked = true;
    $("slot_ids").hidden = scope !== "some";
    $("scope-hint").textContent = scope === "some"
      ? "Drivers can use it only at the slots you tick. They see the slot ID, area and building."
      : "Drivers can use it at every slot you have, now and later.";
  }
  form.addEventListener("change", (e) => {
    if (e.target.name === "scope") { setScope(e.target.value); $("slot_ids").classList.remove("is-invalid"); form.querySelector('[data-err="slot_ids"]').textContent = ""; }
  });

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
      $(field)?.classList.add("is-invalid");
      first = first || $(field);
    }
    if (first?.focus) first.focus();
    return Boolean(first);
  }

  function updateValueLabel() {
    const percent = $("discount_type").value === "percent";
    $("value-label").textContent = percent ? "DISCOUNT (%)" : "DISCOUNT (BDT)";
    $("discount_value").placeholder = percent ? "e.g. 10" : "e.g. 50";
  }

  function openForm(voucher = null) {
    editing = voucher;
    clearErrors();
    form.reset();
    $("form-title").textContent = voucher ? `Edit ${voucher.code}` : "New voucher";
    $("save").textContent = voucher ? "Save changes" : "Create voucher";
    const boxes = [...$("vehicle_types").querySelectorAll("input")];
    if (voucher) {
      $("code").value = voucher.code;
      $("discount_type").value = voucher.discount_type;
      $("discount_value").value = voucher.discount_value;
      $("valid_from").value = toLocalInput(voucher.valid_from);
      $("valid_until").value = toLocalInput(voucher.valid_until);
      boxes.forEach((b) => { b.checked = voucher.vehicle_types.includes(b.value); });
      drawSlotPicks(voucher.slot_ids);
      setScope(voucher.all_slots ? "all" : "some");
    } else {
      drawSlotPicks([]);
      setScope("all");
      const start = new Date();
      start.setSeconds(0, 0);
      const end = new Date(start.getTime() + 30 * 24 * 3600 * 1000);
      end.setHours(23, 59, 0, 0);
      $("valid_from").value = toLocalInput(start.toISOString());
      $("valid_until").value = toLocalInput(end.toISOString());
    }
    updateValueLabel();
    typesHint();
    form.hidden = false;
    form.scrollIntoView({ behavior: "smooth", block: "start" });
    $("code").focus();
  }

  function closeForm() {
    form.hidden = true;
    editing = null;
  }

  function collect() {
    const code = $("code").value.replace(/\s+/g, "").toUpperCase();
    const type = $("discount_type").value;
    const rawValue = $("discount_value").value.trim();
    const from = $("valid_from").value;
    const until = $("valid_until").value;
    const errors = {};
    if (!/^[A-Z0-9-]{3,20}$/.test(code) || !/[A-Z0-9]/.test(code)) errors.code = "Use 3-20 letters, digits or '-' (e.g. EID25).";
    const value = Number(rawValue);
    if (!/^\d+(\.\d{1,2})?$/.test(rawValue) || value <= 0) errors.discount_value = "Enter a number above 0 (up to 2 decimals).";
    else if (type === "percent" && value > 100) errors.discount_value = "A percentage can be at most 100.";
    else if (value > 100000) errors.discount_value = "That discount is too large.";
    if (!from) errors.valid_from = "Choose when the voucher starts.";
    if (!until) errors.valid_until = "Choose when the voucher ends.";
    else if (from && new Date(until) <= new Date(from)) errors.valid_until = "The voucher must end after it starts.";
    const some = form.querySelector('input[name="scope"]:checked').value === "some";
    const slotIds = some ? [...$("slot_ids").querySelectorAll("input:checked")].map((b) => Number(b.value)) : [];
    if (some && !slotIds.length) errors.slot_ids = "Tick at least one slot, or choose “All my slots”.";
    const body = {
      code, discount_type: type, discount_value: rawValue,
      valid_from: from ? new Date(from).toISOString() : null,
      valid_until: until ? new Date(until).toISOString() : null,
      vehicle_types: [...$("vehicle_types").querySelectorAll("input:checked")].map((b) => b.value),
      slot_ids: slotIds,
      // Drivers can use a voucher during its validity period; turning it off is in the Actions menu.
      is_active: editing ? editing.is_active : true,
    };
    return { body, errors };
  }

  $("discount_type").addEventListener("change", updateValueLabel);

  form.addEventListener("input", (e) => {
    const id = e.target.id;
    if (!FIELDS.includes(id)) return;
    e.target.classList.remove("is-invalid");
    const slot = form.querySelector(`[data-err="${id}"]`);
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
      toast(editing ? `Voucher ${result.voucher.code} was saved.` : `Voucher ${result.voucher.code} created (${result.voucher.label}).`);
      closeForm();
      await load();
    } catch (error) {
      if (!showErrors(error.fields || {})) {
        if (/code/i.test(error.message)) showErrors({ code: error.message });
        else toast(error.message, true);
      }
    } finally {
      save.disabled = false;
    }
  });

  $("add").addEventListener("click", () => openForm());
  $("cancel").addEventListener("click", closeForm);

  $("rows").addEventListener("click", async (e) => {
    const find = (attr) => {
      const id = e.target.closest(`[data-${attr}]`)?.dataset[attr];
      return id ? vouchers.find((v) => v.id === Number(id)) : null;
    };
    const toEdit = find("edit");
    if (toEdit) { openForm(toEdit); return; }
    const toToggle = find("toggle");
    const toDelete = find("delete");
    try {
      if (toToggle) {
        const { voucher } = await api(`/${toToggle.id}/status`, {
          method: "PATCH", body: JSON.stringify({ is_active: !toToggle.is_active }),
        });
        toast(`Voucher ${voucher.code} is now ${voucher.is_active ? "active" : "inactive"}.`);
        await load();
      } else if (toDelete) {
        if (!confirm(`Delete voucher ${toDelete.code}? Drivers will no longer be able to use it. `
          + "Bookings that already used it keep their discount.")) return;
        await api(`/${toDelete.id}`, { method: "DELETE" });
        if (editing?.id === toDelete.id) closeForm();
        toast(`Voucher ${toDelete.code} was deleted.`);
        await load();
      }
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
