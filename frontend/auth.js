(() => {
  const loginForm = document.getElementById("login-form");
  const registerForm = document.getElementById("register-form");
  const message = document.getElementById("auth-message");
  const title = document.getElementById("auth-title");
  const loginTab = document.getElementById("login-tab");
  const registerTab = document.getElementById("register-tab");
  const params = new URLSearchParams(location.search);

  function setMode(mode) {
    const registering = mode === "register";
    loginForm.hidden = registering;
    registerForm.hidden = !registering;
    loginTab.setAttribute("aria-selected", String(!registering));
    registerTab.setAttribute("aria-selected", String(registering));
    title.textContent = registering ? "Create an account" : "Sign in";
    message.textContent = "";
  }
  loginTab.addEventListener("click", () => setMode("login"));
  registerTab.addEventListener("click", () => setMode("register"));

  function targetAfterLogin() {
    const value = params.get("next");
    return value && value.startsWith("/") && !value.startsWith("//") ? value : "index.html";
  }

  async function send(form, path, body) {
    const button = form.querySelector("button[type=submit]");
    button.disabled = true;
    message.textContent = "";
    try {
      const response = await ParkingLagbeAPI.request(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const result = response.status === 204 ? {} : await response.json();
      if (!response.ok) {
        message.textContent = typeof result.detail === "string" ? result.detail : "Please check the form and try again.";
        return;
      }
      window.location.assign(targetAfterLogin());
    } catch (error) {
      message.textContent = "Could not reach the account service. Try again.";
      console.error("Account request failed:", error);
    } finally {
      button.disabled = false;
    }
  }

  loginForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const values = new FormData(loginForm);
    send(loginForm, "/api/v1/auth/login", {
      email: values.get("email"), password: values.get("password"),
    });
  });
  registerForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const values = new FormData(registerForm);
    send(registerForm, "/api/v1/auth/register", {
      full_name: values.get("full_name"), email: values.get("email"),
      phone: values.get("phone"), password: values.get("password"),
    });
  });

  setMode(params.get("mode") === "register" ? "register" : "login");
})();
