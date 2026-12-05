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
        document.getElementById("welcome-copy").textContent = "Sign in or create a driver account to continue.";
        actions.innerHTML = `${link("auth.html?mode=login", "Sign in")}${link("auth.html?mode=register", "Create a driver account")}`;
        return;
      }

      const { user } = await response.json();
      document.getElementById("welcome-copy").textContent = `Signed in as ${user.full_name} · ${user.role}.`;
      const roleContent = user.role === "driver"
        ? link("members/member_1/vehicles.html", "My vehicles")
          + link("members/member_1/prebook.html", "Pre-book a slot")
          + link("members/member_3/availability.html", "Live availability and booking")
          + link("members/member_2/auto-assign.html", "Auto-assign the nearest slot")
        : user.role === "host"
          ? link("members/member_2/host-slots.html", "Manage parking slots")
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
