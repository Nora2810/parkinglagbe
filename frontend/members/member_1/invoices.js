/* Nora (23201263) · Invoice & PDF Receipt Generation (driver).
   Lists my invoices, shows one as a receipt, downloads it as a PDF and emails it to me. */

(() => {
  "use strict";

  const { $, esc, api, requireDriver, money } = Member1;
  const API = "/api/v1/invoices";
  const state = { invoices: [], selected: null, emailEnabled: false, search: "" };
  const message = $("page-message");
  const when = (iso) => (iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "");
  const day = (iso) => new Date(iso).toLocaleDateString([], { dateStyle: "medium" });
  const time = (iso) => new Date(iso).toLocaleTimeString([], { timeStyle: "short" });
  const EMAIL_TEXT = { sent: "Emailed", pending: "Email on its way", sending: "Sending…", failed: "Email failed", skipped: "Not emailed" };

  function slotText(slot) {
    return [slot.code, slot.floor ? `floor ${slot.floor}` : "", slot.area].filter(Boolean).join(" · ") || "–";
  }

  function renderStats(summary) {
    $("stat-count").textContent = summary.count;
    $("stat-total").textContent = money(summary.total_paid, summary.currency);
    $("stat-email").textContent = state.emailEnabled ? "On" : "Off";
  }

  function renderRows() {
    const rows = $("rows");
    rows.innerHTML = state.invoices.map((i) => `
      <tr tabindex="0" data-no="${esc(i.invoice_no)}" class="${i.invoice_no === state.selected ? "is-selected" : ""}">
        <td class="no">${esc(i.invoice_no)}</td>
        <td>${esc(day(i.paid_at))}<span class="sub">${esc(time(i.paid_at))}</span></td>
        <td>${esc(i.for)}</td>
        <td>${esc(i.vehicle_plate || "–")}</td>
        <td>${esc(i.slot.code || "–")}<span class="sub">${esc(i.slot.area || "")}</span></td>
        <td class="num"><strong>${esc(money(i.total, i.currency))}</strong></td>
        <td>${esc(i.method)}</td>
      </tr>`).join("");
    $("empty").hidden = state.invoices.length > 0;
    if (!state.invoices.length && state.search) {
      $("empty").textContent = "No invoices match your search.";
    } else {
      $("empty").textContent = "No invoices yet. An invoice appears here as soon as a payment is completed.";
    }
  }

  function renderReceipt(i, note = "", isError = false) {
    $("placeholder").hidden = Boolean(i);
    const body = $("receipt-body");
    body.hidden = !i;
    if (!i) return;
    const pdf = `${API}/${encodeURIComponent(i.invoice_no)}/pdf`;
    const booked = i.booked_start && i.booked_end ? `<div><dt>Booked window</dt><dd>${esc(when(i.booked_start))} – ${esc(when(i.booked_end))}</dd></div>` : "";
    const discount = i.discount > 0
      ? `<div class="discount"><dt>Voucher discount${i.voucher_code ? ` (${esc(i.voucher_code)})` : ""}</dt><dd>− ${esc(money(i.discount, i.currency))}</dd></div>` : "";
    const emailLine = i.email.status === "sent"
      ? `Emailed to ${esc(i.billed_to.email)} on ${esc(when(i.email.sent_at))}.`
      : !state.emailEnabled ? "Email receipts are not set up on this server yet; download the PDF instead."
        : `${esc(EMAIL_TEXT[i.email.status] || i.email.status)}.`;
    body.innerHTML = `
      <div class="receipt-head">
        <p class="lbl">Payment receipt · Paid</p>
        <h2>${esc(i.invoice_no)}</h2>
        <p>Issued ${esc(when(i.issued_at))}</p>
      </div>
      <h3>PARKING DETAILS</h3>
      <dl>
        <div><dt>Paid for</dt><dd>${esc(i.for)}</dd></div>
        <div><dt>Vehicle plate</dt><dd>${esc(i.vehicle_plate || "–")}</dd></div>
        <div><dt>Slot</dt><dd>${esc(slotText(i.slot))}</dd></div>
        <div><dt>Entry time</dt><dd>${esc(i.entry_at ? when(i.entry_at) : "Not entered yet")}</dd></div>
        <div><dt>Exit time</dt><dd>${esc(i.exit_at ? when(i.exit_at) : "Not exited yet")}</dd></div>
        ${booked}
      </dl>
      <h3>CHARGES</h3>
      <dl>
        <div><dt>Parking fee</dt><dd>${esc(money(i.parking_fee, i.currency))}</dd></div>
        ${discount}
        <div><dt>Fines</dt><dd>${esc(money(i.fines, i.currency))}</dd></div>
      </dl>
      <div class="total"><span>Total paid</span><span>${esc(money(i.total, i.currency))}</span></div>
      <h3>PAYMENT</h3>
      <dl>
        <div><dt>Method</dt><dd>${esc(i.method)}</dd></div>
        <div><dt>Transaction ref.</dt><dd>${esc(i.reference || "–")}</dd></div>
        <div><dt>Paid at</dt><dd>${esc(when(i.paid_at))}</dd></div>
      </dl>
      <div class="receipt-actions">
        <a class="btn btn-primary btn-sm" href="${pdf}" download="${esc(i.invoice_no)}.pdf">Download PDF</a>
        <a class="btn btn-sm" href="${pdf}?inline=true" target="_blank" rel="noopener">Open PDF</a>
        <button class="btn btn-sm" type="button" id="email-me" ${state.emailEnabled ? "" : "disabled title=\"Email receipts are not set up on this server\""}>Email me</button>
      </div>
      <p class="receipt-note muted" id="email-line">${emailLine}</p>
      <p class="receipt-note${isError ? " is-error" : ""}" id="receipt-note" role="status">${esc(note)}</p>`;
    $("email-me").addEventListener("click", () => emailMe(i.invoice_no));
  }

  function select(no) {
    state.selected = no;
    const invoice = state.invoices.find((i) => i.invoice_no === no) || null;
    renderRows();
    renderReceipt(invoice);
    const url = new URL(location.href);
    if (no) url.searchParams.set("no", no); else url.searchParams.delete("no");
    history.replaceState(null, "", url);
  }

  async function load() {
    const query = state.search ? `?q=${encodeURIComponent(state.search)}` : "";
    try {
      const data = await api(`${API}${query}`);
      state.invoices = data.invoices;
      state.emailEnabled = data.email_enabled;
      message.textContent = "";
      renderStats(data.summary);
      const keep = state.invoices.some((i) => i.invoice_no === state.selected);
      select(keep ? state.selected : (state.invoices[0]?.invoice_no || null));
    } catch (error) {
      message.textContent = error.message;
    }
  }

  async function emailMe(no) {
    const button = $("email-me");
    button.disabled = true;
    button.textContent = "Sending…";
    try {
      const data = await api(`${API}/${encodeURIComponent(no)}/email`, { method: "POST" });
      const index = state.invoices.findIndex((i) => i.invoice_no === no);
      if (index >= 0) state.invoices[index] = data.invoice;
      renderReceipt(data.invoice, `Receipt sent to ${data.sent_to}.`);
    } catch (error) {
      renderReceipt(state.invoices.find((i) => i.invoice_no === no), error.message, true);
    }
  }

  $("rows").addEventListener("click", (event) => {
    const row = event.target.closest("tr[data-no]");
    if (row) select(row.dataset.no);
  });
  $("rows").addEventListener("keydown", (event) => {
    const row = event.target.closest("tr[data-no]");
    if (row && (event.key === "Enter" || event.key === " ")) { event.preventDefault(); select(row.dataset.no); }
  });
  let typing;
  $("search").addEventListener("input", (event) => {
    clearTimeout(typing);
    typing = setTimeout(() => { state.search = event.target.value.trim(); load(); }, 250);
  });

  (async () => {
    const user = await requireDriver(message);
    if (!user) return;
    state.selected = new URLSearchParams(location.search).get("no");
    await load();
  })();
})();
