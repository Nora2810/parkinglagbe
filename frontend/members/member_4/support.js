/* Module 2 F4 - Support tickets.
   Drivers and hosts raise tickets; the slot's host (or the system admin)
   moves them through Open -> In Review -> Resolved / Rejected. */
(() => {
  "use strict";
  const { $, esc, when, call, toast } = M4;
  const LABEL = { open: "Open", in_review: "In Review", resolved: "Resolved", rejected: "Rejected" };
  const state = { role: null, mine: [], inbox: [], inboxFilter: "", current: null };

  function ticketCard(t, handle) {
    const link = t.session_id
      ? `<p class="meta">Session #${esc(t.session_id)} · ${esc(t.vehicle_plate)} · slot ${esc(t.slot_code)} (${esc(t.area_name)})</p>` : "";
    return `<article class="card">
      <div class="card-head">
        <strong>#${esc(t.id)} · ${esc(t.subject)}</strong>
        <span class="tag s-${esc(t.status)}">${esc(LABEL[t.status])}</span>
      </div>
      <p class="meta">${esc(t.category)} · ${handle ? `by ${esc(t.user_name)} (${esc(t.user_role)}) · ` : ""}${esc(when(t.created_at))}</p>
      ${link}
      <p>${esc(t.description)}</p>
      ${t.response ? `<div class="reply"><strong>${esc(t.responder_name || "Response")}:</strong> ${esc(t.response)}
        <span class="sub">${esc(when(t.responded_at))}</span></div>` : ""}
      ${handle ? `<div class="dialog-actions"><button class="btn btn-sm btn-primary" type="button" data-respond="${t.id}">Respond</button></div>` : ""}
    </article>`;
  }

  function renderStats() {
    const list = state.role === "admin" ? state.inbox : state.mine;
    for (const s of Object.keys(LABEL)) $(`stat-${s}`).textContent = list.filter((t) => t.status === s).length;
  }

  function render() {
    $("mine-list").innerHTML = state.mine.map((t) => ticketCard(t, false)).join("")
      || '<p class="empty">You have not raised any tickets.</p>';
    const inbox = state.inbox.filter((t) => !state.inboxFilter || t.status === state.inboxFilter);
    $("inbox-list").innerHTML = inbox.map((t) => ticketCard(t, true)).join("")
      || '<p class="empty">No tickets here.</p>';
    renderStats();
  }

  async function load() {
    $("message").textContent = "";
    try {
      const jobs = [];
      if (state.role !== "admin") jobs.push(call("/api/v1/support/mine").then((d) => { state.mine = d.tickets; }));
      if (state.role !== "driver") jobs.push(call("/api/v1/support/inbox").then((d) => { state.inbox = d.tickets; }));
      await Promise.all(jobs);
      render();
    } catch (error) {
      $("message").textContent = error.message;
    }
  }

  async function openNewTicket() {
    $("ticket-error").textContent = "";
    $("ticket-form").reset();
    $("ticket-dialog").showModal();
    try {
      const d = await call("/api/v1/support/sessions");
      $("t-category").innerHTML = d.categories.map((c) => `<option>${esc(c)}</option>`).join("");
      $("t-session").innerHTML = '<option value="">None</option>' + d.sessions.map((s) =>
        `<option value="${s.id}">#${s.id} · ${esc(s.vehicle_plate)} · ${esc(s.slot_code)} · ${esc(when(s.entry_at))}</option>`).join("");
    } catch (error) {
      $("ticket-error").textContent = error.message;
    }
  }

  $("new-ticket").addEventListener("click", openNewTicket);
  document.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => b.closest("dialog").close()));

  $("ticket-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const session = $("t-session").value;
    try {
      const { ticket } = await call("/api/v1/support", {
        method: "POST",
        body: {
          category: $("t-category").value, subject: $("t-subject").value,
          description: $("t-description").value, session_id: session ? Number(session) : null,
        },
      });
      $("ticket-dialog").close();
      toast(`Ticket #${ticket.id} submitted`);
      await load();
    } catch (error) {
      $("ticket-error").textContent = error.message;
    }
  });

  $("inbox-list").addEventListener("click", (e) => {
    const id = Number(e.target.closest("[data-respond]")?.dataset.respond);
    state.current = state.inbox.find((t) => t.id === id);
    if (!state.current) return;
    const t = state.current;
    $("respond-title").textContent = `#${t.id} · ${t.subject}`;
    $("respond-summary").innerHTML = `<strong>${esc(t.category)}</strong> from ${esc(t.user_name)}<br>${esc(t.description)}`;
    $("r-status").value = t.status === "open" ? "in_review" : t.status;
    $("r-response").value = t.response || "";
    $("respond-error").textContent = "";
    $("respond-dialog").showModal();
  });

  $("respond-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await call(`/api/v1/support/${state.current.id}`, {
        method: "PATCH", body: { status: $("r-status").value, response: $("r-response").value },
      });
      $("respond-dialog").close();
      toast("Ticket updated");
      await load();
    } catch (error) {
      $("respond-error").textContent = error.message;
    }
  });

  document.querySelectorAll("[data-inbox]").forEach((chip) => chip.addEventListener("click", () => {
    state.inboxFilter = chip.dataset.inbox;
    document.querySelectorAll("[data-inbox]").forEach((c) => c.classList.toggle("is-on", c === chip));
    render();
  }));

  (async () => {
    try {
      const user = await M4.start({ roles: ["driver", "host", "admin"], active: "members/member_4/support.html" });
      state.role = user.role;
      if (user.role !== "driver") {
        $("inbox-section").hidden = false;
        $("inbox-title").textContent = user.role === "host" ? "Tickets about my slots" : "All tickets";
      }
      if (user.role === "admin") {
        $("mine-section").hidden = true;
        $("new-ticket").hidden = true;
        $("page-lead").textContent = "Every ticket raised by drivers and hosts. Respond and set the status.";
      }
      await load();
    } catch (error) {
      $("message").textContent = error.message;
    }
  })();
})();
