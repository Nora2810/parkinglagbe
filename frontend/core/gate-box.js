/* Common (Module 3 F1, Nora): the gate box under a slot on the host's Parking
   Slots page. "Check gate history" lists the gates the host added for the slot's
   area (add, edit, delete); clicking a gate shows the vehicles its attendants
   logged, with fee and overstay (GateLog from gate-log.js).
   Moved out of members/member_2/host-slots.js, which calls:
       GateBox.mount(box, slot, openNow, { toast })
   slot needs: area, area_id. Needs core/api.js and core/gate-log.js loaded first. */

(() => {
  "use strict";

  // This file lives in frontend/core/, so the site root is one level up.
  const ROOT = new URL("../", document.currentScript.src);
  const esc = (v) =>
    String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  // A FastAPI validation error list becomes one readable sentence.
  const formatDetail = (d) => (Array.isArray(d)
    ? d.map((item) => (item.msg || "Invalid value").replace(/^Value error, /, "")).join(" ")
    : d);
  let toast = (message) => window.alert(message);  // the page passes its own toast

  // Under a slot: "Check gate history" lists the gates the host added for the slot's area;
  // clicking a gate shows the vehicles its attendants logged, with fee and overstay.
  const GATES = "/api/v1/host/gates";
  const KINDS = { both: "Entry & exit", entry: "Entry only", exit: "Exit only" };

  async function gateApi(path = "", options = {}) {
    let response;
    try {
      response = await ParkingLagbeAPI.request(`${GATES}${path}`, {
        headers: { "Content-Type": "application/json" }, cache: "no-store", ...options,
      });
    } catch {
      throw new Error("Cannot reach the server. Is the API running?");
    }
    if (response.status === 401) {
      location.assign(`${ROOT}auth.html?mode=login&next=${encodeURIComponent(location.pathname)}`);
      throw new Error("Sign in to continue.");
    }
    if (response.status === 204) return null;
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(formatDetail(data.detail) || `Request failed (${response.status})`);
    return data;
  }

  function mountGateBox(box, slot, openNow) {
    let editing = null; // the gate shown in the form, or null when adding

    function renderClosed() {
      box.innerHTML = `
        <div class="gb-head">
          <div>
            <p class="lbl">GATES &amp; VEHICLE LOG</p>
            <p class="muted gb-sub">See the gates of ${esc(slot.area)} and every vehicle its attendants logged in and out.</p>
          </div>
          <button class="btn btn-primary" id="gb-open" type="button">Check gate history</button>
        </div>`;
      box.querySelector("#gb-open").onclick = openGates;
    }

    async function openGates() {
      box.innerHTML = `<p class="muted">Loading gates…</p>`;
      try {
        renderGates(await gateApi(`?area_id=${slot.area_id}`));
      } catch (error) {
        box.innerHTML = `<p class="empty">${esc(error.message)}</p>
          <p class="gb-actions"><button class="btn" id="gb-retry" type="button">Try again</button></p>`;
        box.querySelector("#gb-retry").onclick = openGates;
      }
    }

    function allowedKinds(data) {
      // Same rule as the server: one two-way gate OR separate entry/exit gates, never both.
      const others = data.gates.filter((g) => !editing || g.id !== editing.id).map((g) => g.kind);
      return {
        both: others.length === 0,
        entry: !others.includes("both"),
        exit: !others.includes("both"),
      };
    }

    function gateCard(g) {
      const staff = g.attendants_count ? `Attendant: ${g.attendants.map(esc).join(", ")}` : "No attendant assigned";
      return `<div class="gb-gate ${g.is_active ? "" : "is-off"}">
        <button class="gb-gate-main" type="button" data-log="${g.id}" title="See the vehicles logged at this gate">
          <span class="gb-name">${esc(g.name)}</span>
          <span class="gb-kind k-${esc(g.kind)}">${esc(g.kind_label)}</span>
          <small>${esc(staff)} · ${g.log_count} vehicle log${g.log_count === 1 ? "" : "s"}${g.is_active ? "" : " · Turned off"}</small>
        </button>
        <div class="gb-gate-actions">
          <button class="btn btn-sm" type="button" data-edit-gate="${g.id}">Edit</button>
          <button class="btn btn-sm btn-danger" type="button" data-del-gate="${g.id}">Delete</button>
        </div>
      </div>`;
    }

    function renderGates(data) {
      const ok = allowedKinds(data);
      const first = ok.both ? "both" : ok.entry ? "entry" : "";
      const kind = editing ? editing.kind : first;
      box.innerHTML = `
        <div class="gb-head">
          <div>
            <p class="lbl">GATES AT ${esc(data.area.name.toUpperCase())}</p>
            <p class="muted gb-sub">Click a gate to see the vehicles logged there.</p>
          </div>
          <button class="btn" id="gb-hide" type="button">Hide</button>
        </div>
        ${data.note ? `<p class="gb-note">${esc(data.note)}</p>` : ""}
        <div class="gb-gates">${data.gates.length ? data.gates.map(gateCard).join("") : `<p class="empty">No gates yet. Add the first one below.</p>`}</div>
        <form class="gb-form" id="gb-form" novalidate>
          <p class="lbl">${editing ? `EDIT ${esc(editing.name.toUpperCase())}` : "ADD A GATE"}</p>
          <div class="gb-form-row">
            <div class="field">
              <label class="lbl" for="gb-name">GATE NAME</label>
              <input class="input" id="gb-name" maxlength="60" autocomplete="off" placeholder="e.g. Main Gate" value="${esc(editing ? editing.name : "")}">
            </div>
            <div class="field">
              <label class="lbl" for="gb-kind">USED FOR</label>
              <select class="input" id="gb-kind">
                ${Object.entries(KINDS).map(([k, label]) => `<option value="${k}" ${ok[k] ? "" : "disabled"} ${k === kind ? "selected" : ""}>${label}${k === "both" ? " (one gate for both)" : ""}</option>`).join("")}
              </select>
            </div>
          </div>
          ${editing ? `<label class="check"><input type="checkbox" id="gb-active" ${editing.is_active ? "checked" : ""}><span>Gate is on (attendants can log vehicles here)</span></label>` : ""}
          <p class="note">A small car park has one gate used for entry and exit. A bigger one can have separate entry and exit gates; the two layouts cannot be mixed in one area.</p>
          <p class="err" id="gb-err"></p>
          <div class="form-actions">
            <span class="spacer"></span>
            ${editing ? `<button class="btn" id="gb-cancel" type="button">Cancel</button>` : ""}
            <button class="btn btn-primary" id="gb-save" type="submit" ${first || editing ? "" : "disabled"}>${editing ? "Save gate" : "Add gate"}</button>
          </div>
        </form>`;

      box.querySelector("#gb-hide").onclick = () => { editing = null; renderClosed(); };
      box.querySelectorAll("[data-log]").forEach((b) => (b.onclick = () => openLog(data.gates.find((g) => g.id === Number(b.dataset.log)), data)));
      box.querySelectorAll("[data-edit-gate]").forEach((b) => (b.onclick = () => {
        editing = data.gates.find((g) => g.id === Number(b.dataset.editGate));
        renderGates(data);
        box.querySelector("#gb-name").focus();
      }));
      box.querySelectorAll("[data-del-gate]").forEach((b) => (b.onclick = async () => {
        const gate = data.gates.find((g) => g.id === Number(b.dataset.delGate));
        if (!confirm(`Delete ${gate.name}? Attendants must be moved off it first and it must have no log.`)) return;
        try {
          await gateApi(`/${gate.id}`, { method: "DELETE" });
          toast(`${gate.name} deleted.`);
          editing = null;
          openGates();
        } catch (error) { toast(error.message, true); }
      }));
      box.querySelector("#gb-cancel")?.addEventListener("click", () => { editing = null; renderGates(data); });
      box.querySelector("#gb-form").addEventListener("submit", async (e) => {
        e.preventDefault();
        const err = box.querySelector("#gb-err");
        const name = box.querySelector("#gb-name").value.trim();
        err.textContent = "";
        if (name.length < 2) { err.textContent = "Enter a gate name, for example Main Gate."; return; }
        const body = { name, kind: box.querySelector("#gb-kind").value };
        const save = box.querySelector("#gb-save");
        save.disabled = true;
        try {
          if (editing) {
            body.is_active = box.querySelector("#gb-active").checked;
            await gateApi(`/${editing.id}`, { method: "PUT", body: JSON.stringify(body) });
            toast(`${name} saved.`);
          } else {
            await gateApi("", { method: "POST", body: JSON.stringify({ ...body, area_id: slot.area_id }) });
            toast(`${name} added.`);
          }
          editing = null;
          openGates();
        } catch (error) {
          err.textContent = error.message;
          save.disabled = false;
        }
      });
    }

    function openLog(gate, data) {
      box.innerHTML = `
        <div class="gb-head">
          <div>
            <p class="lbl">VEHICLE LOG · ${esc(data.area.name.toUpperCase())}</p>
            <h2 class="gb-title">${esc(gate.name)} <span class="gb-kind k-${esc(gate.kind)}">${esc(gate.kind_label)}</span></h2>
            <p class="muted gb-sub">${gate.attendants_count ? `Attendant: ${gate.attendants.map(esc).join(", ")}` : "No attendant assigned yet"}${gate.is_active ? "" : " · Turned off"}</p>
          </div>
          <button class="btn" id="gb-back" type="button">← All gates</button>
        </div>
        <div id="gb-log"></div>`;
      box.querySelector("#gb-back").onclick = () => renderGates(data);
      GateLog.mount(box.querySelector("#gb-log"), ({ start, end }) => {
        const params = new URLSearchParams();
        if (start) params.set("start", start);
        if (end) params.set("end", end);
        return gateApi(`/${gate.id}/history${params.toString() ? `?${params}` : ""}`);
      });
    }

    renderClosed();
    if (openNow) openGates();
  }

  window.GateBox = {
    mount(box, slot, openNow = false, options = {}) {
      if (options.toast) toast = options.toast;
      mountGateBox(box, slot, openNow);
    },
  };
})();
