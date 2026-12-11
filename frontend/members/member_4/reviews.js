/* Module 2 F4 - Ratings & Reviews (driver <-> host, once per completed session). */
(() => {
  "use strict";
  const { $, esc, when, stars, ratingBadge, call, toast } = M4;
  const state = { data: null, edit: null, rating: 0 };

  function card(r, mine) {
    const who = mine ? `To ${esc(r.reviewee_name)}` : `From ${esc(r.reviewer_name)}`;
    return `<article class="card">
      <div class="card-head">
        <strong>${who}</strong>
        ${stars(r.rating)}
      </div>
      <p class="meta">${esc(r.vehicle_plate)} · slot ${esc(r.slot_code)} (${esc(r.area_name)}) · ${esc(when(r.exit_at))}
        ${r.edited ? ` · edited ${esc(when(r.updated_at))}` : ""}</p>
      ${r.comment ? `<p>${esc(r.comment)}</p>` : '<p class="meta">No written review.</p>'}
      ${mine ? `<div class="dialog-actions"><button class="btn btn-sm" type="button" data-edit="${r.id}">Edit</button></div>` : ""}
    </article>`;
  }

  function render() {
    const d = state.data;
    $("stat-avg").textContent = d.me.count ? `★ ${Number(d.me.average).toFixed(1)}` : "–";
    $("stat-count").textContent = d.me.count ? `from ${d.me.count} review${d.me.count === 1 ? "" : "s"}` : "no reviews yet";
    $("stat-todo").textContent = d.to_rate.length;
    $("stat-given").textContent = d.given.length;

    $("todo-rows").innerHTML = d.to_rate.map((t) => `
      <tr>
        <td class="code">#${esc(t.session_id)}</td>
        <td class="code">${esc(t.vehicle_plate)}</td>
        <td class="code">${esc(t.slot_code)}<span class="sub">${esc(t.area_name)}</span></td>
        <td class="when">${esc(when(t.exit_at))}</td>
        <td>${esc(t.other_name)} ${ratingBadge(t.other_rating)}</td>
        <td class="actions"><button class="btn btn-sm btn-primary" type="button" data-rate="${t.session_id}">Rate</button></td>
      </tr>`).join("");
    $("todo-empty").hidden = d.to_rate.length > 0;
    $("todo-empty").textContent = "Nothing to rate. Completed parking sessions show up here.";

    $("given-list").innerHTML = d.given.map((r) => card(r, true)).join("")
      || '<p class="empty">You have not reviewed anyone yet.</p>';
    $("received-list").innerHTML = d.received.map((r) => card(r, false)).join("")
      || '<p class="empty">No reviews about you yet.</p>';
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
    document.querySelectorAll("[data-star]").forEach((b) => {
      const on = Number(b.dataset.star) <= n;
      b.classList.toggle("is-on", on);
      b.setAttribute("aria-checked", String(Number(b.dataset.star) === n));
    });
  }

  function openDialog({ edit, title, summary, rating, comment }) {
    state.edit = edit;
    $("review-eyebrow").textContent = edit.reviewId ? "EDIT REVIEW" : "RATE SESSION";
    $("review-title").textContent = title;
    $("review-summary").innerHTML = summary;
    $("review-comment").value = comment || "";
    $("review-error").textContent = "";
    setStars(rating || 0);
    $("review-dialog").showModal();
  }

  document.querySelectorAll("[data-star]").forEach((b) => b.addEventListener("click", () => setStars(Number(b.dataset.star))));
  document.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", () => b.closest("dialog").close()));

  document.addEventListener("click", (e) => {
    const rate = e.target.closest("[data-rate]");
    const edit = e.target.closest("[data-edit]");
    if (rate) {
      const t = state.data.to_rate.find((x) => x.session_id === Number(rate.dataset.rate));
      const label = state.data.role === "driver" ? "host" : "driver";
      openDialog({
        edit: { sessionId: t.session_id },
        title: `Rate ${t.other_name || `the ${label}`}`,
        summary: `${esc(t.vehicle_plate)} · slot ${esc(t.slot_code)} (${esc(t.area_name)})<br>${esc(when(t.entry_at))} → ${esc(when(t.exit_at))}`,
      });
    } else if (edit) {
      const r = state.data.given.find((x) => x.id === Number(edit.dataset.edit));
      openDialog({
        edit: { reviewId: r.id },
        title: `Your review of ${r.reviewee_name}`,
        summary: `${esc(r.vehicle_plate)} · slot ${esc(r.slot_code)} (${esc(r.area_name)})`,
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
