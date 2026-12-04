/* Shared API base and request helper for all frontend member modules. */
(() => {
  const query = new URLSearchParams(location.search);
  const base = query.get("api")
    || window.PARKINGLAGBE_API_BASE
    || (location.port && location.port !== "8000" ? "http://127.0.0.1:8000" : "");

  window.ParkingLagbeAPI = {
    request(path, options = {}) {
      return fetch(`${base}${path}`, options);
    },
  };
})();
