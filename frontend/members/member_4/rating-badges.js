/* Member 4 (Module 2 F4): shows the host's average rating on slot buttons of
   the availability and pre-booking screens. It only adds a small badge to
   elements that carry data-slot-id / data-slot; those pages are unchanged. */
(() => {
  "use strict";
  let ratings = null;

  const style = document.createElement("style");
  style.textContent = `.m4-slot-rating{display:inline-block;padding:1px 7px;border-radius:999px;
    background:#fff4cc;color:#6b5200;font:800 10px Manrope,system-ui,sans-serif;vertical-align:middle;white-space:nowrap;margin:2px 0 0;width:max-content;align-self:flex-start;justify-self:start}`;
  document.head.append(style);

  function decorate() {
    if (!ratings) return;
    document.querySelectorAll("[data-slot-id], [data-slot]").forEach((node) => {
      if (node.querySelector(".m4-slot-rating")) return;
      const id = node.dataset.slotId || node.dataset.slot;
      const r = ratings[id];
      if (!r || !r.count) return;
      const badge = document.createElement("span");
      badge.className = "m4-slot-rating";
      badge.title = `Host rated ${r.average} from ${r.count} review${r.count === 1 ? "" : "s"}`;
      badge.textContent = `★ ${Number(r.average).toFixed(1)} (${r.count})`;
      node.append(badge);
    });
  }

  async function load() {
    try {
      const response = await ParkingLagbeAPI.request("/api/v1/reviews/slots", { cache: "no-store" });
      if (!response.ok) return;
      ratings = (await response.json()).slots;
      decorate();
      new MutationObserver(decorate).observe(document.body, { childList: true, subtree: true });
    } catch { /* ratings are optional */ }
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", load);
  else load();
})();
