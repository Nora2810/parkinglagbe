/* Nora (23201263) · helpers shared by the vehicles and pre-booking pages. */

window.Member1 = (() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);

  async function api(path, options = {}) {
    let response;
    try {
      response = await ParkingLagbeAPI.request(path, {
        headers: { "Content-Type": "application/json" }, cache: "no-store", ...options,
      });
    } catch {
      throw new Error("Cannot reach the server. Is the API running?");
    }
    if (response.status === 401) {
      location.assign(`../../auth.html?mode=login&next=${encodeURIComponent(location.pathname)}`);
      throw new Error("Sign in to continue.");
    }
    if (response.status === 204) return null;
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = data.detail;
      const text = Array.isArray(detail)
        ? detail.map((d) => (d.msg || "Invalid value").replace(/^Value error, /, "")).join(" ")
        : typeof detail === "string" ? detail : detail?.message;
      const error = new Error(text || `Request failed (${response.status})`);
      error.status = response.status;
      error.detail = detail;
      throw error;
    }
    return data;
  }

  /* Signs the driver in or redirects; fills the top bar. Returns the user or null. */
  async function requireDriver(messageNode) {
    const userNode = $("signed-in-user");
    try {
      const response = await ParkingLagbeAPI.request("/api/v1/auth/me", { cache: "no-store" });
      if (!response.ok) {
        location.assign(`../../auth.html?mode=login&next=${encodeURIComponent(location.pathname)}`);
        return null;
      }
      const { user } = await response.json();
      if (user.role !== "driver") { location.assign("../../index.html"); return null; }
      userNode.textContent = `${user.full_name} · Driver`;
      $("logout-button").addEventListener("click", async () => {
        await ParkingLagbeAPI.request("/api/v1/auth/logout", { method: "POST" });
        location.assign("../../index.html");
      });
      return user;
    } catch {
      userNode.textContent = "Account service unavailable";
      messageNode.textContent = "Cannot reach the server. Is the API running?";
      return null;
    }
  }

  const money = (amount, currency = "BDT") =>
    `${currency} ${Number(amount).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

  const fmtTime = (iso) => new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });

  function fmtDuration(minutes) {
    const h = Math.floor(minutes / 60);
    const m = minutes % 60;
    return [h ? `${h} h` : "", m ? `${m} min` : ""].filter(Boolean).join(" ") || "0 min";
  }

  /* Fee breakdown shown before and during payment. */
  function feeTable(fee, totalLabel) {
    return `
      <dl class="fee">
        <div><dt>Vehicle · slot type</dt><dd>${esc(fee.vehicle_type)} · ${esc(fee.slot_type)} slot</dd></div>
        <div><dt>Booking duration</dt><dd>${esc(fmtDuration(fee.duration_minutes))}</dd></div>
        <div><dt>Billed hours</dt><dd>${fee.billed_hours} h <span class="muted">(rounded up)</span></dd></div>
        <div><dt>Hourly rate</dt><dd>${esc(money(fee.hourly_rate, fee.currency))}</dd></div>
        <div class="total"><dt>${esc(totalLabel)}</dt><dd>${esc(money(fee.amount, fee.currency))}</dd></div>
      </dl>`;
  }

  return { $, esc, api, requireDriver, money, fmtTime, fmtDuration, feeTable };
})();
