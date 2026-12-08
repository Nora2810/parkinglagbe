/* Shared API base and request helper for all frontend member modules. */
(() => {
  const query = new URLSearchParams(location.search);
  const base = query.get("api")
    || window.PARKINGLAGBE_API_BASE
    || (location.port && !["8000", "8001"].includes(location.port)
      ? "http://127.0.0.1:8000"
      : "");

  window.ParkingLagbeAPI = {
    request(path, options = {}) {
      return fetch(`${base}${path}`, { credentials: "include", ...options });
    },
  };

  /* "My profile" link at the top right of every signed-in page, placed next to
     the page's own Log out button and styled like it. */
  const scriptSrc = document.currentScript && document.currentScript.src;
  const profileHref = scriptSrc ? new URL("../profile.html", scriptSrc).href : "/profile.html";
  const page = location.pathname.split("/").pop();

  function addProfileLink() {
    const logout = document.getElementById("logout-button");
    if (!logout) return false;
    if (document.querySelector("[data-profile-link]")) return true;
    const link = document.createElement("a");
    link.href = profileHref;
    link.dataset.profileLink = "";
    link.className = logout.className;
    link.textContent = "My profile";
    Object.assign(link.style, {
      textDecoration: "none", display: "inline-flex", alignItems: "center", justifyContent: "center",
    });
    logout.before(link);
    return true;
  }

  function watchForLogout() {
    if (addProfileLink()) return;
    // Some pages (the home page) add their Log out button after loading.
    const observer = new MutationObserver(() => { if (addProfileLink()) observer.disconnect(); });
    observer.observe(document.body, { childList: true, subtree: true });
  }

  if (page !== "auth.html" && page !== "profile.html") {
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", watchForLogout);
    else watchForLogout();
  }
})();
