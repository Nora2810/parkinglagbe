/* Helpers shared by the system admin pages. */

window.Admin = (() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
  const when = (iso) => (iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "—");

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
      location.assign(`../auth.html?mode=login&next=${encodeURIComponent(location.pathname)}`);
      throw new Error("Sign in to continue.");
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const detail = data.detail;
      throw new Error(Array.isArray(detail)
        ? detail.map((d) => (d.msg || "Invalid value").replace(/^Value error, /, "")).join(" ")
        : (typeof detail === "string" ? detail : `Request failed (${response.status})`));
    }
    return data;
  }

  /* Files are only served to a signed-in admin, so fetch them with the session cookie. */
  const fileCache = new Map();
  async function fileUrl(vehicleId, kind) {
    const key = `${vehicleId}/${kind}`;
    if (!fileCache.has(key)) {
      fileCache.set(key, (async () => {
        const response = await ParkingLagbeAPI.request(
          `/api/v1/admin/vehicle-requests/${vehicleId}/files/${kind}`, { cache: "no-store" });
        if (!response.ok) throw new Error("File not available.");
        return URL.createObjectURL(await response.blob());
      })());
    }
    return fileCache.get(key);
  }

  async function fillPhoto(node, vehicleId) {
    try {
      const url = await fileUrl(vehicleId, "photo");
      const img = document.createElement("img");
      img.className = "photo";
      img.alt = "Driver photo";
      img.src = url;
      node.replaceWith(img);
    } catch {
      node.textContent = "No photo";
    }
  }

  async function openPapers(vehicleId) {
    const tab = window.open("", "_blank");
    try {
      const url = await fileUrl(vehicleId, "papers");
      if (tab) tab.location.href = url; else window.location.assign(url);
    } catch (error) {
      if (tab) tab.close();
      throw error;
    }
  }

  async function requireAdmin(messageNode) {
    try {
      const { user } = await api("/api/v1/auth/me");
      $("signed-in-user").textContent = user.full_name;
      $("logout-button").addEventListener("click", async () => {
        await ParkingLagbeAPI.request("/api/v1/auth/logout", { method: "POST" });
        location.assign("../auth.html?mode=login");
      });
      if (user.role !== "admin") {
        messageNode.textContent = "This page is for the system admin only.";
        return null;
      }
      return user;
    } catch (error) {
      messageNode.textContent = error.message;
      return null;
    }
  }

  return { $, esc, when, api, fileUrl, fillPhoto, openPapers, requireAdmin };
})();
