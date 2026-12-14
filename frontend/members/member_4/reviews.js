/* Module 2 F4 - Ratings & Reviews.
   A parking can be rated after it is finished: the attendant (with the plate
   reader) recorded the vehicle's exit. Driver rates host, host rates driver,
   once each per parking; reviews can be edited, there are no replies. */
(() => {
  "use strict";
  const { $, esc, when, minutes, stars, ratingBadge, call, toast } = M4;
  const WORDS = ["", "Poor", "Fair", "Good", "Very good", "Excellent"];
  const state = { data: null, edit: null, rating: 0, tab: "given" };

  const parkingLine = (p) => `${esc(p.vehicle_plate || "—")} · slot ${esc(p.slot_code || "—")}${p.area_name ? ` (${esc(p.area_name)})` : ""}`;
  const stay = (p) => `${esc(when(p.entry_at))} → ${esc(when(p.exit_at))}`;

  function reviewCard(r, mine) {
    const who = mine ? `You rated ${esc(r.reviewee_name)}` : `${esc(r.reviewer_name)} rated you`;
    return `<article class="card review-card">
      <div class="card-head">
        <div><strong>${who}</strong><span class="meta">${esc(r.label)} · ${parkingLine(r)}</span></div>
        <div class="review-score">${stars(r.rating)}<small>${WORDS[r.rating] || ""}</small></div>
      </div>
      <p class="meta">${r.entry_at ? `Parked ${stay(r)}` : `Finished ${esc(when(r.exit_at))}`}
        · reviewed ${esc(when(r.created_at))}${r.edited ? ` · edited ${esc(when(r.updated_at))}` : ""}</p>
      ${r.comment ? `<blockquote>${esc(r.comment)}</blockquote>` : '<p class="meta">No written review.</p>'}
      ${mine ? `<div class="dialog-actions"><button class="btn btn-sm" type="button" data-edit="${r.id}">Edit review</button></div>` : ""}
    </article>`;
  }

  function renderList() {
    const d = state.data;
    const list = state.tab === "given" ? d.given : d.received;
    $("review-list").innerHTML = list.map((r) => reviewCard(r, state.tab === "given")).join("")
      || `<p class="empty">${state.tab === "given" ? "You have not reviewed any parking yet." : "Nobody has reviewed you yet."}</p>`;
  }

  function render() {
    const d = state.data;
    $("stat-avg").textContent = d.me.count ? `★ ${Number(d.me.average).toFixed(1)}` : "–";
    $("stat-count").textContent = d.me.count ? `from ${d.me.count} review${d.me.count === 1 ? "" : "s"}` : "no reviews yet";
    $("stat-todo").textContent = d.to_rate.length;
    $("stat-running").textContent = d.running;
    $("stat-given").textContent = d.given.length;
    $("count-given").textContent = `(${d.given.length})`;
    $("count-received").textContent = `(${d.received.length})`;

    $("todo-rows").innerHTML = d.to_rate.map((t, i) => `
      <tr>
        <td class="code">#${esc(t.session_id)}<span class="sub">${t.booking_id ? `Booking #${esc(t.booking_id)}` : "Walk-in"}</span></td>
        <td class="code">${esc(t.vehicle_plate)}</td>
        <td class="code">${esc(t.slot_code)}<span class="sub">${esc(t.area_name)}</span></td>
        <td class="when">${esc(when(t.entry_at))}<span class="sub">→ ${esc(when(t.exit_at))}</span></td>
        <td class="num">${esc(minutes(t.duration_minutes))}</td>
        <td>${esc(t.other_name)} ${ratingBadge(t.other_rating)}</td>
        <td class="actions"><button class="btn btn-sm btn-primary" type="button" data-rate="${i}">Rate</button></td>
      </tr>`).join("");
    $("todo-empty").hidden = d.to_rate.length > 0;
    $("todo-empty").textContent = d.running
      ? "Nothing to rate yet. Parkings that are still running appear here after the vehicle leaves."
      : "Nothing to rate. Finished parkings appear here after the vehicle leaves.";
    renderList();
  }

  async function load() {
    try {
      state.data = await call("/api/v1/reviews/mine");
      render();
    } catch (error) {
      $("message").textContent = error.message;
      $("todo-empty").textContent = "Could not load.";
    }
  }

  function setStars(n) {
    state.rating = n;
    $("rating-word").textContent = n ? `· ${WORDS[n]}` : "";
    document.querySelectorAll("[data-star]").forEach((b) => {
      b.classList.toggle("is-on", Number(b.dataset.star) <= n);
      b.setAttribute("aria-checked", String(Number(b.dataset.star) === n));
    });
  }

  function openDialog({ edit, title, summary, rating, comment }) {
    state.edit = edit;
    $("review-eyebrow").textContent = edit.reviewId ? "EDIT REVIEW" : "RATE PARKING";
    $("review-title").textContent = title;
    $("review-summary").innerHTML = summary;
    $("review-comment").value = comment || "";
    $("review-count").textContent = `${(comment || "").length} / 1000`;
    $("review-error").textContent = "";
    setStars(rating || 0);
    $("review-dialog").showModal();
  }

  document.querySelectorAll("[data-star]").forEach((b) => b.addEventListener("click", () => setStars(Number(b.dataset.star))));
  document.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => b.closest("dialog").close()));
  $("review-comment").addEventListener("input", (e) => { $("review-count").textContent = `${e.target.value.length} / 1000`; });

  document.querySelectorAll("[data-tab]").forEach((chip) => chip.addEventListener("click", () => {
    state.tab = chip.dataset.tab;
    document.querySelectorAll("[data-tab]").forEach((c) => {
      c.classList.toggle("is-on", c === chip);
      c.setAttribute("aria-selected", String(c === chip));
    });
    renderList();
  }));

  document.addEventListener("click", (e) => {
    const rate = e.target.closest("[data-rate]");
    const edit = e.target.closest("[data-edit]");
    if (rate) {
      const t = state.data.to_rate[Number(rate.dataset.rate)];
      const label = state.data.role === "driver" ? "host" : "driver";
      openDialog({
        edit: { sessionId: t.session_id },
        title: `How was ${t.other_name || `the ${label}`}?`,
        summary: `<strong>${esc(t.label)}</strong><br>${parkingLine(t)}<br>${stay(t)} · ${esc(minutes(t.duration_minutes))}`,
      });
    } else if (edit) {
      const r = state.data.given.find((x) => x.id === Number(edit.dataset.edit));
      openDialog({
        edit: { reviewId: r.id },
        title: `Your review of ${r.reviewee_name}`,
        summary: `<strong>${esc(r.label)}</strong><br>${parkingLine(r)}`,
        rating: r.rating, comment: r.comment,
      });
    }
  });

  $("review-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.rating) {
      $("review-error").textContent = "Choose 1 to 5 stars.";
      return;
    }
    const body = { rating: state.rating, comment: $("review-comment").value };
    try {
      if (state.edit.reviewId) {
        await call(`/api/v1/reviews/${state.edit.reviewId}`, { method: "PUT", body });
        toast("Review updated");
      } else {
        await call("/api/v1/reviews", { method: "POST", body: { ...body, session_id: state.edit.sessionId } });
        toast("Thanks for your review");
      }
      $("review-dialog").close();
      await load();
    } catch (error) {
      $("review-error").textContent = error.message;
    }
  });

  (async () => {
    try {
      const user = await M4.start({ roles: ["driver", "host"], active: "members/member_4/reviews.html" });
      $("th-other").textContent = user.role === "driver" ? "Host" : "Driver";
      await load();
    } catch (error) {
      $("message").textContent = error.message;
    }
  })();
})();
