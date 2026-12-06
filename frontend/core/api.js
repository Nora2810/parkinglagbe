/* Shared API base and request helper for all frontend member modules. */
(() => {
  const query = new URLSearchParams(location.search);
  const base = query.get("api")
    || window.PARKINGLAGBE_API_BASE
    || (location.port && !["8000", "8001"].includes(location.port)
      ? "http://127.0.0.1:8000"
      : "");

  // The Parking History and My Bookings pages keep a copy of the login token in localStorage.
  // Keep it in step with the cookie login/logout done on these pages, so ONE login works everywhere.
  const TOKEN_KEY = "pl_token";
  const USER_KEY = "pl_user";

  window.ParkingLagbeAPI = {
    async request(path, options = {}) {
      const response = await fetch(`${base}${path}`, { credentials: "include", ...options });
      try {
        if (/\/auth\/logout$/.test(path)) {
          localStorage.removeItem(TOKEN_KEY);
          localStorage.removeItem(USER_KEY);
        } else if (response.ok && /\/auth\/(login|register)$/.test(path)) {
          const data = await response.clone().json();
          if (data.access_token) {
            localStorage.setItem(TOKEN_KEY, data.access_token);
            localStorage.setItem(USER_KEY, JSON.stringify(data.user));
          }
        }
      } catch (_) { /* storage blocked: the cookie still works */ }
      return response;
    },
  };
})();
