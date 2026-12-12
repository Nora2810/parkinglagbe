/* Module 4 F4 - page the payment gateway sends the driver back to after paying. */
(() => {
  "use strict";
  const { $, esc, when, money, call } = M4;
  const params = new URLSearchParams(location.search);
  const tranId = params.get("tran_id") || "";
  const TITLE = {
    paid: "Payment successful", failed: "Payment failed", cancelled: "Payment cancelled",
    refund_due: "Paid, but needs a refund", initiated: "Payment not finished yet", unknown: "Payment not found",
  };
  const NOTE = {
    paid: "Your payment was verified with the payment gateway.",
    failed: "No money was taken, or the gateway could not confirm it. You can try again.",
    cancelled: "You cancelled on the payment page. Nothing was charged.",
    refund_due: "The money was received but what you paid for was no longer available. Raise a support ticket for a refund.",
    initiated: "We have not heard back from the gateway yet. Refresh in a moment.",
  };

  (async () => {
    try {
      await M4.start({ roles: ["driver"], active: "members/member_4/payments.html" });
      if (!tranId) throw new Error("No payment to show.");
      const { payment: p } = await call(`/api/v1/payments/tran/${encodeURIComponent(tranId)}`);
      $("title").textContent = TITLE[p.status] || "Payment";
      $("result").innerHTML = `
        <div class="card-head"><strong>${esc(p.for)}</strong><span class="tag s-${esc(p.status)}">${esc(p.status.replace("_", " "))}</span></div>
        <p>${esc(NOTE[p.status] || "")}</p>
        <dl>
          ${/* Member 2 (Humaira)'s part: voucher on the receipt */ p.voucher ? `<dt>Fee</dt><dd>${esc(money(p.voucher.original_amount, p.currency))}</dd>
          <dt>Voucher</dt><dd><span class="code">${esc(p.voucher.code)}</span> −${esc(money(p.voucher.discount_amount, p.currency))}</dd>` : ""}
          <dt>Amount${/* Member 2 (Humaira)'s part */ p.voucher ? " paid" : ""}</dt><dd>${esc(money(p.amount, p.currency))}</dd>
          <dt>Method</dt><dd>${esc(p.method)}${p.card_type ? ` · ${esc(p.card_type)}` : ""}</dd>
          <dt>Vehicle</dt><dd>${esc(p.vehicle_plate || "—")}${p.slot_code ? ` · slot ${esc(p.slot_code)}` : ""}</dd>
          <dt>Date</dt><dd>${esc(when(p.date))}</dd>
          <dt>Transaction</dt><dd class="code">${esc(p.tran_id)}</dd>
          ${p.note ? `<dt>Note</dt><dd>${esc(p.note)}</dd>` : ""}
        </dl>`;
      if (p.kind === "booking" && p.status !== "paid") {
        $("primary-link").href = "../member_1/prebook.html";
        $("primary-link").textContent = "Back to pre-booking";
      }
    } catch (error) {
      $("title").textContent = TITLE[params.get("status")] || "Payment";
      $("result").innerHTML = `<p>${esc(NOTE[params.get("status")] || "")}</p>`;
      $("message").textContent = error.message;
    }
  })();
})();
