(() => {
  const userNode = document.getElementById("signed-in-user");
  const logoutButton = document.getElementById("logout-button");
  if (!userNode) return;

  async function initialize() {
    try {
      const response = await ParkingLagbeAPI.request("/api/v1/auth/me", { cache: "no-store" });
      if (!response.ok) {
        const target = encodeURIComponent(location.pathname);
        location.assign(`../../auth.html?mode=login&next=${target}`);
        return;
      }
      const { user } = await response.json();
      if (user.role !== "driver") { location.assign("../../index.html"); return; }
      userNode.textContent = `${user.full_name} · Driver`;
      logoutButton?.addEventListener("click", async () => {
        logoutButton.disabled = true;
        try {
          await ParkingLagbeAPI.request("/api/v1/auth/logout", { method: "POST" });
          location.assign("../../index.html");
        } finally { logoutButton.disabled = false; }
      });
    } catch (error) {
      userNode.textContent = "Account service unavailable";
      console.error("Account lookup failed:", error);
    }
  }
  initialize();
})();
