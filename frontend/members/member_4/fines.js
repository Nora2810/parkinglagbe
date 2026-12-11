/* Module 3 F4 - Fine Calculation & Violation Tracking.
   Drivers see and pay their fines; hosts set the fine rate and waive fines. */
(() => {
  "use strict";
  const { $, esc, when, money, minutes, call, toast } = M4;
  const state = { role: null, fines: [], status: "", current: null, method: "Card" };

  function renderStats(stats) {
    for (const s of ["pending", "paid", "waived"]) {
      const v = stats[s] || { count: 0, total: 0 };
      $(`stat-${s}`).textContent = v.count;
      $(`stat-${s}-sum`).textContent = money(v.total);
    }
  }

  function render() {
    const host = state.role === "host";
    $("rows").innerHTML = state.fines.map((f) => `
      <tr>
        <td class="code">#${esc(f.id)}<span class="sub">Booking #${esc(f.booking_id ?? "—")}</span></td>
        <td class="code">${esc(f.vehicle_plate)}</td>
        <td class="who">${host ? esc(f.driver_name || "Unknown driver") : `<span class="code">${esc(f.slot_code)}</span>`}
          <span class="sub">${host ? `Slot ${esc(f.slot_code)} · ` : ""}${esc(f.area_name)}</span></td>
        <td class="when">${esc(when(f.booking_end))}</td>
        <td class="when">${esc(when(f.exit_at))}</td>
        <td class="num">${esc(minutes(f.overstay_minutes))}<span class="sub">${f.billed_hours} h × ${esc(money(f.fine_per_hour))}</span></td>
        <td class="num">${esc(money(f.amount, f.currency))}</td>
        <td><span class="tag s-${esc(f.status)}">${esc(f.status)}</span>
          ${f.status === "waived" && f.waive_reason ? `<span class="sub">${esc(f.waive_reason)}</span>` : ""}
          ${f.status === "paid" && f.payment_method ? `<span class="sub">${esc(f.payment_method)} · ${esc(when(f.paid_at))}</span>` : ""}</td>
        <td class="actions">${f.status !== "pending" ? "" : host
          ? `<button class="btn btn-sm" type="button" data-waive="${f.id}">Waive</button>`
          : `<button class="btn btn-sm btn-primary" type="button" data-pay="${f.id}">Pay</button>`}</td>
      </tr>`).join("");
    $("empty").hidden = state.fines.length > 0;
    $("empty").textContent = state.status
      ? `No ${state.status} fines.`
      : host ? "No overstay violations on your slots yet." : "No fines. Thanks for leaving on time!";
  }

  async function load() {
    $("message").textContent = "";
    try {
      const base = state.role === "host" ? "/api/v1/host/fines" : "/api/v1/fines";
      const data = await call(`${base}${state.status ? `?status=${state.status}` : ""}`);
      state.fines = data.fines;
      renderStats(data.stats);
      if (data.settings) {
        $("fine-rate").value = data.settings.fine_per_hour;
        $("grace").value = data.settings.grace_minutes;
      }
      render();
    } catch (error) {
      $("message").textContent = error.message;
      $("empty").textContent = "Could not load fines.";
    }
  }

  const summary = (f) => `<strong>${esc(f.vehicle_plate)}</strong> · slot ${esc(f.slot_code)} (${esc(f.area_name)})<br>
    Left ${esc(minutes(f.overstay_minutes))} after the booking ended · <strong>${esc(money(f.amount, f.currency))}</strong>`;

  $("rows").addEventListener("click", (e) => {
    const pay = e.target.closest("[data-pay]");
    const waive = e.target.closest("[data-waive]");
    const id = Number((pay || waive)?.dataset.pay || (pay || waive)?.dataset.waive);
    state.current = state.fines.find((f) => f.id === id);
    if (!state.current) return;
    if (pay) {
      $("pay-summary").innerHTML = summary(state.current);
      $("pay-error").textContent = "";
      $("pay-dialog").showModal();
    } else {
      $("waive-summary").innerHTML = summary(state.current);
      $("waive-reason").value = "";
      $("waive-error").textContent = "";
      $("waive-dialog").showModal();
    }
  });

  document.querySelectorAll("[data-method]").forEach((b) => b.addEventListener("click", () => {
    state.method = b.dataset.method;
    document.querySelectorAll("[data-method]").forEach((x) => {
      x.classList.toggle("is-on", x === b);
      x.setAttribute("aria-checked", String(x === b));
    });
  }));

  document.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => b.closest("dialog").close()));

  $("pay-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const button = $("pay-submit");
    button.disabled = true;
    try {
      // Module 4: Card/Online go through the payment gateway when one is set up on the server.
      const start = await call("/api/v1/payments/start", {
        method: "POST", body: { kind: "fine", ref_id: state.current.id, method: state.method },
      });
      if (start.gateway_url) { location.assign(start.gateway_url); return; }
      const { fine } = await call(`/api/v1/fines/${state.current.id}/pay`, { method: "POST", body: { method: state.method } });
      $("pay-dialog").close();
      toast(`Fine #${fine.id} paid · ref ${fine.transaction_ref}`);
      await load();
    } catch (error) {
      $("pay-error").textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });

  $("waive-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await call(`/api/v1/host/fines/${state.current.id}/waive`, { method: "POST", body: { reason: $("waive-reason").value } });
      $("waive-dialog").close();
      toast(`Fine #${state.current.id} waived`);
      await load();
    } catch (error) {
      $("waive-error").textContent = error.message;
    }
  });

  $("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await call("/api/v1/host/fines/settings", {
        method: "PUT",
        body: { fine_per_hour: Number($("fine-rate").value), grace_minutes: Number($("grace").value) },
      });
      toast("Fine rate saved. New violations will use it.");
    } catch (error) {
      $("message").textContent = error.message;
    }
  });

  document.querySelectorAll("[data-status]").forEach((chip) => chip.addEventListener("click", () => {
    state.status = chip.dataset.status;
    document.querySelectorAll("[data-status]").forEach((c) => c.classList.toggle("is-on", c === chip));
    load();
  }));

  (async () => {
    try {
      const user = await M4.start({ roles: ["driver", "host"], active: "members/member_4/fines.html" });
      state.role = user.role;
      if (user.role === "host") {
        $("eyebrow").textContent = "Host Panel · Module 3";
        $("page-title").textContent = "Rates & Fines";
        $("page-lead").textContent = "Overstays on your slots become fines automatically when the attendant records the exit. Set your fine rate and waive fines with a reason.";
        $("settings-section").hidden = false;
        $("th-who").textContent = "Driver";
      } else {
        $("eyebrow").textContent = "Driver Panel · Module 3";
        $("page-title").textContent = "My Fines";
        $("page-lead").textContent = "If a vehicle stays after its booking ends, a fine is calculated from the overstay and the host's fine rate. Fines also appear in each vehicle's history.";
      }
      await load();
    } catch (error) {
      $("message").textContent = error.message;
    }
  })();
})();
