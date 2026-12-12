/* Module 4 F4 - Payment History (driver). */
(() => {
  "use strict";
  const { $, esc, when, money, call } = M4;
  const STATUS = { paid: "Paid", initiated: "Started", failed: "Failed", cancelled: "Cancelled", refund_due: "Refund due" };
  const startOfDay = (value) => new Date(`${value}T00:00:00`);

  function query() {
    const params = new URLSearchParams();
    if ($("date-from").value) params.set("date_from", startOfDay($("date-from").value).toISOString());
    if ($("date-to").value) {
      const end = startOfDay($("date-to").value);
      end.setDate(end.getDate() + 1);
      params.set("date_to", end.toISOString());
    }
    if ($("method").value) params.set("method", $("method").value);
    if ($("status").value) params.set("status", $("status").value);
    return params.toString();
  }

  async function load() {
    $("message").textContent = "";
    $("empty").hidden = false;
    $("empty").textContent = "Loading payments…";
    try {
      const q = query();
      const data = await call(`/api/v1/payments/mine${q ? `?${q}` : ""}`);
      const s = data.summary;
      $("stat-total").textContent = money(s.total_paid, s.currency);
      $("stat-count").textContent = `${s.paid_count} paid payment${s.paid_count === 1 ? "" : "s"}`;
      for (const m of ["Card", "Online", "Cash"]) $(`stat-${m}`).textContent = money(s.by_method[m], s.currency);
      if (data.gateway === "simulated") {
        $("page-lead").textContent += " (No payment gateway is set up on this server, so Card/Online payments are simulated.)";
      }
      $("rows").innerHTML = data.payments.map((p) => `
        <tr>
          <td class="when">${esc(when(p.date))}</td>
          <td class="when">${esc(p.for)}</td>
          <td class="code">${esc(p.vehicle_plate || "—")}<span class="sub">${esc(p.slot_code || "")}${p.area_name ? ` · ${esc(p.area_name)}` : ""}</span></td>
          <td>${esc(p.method)}${p.card_type ? `<span class="sub">${esc(p.card_type)}</span>` : ""}</td>
          <td class="num">${esc(money(p.amount, p.currency))}${/* Member 2 (Humaira)'s part: voucher */ p.voucher
            ? `<span class="sub">Voucher ${esc(p.voucher.code)} −${esc(money(p.voucher.discount_amount, p.currency))}</span>` : ""}</td>
          <td><span class="tag s-${esc(p.status)}">${esc(STATUS[p.status] || p.status)}</span>
            ${p.note ? `<span class="sub">${esc(p.note)}</span>` : ""}</td>
          <td class="code">${esc(p.reference || "—")}</td>
        </tr>`).join("");
      $("empty").hidden = data.payments.length > 0;
      $("empty").textContent = q ? "No payments match these filters." : "No payments yet.";
    } catch (error) {
      $("message").textContent = error.message;
      $("empty").textContent = "Could not load payments.";
    }
  }

  $("filter-form").addEventListener("submit", (e) => { e.preventDefault(); load(); });
  $("clear").addEventListener("click", () => { $("filter-form").reset(); load(); });

  (async () => {
    try {
      await M4.start({ roles: ["driver"], active: "members/member_4/payments.html" });
      await load();
    } catch (error) {
      $("message").textContent = error.message;
    }
  })();
})();
