/* Member 4 (Shishir), Module 2 F4: system admin view of every support ticket.
   Drivers and hosts open a ticket about one parking; the admin reads the
   parking details and the conversation, replies and sets the status. */
(() => {
  "use strict";
  const { $, esc, api, requireAdmin } = Admin;
  const LABEL = { "": "All", open: "Open", in_review: "In Review", resolved: "Resolved", rejected: "Rejected" };
  const toDate = (iso) => new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  const when = (iso) => (iso ? toDate(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "—");
  const day = (iso) => (iso ? toDate(iso).toLocaleDateString([], { month: "short", day: "numeric" }) : "—");
  const time = (iso) => (iso ? toDate(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : "");
  const state = { tickets: [], counts: {}, status: "open", q: "", selected: null, timer: null };

  function renderFilter() {
    const total = Object.values(state.counts).reduce((a, b) => a + b, 0);
    $("status-filter").innerHTML = Object.entries(LABEL).map(([key, label]) => {
      const n = key ? (state.counts[key] || 0) : total;
      const on = state.status === key;
      return `<button type="button" role="radio" aria-checked="${on}" class="${on ? "is-on" : ""}" data-status="${key}">${esc(label)}<span class="count">${n}</span></button>`;
    }).join("");
  }

  function parkingCell(t) {
    const p = t.parking;
    if (!p) return '<span class="muted">—</span>';
    return `<span class="plate-sm">${esc(p.vehicle_plate || "—")}</span><span class="sub">${esc(t.about)} · ${esc(p.slot_code || "")}${p.area_name ? ` · ${esc(p.area_name)}` : ""}</span>`;
  }

  function renderRows() {
    $("ticket-rows").innerHTML = state.tickets.map((t) => `
      <tr class="ticket-row ${state.selected === t.id ? "is-on" : ""}" data-id="${t.id}" tabindex="0">
        <td><span class="subject">#${esc(t.id)} · ${esc(t.subject)}</span><span class="sub">${esc(t.category)}</span></td>
        <td>${esc(t.user_name)}<span class="sub"><span class="role-tag ${t.user_role === "host" ? "is-host" : ""}">${esc(t.user_role)}</span></span></td>
        <td>${parkingCell(t)}</td>
        <td><span class="pill is-${esc(t.status)}">${esc(LABEL[t.status])}</span></td>
        <td class="nowrap">${esc(day(t.last_message_at || t.updated_at))}<span class="sub">${esc(time(t.last_message_at || t.updated_at))} · ${t.message_count} msg</span></td>
      </tr>`).join("");
    $("empty").hidden = state.tickets.length > 0;
  }

  async function loadList() {
    const params = new URLSearchParams();
    if (state.status) params.set("status", state.status);
    if (state.q) params.set("q", state.q);
    try {
      const data = await api(`/api/v1/support/inbox?${params}`);
      state.tickets = data.tickets;
      state.counts = data.counts;
      $("message").textContent = "";
      renderFilter();
      renderRows();
    } catch (error) {
      $("message").textContent = error.message;
    }
  }

  function parkingBox(t) {
    const p = t.parking;
    if (!p) return '<div class="info-box"><h3>PARKING</h3><p class="muted">No parking attached to this ticket.</p></div>';
    const rows = [
      ["About", esc(t.about) + (p.booking_id && p.session_id ? ` · Booking #${esc(p.booking_id)}` : "")],
      ["Vehicle", `<span class="plate-sm">${esc(p.vehicle_plate || "—")}</span>`],
      ["Slot", `${esc(p.slot_code || "—")}${p.floor ? ` · floor ${esc(p.floor)}` : ""}${p.area_name ? ` · ${esc(p.area_name)}` : ""}`],
      ["Host", esc(p.host_name || "—")],
    ];
    if (p.entry_at) {
      rows.push(["Entry", esc(when(p.entry_at))], ["Exit", p.exit_at ? esc(when(p.exit_at)) : "Still parked"]);
    }
    if (p.booking_start) rows.push(["Booking", `${esc(when(p.booking_start))} → ${esc(when(p.booking_end))}${p.booking_status ? ` (${esc(p.booking_status)})` : ""}`]);
    return `<div class="info-box"><h3>PARKING</h3><dl class="info-grid">${rows.map(([k, v]) => `<dt>${k}</dt><dd>${v}</dd>`).join("")}</dl></div>`;
  }

  function renderDetail(data) {
    const t = data.ticket;
    const closed = t.status === "resolved" || t.status === "rejected";
    $("detail").innerHTML = `
      <div class="ticket-head">
        <div>
          <p class="eyebrow">TICKET #${esc(t.id)} · ${esc(t.category.toUpperCase())}</p>
          <h2>${esc(t.subject)}</h2>
        </div>
        <span class="pill is-${esc(t.status)}">${esc(LABEL[t.status])}</span>
      </div>
      <div class="info-box"><h3>FROM</h3><dl class="info-grid">
        <dt>Name</dt><dd>${esc(t.user_name)} <span class="role-tag ${t.user_role === "host" ? "is-host" : ""}">${esc(t.user_role)}</span></dd>
        <dt>Email</dt><dd>${esc(t.user_email || "—")}</dd>
        <dt>Phone</dt><dd>${esc(t.user_phone || "—")}</dd>
        <dt>Opened</dt><dd>${esc(when(t.created_at))}</dd>
      </dl></div>
      ${parkingBox(t)}
      <div class="thread" id="thread">${data.messages.map((m) => `
        <div class="bubble ${m.sender_role === "admin" ? "is-support" : "is-user"}">
          <p class="bubble-head"><strong>${m.sender_role === "admin" ? "Support (you)" : esc(m.sender_name || t.user_name)}</strong> · ${esc(when(m.created_at))}</p>
          <p>${esc(m.body)}</p>
        </div>`).join("")}</div>
      <form class="reply-box" id="reply-form">
        <textarea id="reply" maxlength="2000" placeholder="Reply to ${esc(t.user_name)}…" aria-label="Reply"></textarea>
        <div class="row">
          <label>Status
            <select id="reply-status">
              ${["open", "in_review", "resolved", "rejected"].map((s) => `<option value="${s}" ${s === (t.status === "open" ? "in_review" : t.status) ? "selected" : ""}>${LABEL[s]}</option>`).join("")}
            </select>
          </label>
          <button class="btn btn-primary" type="submit">${closed ? "Update" : "Send reply"}</button>
        </div>
        <p class="hint">Resolving or rejecting needs a reply, so the ${esc(t.user_role)} knows why.</p>
        <p class="form-error" id="reply-error"></p>
      </form>`;
    const thread = $("thread");
    thread.scrollTop = thread.scrollHeight;
    $("reply-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const response = $("reply").value.trim();
      const status = $("reply-status").value;
      try {
        const result = await api(`/api/v1/support/${t.id}`, {
          method: "PATCH", body: JSON.stringify({ status, response: response || null }),
        });
        renderDetail(result);
        await loadList();
      } catch (error) {
        $("reply-error").textContent = error.message;
      }
    });
  }

  async function select(id) {
    state.selected = id;
    renderRows();
    try {
      renderDetail(await api(`/api/v1/support/${id}`));
    } catch (error) {
      $("detail").innerHTML = `<p class="message">${esc(error.message)}</p>`;
    }
  }

  $("status-filter").addEventListener("click", (e) => {
    const button = e.target.closest("[data-status]");
    if (!button) return;
    state.status = button.dataset.status;
    loadList();
  });
  $("search").addEventListener("input", (e) => {
    clearTimeout(state.timer);
    state.timer = setTimeout(() => { state.q = e.target.value.trim(); loadList(); }, 250);
  });
  $("ticket-rows").addEventListener("click", (e) => {
    const row = e.target.closest("[data-id]");
    if (row) select(Number(row.dataset.id));
  });
  $("ticket-rows").addEventListener("keydown", (e) => {
    const row = e.target.closest("[data-id]");
    if (row && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); select(Number(row.dataset.id)); }
  });

  (async () => {
    const admin = await requireAdmin($("message"));
    if (!admin) return;
    await loadList();
    if (!state.tickets.length && state.status === "open") {
      state.status = "";
      await loadList();
    }
    const wanted = Number(new URLSearchParams(location.search).get("ticket"));
    if (wanted) select(wanted);
  })();
})();
