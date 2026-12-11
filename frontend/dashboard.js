(() => {
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
  const actions = document.getElementById("account-actions");
  const message = document.getElementById("dashboard-message");

  function link(href, label) {
    return `<a class="feature-link" href="${href}"><span>${label}</span><span aria-hidden="true">→</span></a>`;
  }

  async function start() {
    try {
      const response = await ParkingLagbeAPI.request("/api/v1/auth/me", { cache: "no-store" });
      if (!response.ok) {
        // Not signed in: the sign-in page is the start page.
        window.location.replace("auth.html?mode=login");
        return;
      }

      const { user } = await response.json();
      // Hosts and drivers each have their own panel with a sidebar.
      const panel = { host: "members/member_2/host-slots.html", driver: "driver.html",
        attendant: "attendant.html" }[user.role];
      if (panel) {
        window.location.replace(panel);
        return;
      }
      document.getElementById("welcome-copy").textContent = `Signed in as ${user.full_name} · ${user.role}.`;
      const roleContent = user.role === "admin"
        ? link("admin/vehicle-requests.html", "Vehicle approvals")
          + link("admin/users.html", "Drivers, hosts and attendants")
          + link("members/member_4/support.html", "Support tickets")
        : `<section class="dashboard-info"><h2>${esc(user.role)} account</h2><p>This account area is not set up yet.</p></section>`;
      actions.innerHTML = `${roleContent}<button class="secondary-button" id="logout-button" type="button">Log out</button>`;
      document.getElementById("logout-button").addEventListener("click", async () => {
        message.textContent = "Signing out…";
        const result = await ParkingLagbeAPI.request("/api/v1/auth/logout", { method: "POST" });
        if (result.ok) window.location.reload();
        else message.textContent = "Could not sign out. Please retry.";
      });
    } catch (error) {
      document.getElementById("welcome-copy").textContent = "The account service is unavailable.";
      message.textContent = "Check that the ParkingLagbe server is running, then refresh.";
      console.error("Account lookup failed:", error);
    }
  }
  start();
})();
