/* Module 2 F4 - Support tickets (driver and host side).
   A ticket is about one parking (or a booking that never parked). Every ticket
   goes to the system admin, who replies in the ticket's conversation and sets
   the status: Open -> In Review -> Resolved / Rejected. */
(() => {
  "use strict";
  const { $, esc, when, minutes, call, toast } = M4;
  const LABEL = { open: "Open", in_review: "In Review", resolved: "Resolved", rejected: "Rejected" };
  const state = { tickets: [], filter: "", options: [], current: null };

  function parkingSummary(p) {
    if (!p) return '<span class="meta">No parking attached.</span>';
    const head = p.session_id ? `Parking #${esc(p.session_id)}${p.booking_id ? ` · Booking #${esc(p.booking_id)}` : " · Walk-in"}`
      : `Booking #${esc(p.booking_id)} · not parked`;
    const times = p.entry_at
      ? `Entry ${esc(when(p.entry_at))} · ${p.exit_at ? `Exit ${esc(when(p.exit_at))}` : "still parked"}`
      : `Booked ${esc(when(p.booking_start))} → ${esc(when(p.booking_end))}${p.booking_status ? ` (${esc(p.booking_status)})` : ""}`;
    return `<strong>${head}</strong><br>${esc(p.vehicle_plate || "—")} · slot ${esc(p.slot_code || "—")}${p.area_name ? ` (${esc(p.area_name)})` : ""}${p.host_name ? ` · host ${esc(p.host_name)}` : ""}<br>${times}`;
  }

  function ticketCard(t) {
    return `<article class="card ticket-card" data-open="${t.id}" tabindex="0" role="button" aria-label="Open ticket ${t.id}">
      <div class="card-head">
        <strong>#${esc(t.id)} · ${esc(t.subject)}</strong>
        <span class="tag s-${esc(t.status)}">${esc(LABEL[t.status])}</span>
      </div>
      <p class="meta">${esc(t.category)} · ${esc(t.about || "")} · opened ${esc(when(t.created_at))}</p>
      ${t.parking ? `<p class="meta">${esc(t.parking.vehicle_plate || "")} · slot ${esc(t.parking.slot_code || "—")}${t.parking.area_name ? ` (${esc(t.parking.area_name)})` : ""}</p>` : ""}
      <p class="meta">${t.message_count} message${t.message_count === 1 ? "" : "s"} · last activity ${esc(when(t.last_message_at || t.updated_at))}</p>
    </article>`;
  }

  function render() {
    for (const s of Object.keys(LABEL)) $(`stat-${s}`).textContent = state.tickets.filter((t) => t.status === s).length;
    const list = state.tickets.filter((t) => !state.filter || t.status === state.filter);
    $("mine-list").innerHTML = list.map(ticketCard).join("")
      || `<p class="empty">${state.tickets.length ? "No tickets with this status." : "You have not opened any tickets."}</p>`;
  }

  async function load() {
    $("message").textContent = "";
    try {
      state.tickets = (await call("/api/v1/support/mine")).tickets;
      render();
    } catch (error) {
      $("message").textContent = error.message;
    }
  }

  function showParkingInfo() {
    const option = state.options[Number($("t-parking").value)];
    const box = $("t-parking-info");
    if (!option) { box.hidden = true; return; }
    box.hidden = false;
    box.innerHTML = parkingSummary(option);
  }

  async function openNewTicket(preselect) {
    $("ticket-error").textContent = "";
    $("ticket-form").reset();
    $("ticket-dialog").showModal();
    try {
      const d = await call("/api/v1/support/sessions");
      state.options = d.parkings;
      $("t-category").innerHTML = d.categories.map((c) => `<option>${esc(c)}</option>`).join("");
      $("t-parking").innerHTML = '<option value="">Choose a completed parking…</option>'
        + d.parkings.map((o, i) => `<option value="${i}">Parking #${o.session_id} · ${esc(o.vehicle_plate)} · ${esc(o.slot_code)} · left ${esc(when(o.exit_at))}</option>`).join("");
      if (!state.options.length) $("ticket-error").textContent = "You have no completed parkings yet. A ticket can be opened after the vehicle has left.";
      if (preselect != null) {
        const idx = state.options.findIndex((o) => o.session_id === preselect);
        if (idx >= 0) $("t-parking").value = String(idx);
      }
      showParkingInfo();
    } catch (error) {
      $("ticket-error").textContent = error.message;
    }
  }

  function renderThread(data) {
    const t = data.ticket;
    state.current = t;
    $("thread-eyebrow").textContent = `TICKET #${t.id} · ${t.category.toUpperCase()}`;
    $("thread-status").className = `tag s-${t.status}`;
    $("thread-status").textContent = LABEL[t.status];
    $("thread-title").textContent = t.subject;
    $("thread-parking").innerHTML = parkingSummary(t.parking);
    $("thread-messages").innerHTML = data.messages.map((m) => `
      <div class="bubble ${m.sender_role === "admin" ? "is-support" : "is-me"}">
        <p class="bubble-head"><strong>${m.sender_role === "admin" ? "ParkingLagbe Support" : "You"}</strong> · ${esc(when(m.created_at))}</p>
        <p>${esc(m.body)}</p>
      </div>`).join("");
    const closed = t.status === "resolved" || t.status === "rejected";
    $("thread-reply-field").hidden = closed;
    $("thread-send").hidden = closed;
    $("thread-closed").hidden = !closed;
    $("thread-error").textContent = "";
    const box = $("thread-messages");
    box.scrollTop = box.scrollHeight;
  }

  async function openThread(id) {
    try {
      renderThread(await call(`/api/v1/support/${id}`));
      $("thread-reply").value = "";
      if (!$("thread-dialog").open) $("thread-dialog").showModal();
    } catch (error) {
      $("message").textContent = error.message;
    }
  }

  $("new-ticket").addEventListener("click", () => openNewTicket());
  $("t-parking").addEventListener("change", showParkingInfo);
  document.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => b.closest("dialog").close()));

  $("ticket-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const option = state.options[Number($("t-parking").value)];
    if (!option) { $("ticket-error").textContent = "Choose the completed parking this ticket is about."; return; }
    try {
      const { ticket } = await call("/api/v1/support", {
        method: "POST",
        body: {
          category: $("t-category").value, subject: $("t-subject").value, description: $("t-description").value,
          session_id: option.session_id,
        },
      });
      $("ticket-dialog").close();
      toast(`Ticket #${ticket.id} sent to support`);
      await load();
    } catch (error) {
      $("ticket-error").textContent = error.message;
    }
  });

  $("mine-list").addEventListener("click", (e) => {
    const card = e.target.closest("[data-open]");
    if (card) openThread(Number(card.dataset.open));
  });
  $("mine-list").addEventListener("keydown", (e) => {
    const card = e.target.closest("[data-open]");
    if (card && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); openThread(Number(card.dataset.open)); }
  });

  $("thread-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = $("thread-reply").value.trim();
    if (!body) { $("thread-error").textContent = "Write a message."; return; }
    try {
      renderThread(await call(`/api/v1/support/${state.current.id}/messages`, { method: "POST", body: { body } }));
      $("thread-reply").value = "";
      await load();
    } catch (error) {
      $("thread-error").textContent = error.message;
    }
  });

  document.querySelectorAll("[data-filter]").forEach((chip) => chip.addEventListener("click", () => {
    state.filter = chip.dataset.filter;
    document.querySelectorAll("[data-filter]").forEach((c) => c.classList.toggle("is-on", c === chip));
    render();
  }));

  (async () => {
    try {
      const user = await M4.start({ roles: ["driver", "host", "admin"], active: "members/member_4/support.html" });
      if (user.role === "admin") { location.replace("../../admin/support-tickets.html"); return; }
      if (user.role === "host") {
        $("page-lead").textContent = "Had a problem with a parking on your slots (a driver misusing a slot, a wrong plate reading, a payment issue)? After the vehicle has left, open a ticket about that parking. The ParkingLagbe support team (system admin) replies here.";
      }
      await load();
      const ticket = Number(new URLSearchParams(location.search).get("ticket"));
      if (ticket) openThread(ticket);
    } catch (error) {
      $("message").textContent = error.message;
    }
  })();
})();
