/* System admin: review vehicle registration requests. */

(() => {
  "use strict";

  const { $, esc, when, api, fillPhoto, openPapers, requireAdmin } = Admin;
  const message = $("message");
  const FILTERS = [["pending", "Pending"], ["approved", "Approved"], ["rejected", "Rejected"], ["all", "All"]];
  const EMPTY = {
    pending: "No vehicles are waiting for approval.",
    approved: "No approved vehicles yet.",
    rejected: "No rejected requests.",
    all: "No vehicles yet.",
  };
  const state = { status: "pending", requests: [], counts: {}, rejecting: null };

  function renderFilters() {
    $("status-filter").innerHTML = FILTERS.map(([value, label]) => {
      const count = value === "all" ? null : state.counts[value];
      return `<button type="button" role="radio" data-status="${value}" aria-checked="${value === state.status}"
        class="${value === state.status ? "is-on" : ""}">${label}${count == null ? "" : `<span class="count">${count}</span>`}</button>`;
    }).join("");
  }

  function fact(label, value, mono = false) {
    return `<div><dt>${label}</dt><dd${mono ? ' class="plate" style="font-size:14px"' : ""}>${esc(value || "—")}</dd></div>`;
  }

  function actions(r) {
    if (r.status !== "pending") {
      return `<div class="request-actions">
        <span class="pill is-${esc(r.status)}">${esc(r.status)}</span>
        <p class="review">${r.reviewed_by ? `By <strong>${esc(r.reviewed_by)}</strong>` : ""}${r.reviewed_at ? ` · ${esc(when(r.reviewed_at))}` : ""}</p>
        ${r.review_note ? `<p class="review">Reason: <strong>${esc(r.review_note)}</strong></p>` : ""}
        ${r.has_documents ? `<button class="btn btn-sm" type="button" data-papers="${r.id}">Open papers</button>` : ""}
      </div>`;
    }
    if (state.rejecting === r.id) {
      return `<form class="request-actions" data-reject-form="${r.id}">
        <label class="muted" for="note-${r.id}">Reason the driver will see</label>
        <textarea id="note-${r.id}" maxlength="255" required placeholder="e.g. Papers are blurry, plate does not match"></textarea>
        <button class="btn btn-danger" type="submit">Reject request</button>
        <button class="btn btn-sm" type="button" data-cancel>Cancel</button>
      </form>`;
    }
    return `<div class="request-actions">
      ${r.has_documents
        ? `<button class="btn" type="button" data-papers="${r.id}">Open papers</button>
           <button class="btn btn-primary" type="button" data-approve="${r.id}">Approve</button>`
        : '<span class="muted">No papers were attached, so it cannot be approved.</span>'}
      <button class="btn btn-danger" type="button" data-reject="${r.id}">Reject…</button>
    </div>`;
  }

  function render() {
    renderFilters();
    $("empty").hidden = state.requests.length > 0;
    $("empty").textContent = EMPTY[state.status];
    $("request-list").innerHTML = state.requests.map((r) => `
      <li class="request">
        <div class="photo" data-photo="${r.has_documents ? r.id : ""}">${r.has_documents ? "Loading photo…" : "No photo"}</div>
        <dl class="facts">
          <h3>DRIVER</h3>
          ${fact("Name", r.driver.full_name)}
          ${fact("Phone", r.driver.phone)}
          ${fact("Email", r.driver.email)}
          ${fact("NID no.", r.driver.nid_no)}
          ${fact("Licence no.", r.license_no)}
        </dl>
        <dl class="facts">
          <h3>VEHICLE</h3>
          ${fact("Plate", r.plate, true)}
          ${fact("Type", r.vehicle_type)}
          ${fact("Sent", when(r.submitted_at))}
        </dl>
        ${actions(r)}
      </li>`).join("");
    document.querySelectorAll("[data-photo]").forEach((node) => {
      if (node.dataset.photo) fillPhoto(node, node.dataset.photo);
    });
  }

  async function load() {
    message.textContent = "";
    const data = await api(`/api/v1/admin/vehicle-requests?status=${state.status}`);
    state.requests = data.requests;
    state.counts = data.counts;
    render();
  }

  $("status-filter").addEventListener("click", (e) => {
    const button = e.target.closest("[data-status]");
    if (!button) return;
    state.status = button.dataset.status;
    state.rejecting = null;
    load().catch((error) => { message.textContent = error.message; });
  });

  $("request-list").addEventListener("click", async (e) => {
    const papers = e.target.closest("[data-papers]")?.dataset.papers;
    const approve = e.target.closest("[data-approve]")?.dataset.approve;
    const reject = e.target.closest("[data-reject]")?.dataset.reject;
    message.textContent = "";
    try {
      if (papers) {
        await openPapers(papers);
      } else if (approve) {
        const r = state.requests.find((item) => item.id === Number(approve));
        if (!window.confirm(`Approve ${r.plate} for ${r.driver.full_name}?`)) return;
        e.target.disabled = true;
        await api(`/api/v1/admin/vehicle-requests/${approve}/approve`, { method: "POST" });
        await load();
      } else if (reject) {
        state.rejecting = Number(reject);
        render();
        $(`note-${reject}`).focus();
      } else if (e.target.closest("[data-cancel]")) {
        state.rejecting = null;
        render();
      }
    } catch (error) {
      message.textContent = error.message;
      e.target.disabled = false;
    }
  });

  $("request-list").addEventListener("submit", async (e) => {
    const id = e.target.dataset.rejectForm;
    if (!id) return;
    e.preventDefault();
    const note = $(`note-${id}`).value.trim();
    if (note.length < 3) { message.textContent = "Write a short reason for the driver."; return; }
    try {
      await api(`/api/v1/admin/vehicle-requests/${id}/reject`, {
        method: "POST", body: JSON.stringify({ note }),
      });
      state.rejecting = null;
      await load();
    } catch (error) {
      message.textContent = error.message;
    }
  });

  async function start() {
    if (!(await requireAdmin(message))) return;
    try { await load(); } catch (error) { message.textContent = error.message; }
  }
  start();
})();
