(() => {
  const loginForm = document.getElementById("login-form");
  const registerForm = document.getElementById("register-form");
  const alertBox = document.getElementById("auth-message");
  const title = document.getElementById("auth-title");
  const subtitle = document.getElementById("auth-subtitle");
  const loginTab = document.getElementById("login-tab");
  const registerTab = document.getElementById("register-tab");
  const params = new URLSearchParams(location.search);

  const COPY = {
    login: { title: "Welcome back", subtitle: "Sign in to manage your parking.", page: "Sign in" },
    register: { title: "Create your account", subtitle: "Choose the kind of account you need.", page: "Create account" },
  };
  const ROLE_SUBTITLE = {
    driver: "Register as a driver to find and book parking.",
    host: "Register as a host to list and manage your parking slots.",
  };
  const ROLE_BUTTON = { driver: "Create driver account", host: "Create host account" };

  function selectedRole() {
    return registerForm.elements.role.value === "host" ? "host" : "driver";
  }
  function showRole() {
    const role = selectedRole();
    subtitle.textContent = ROLE_SUBTITLE[role];
    registerForm.querySelector("button[type=submit]").textContent = ROLE_BUTTON[role];
  }
  registerForm.addEventListener("change", (event) => {
    if (event.target.name === "role") showRole();
  });

  /* ------------------------------------------------------------ mode switch */

  function setMode(mode, { focus = false } = {}) {
    const registering = mode === "register";
    const copy = COPY[registering ? "register" : "login"];
    // Never carry typed data or errors from one form into the other.
    resetForm(registering ? loginForm : registerForm);
    loginForm.hidden = registering;
    registerForm.hidden = !registering;
    loginTab.setAttribute("aria-selected", String(!registering));
    registerTab.setAttribute("aria-selected", String(registering));
    title.textContent = copy.title;
    subtitle.textContent = copy.subtitle;
    document.title = `${copy.page} | ParkingLagbe`;
    showAlert("");
    params.set("mode", registering ? "register" : "login");
    history.replaceState(null, "", `${location.pathname}?${params}`);
    if (registering) {
      const wanted = params.get("role") === "host" ? "host" : "driver";
      registerForm.querySelector(`input[name=role][value=${wanted}]`).checked = true;
      showRole();
    }
    if (focus) (registering ? registerForm : loginForm).querySelector("input:checked, input").focus();
  }
  loginTab.addEventListener("click", () => setMode("login", { focus: true }));
  registerTab.addEventListener("click", () => setMode("register", { focus: true }));
  document.querySelectorAll("[data-mode]").forEach((button) => {
    button.addEventListener("click", () => setMode(button.dataset.mode, { focus: true }));
  });

  /* ------------------------------------------------------------- helpers */

  function showAlert(text, kind = "error") {
    alertBox.textContent = text;
    alertBox.hidden = !text;
    alertBox.classList.toggle("is-success", kind === "success");
  }

  function setFieldError(form, name, text) {
    const input = form.elements[name];
    const slot = form.querySelector(`[data-error-for="${name}"]`);
    if (slot) slot.textContent = text || "";
    if (input) {
      if (text) input.setAttribute("aria-invalid", "true");
      else input.removeAttribute("aria-invalid");
      if (slot) {
        slot.id = slot.id || `${form.id}-${name}-error`;
        if (text) input.setAttribute("aria-errormessage", slot.id);
        else input.removeAttribute("aria-errormessage");
      }
    }
  }

  function resetForm(form) {
    form.reset();
    if (form.id === "login-form") { // back to email sign-in
      document.getElementById("login-email-field").hidden = false;
      document.getElementById("login-phone-field").hidden = true;
    }
    form.querySelectorAll("[data-error-for]").forEach((slot) => setFieldError(form, slot.dataset.errorFor, ""));
    form.querySelectorAll(".auth-reveal").forEach((button) => {
      button.previousElementSibling.type = "password";
      button.textContent = "Show";
      button.setAttribute("aria-label", "Show password");
      button.setAttribute("aria-pressed", "false");
    });
    const meter = form.querySelector(".auth-strength");
    if (meter) {
      meter.dataset.level = "0";
      document.getElementById("password-strength-label").textContent =
        "Use at least 10 characters. Mixing letters, numbers and symbols makes it stronger.";
    }
  }

  function clearErrors(form) {
    form.querySelectorAll("[data-error-for]").forEach((slot) => setFieldError(form, slot.dataset.errorFor, ""));
    showAlert("");
  }

  function showErrors(form, errors) {
    let first = null;
    for (const [name, text] of Object.entries(errors)) {
      setFieldError(form, name, text);
      first = first || form.elements[name];
    }
    first?.focus();
    return Boolean(first);
  }

  // Clear a field's error as soon as the user edits it.
  [loginForm, registerForm].forEach((form) => {
    form.addEventListener("input", (event) => {
      if (event.target.name) setFieldError(form, event.target.name, "");
    });
  });

  // Show / hide password.
  document.querySelectorAll(".auth-reveal").forEach((button) => {
    button.addEventListener("click", () => {
      const input = button.previousElementSibling;
      const reveal = input.type === "password";
      input.type = reveal ? "text" : "password";
      button.textContent = reveal ? "Hide" : "Show";
      button.setAttribute("aria-label", reveal ? "Hide password" : "Show password");
      button.setAttribute("aria-pressed", String(reveal));
      input.focus();
    });
  });

  // Password strength meter (guidance only; the server enforces the rules).
  const strength = registerForm.querySelector(".auth-strength");
  const strengthLabel = document.getElementById("password-strength-label");
  const STRENGTH_TEXT = ["", "Weak password.", "Fair password.", "Good password.", "Strong password."];
  registerForm.elements.password.addEventListener("input", (event) => {
    const value = event.target.value;
    let level = 0;
    if (value.length) {
      level = 1;
      if (value.length >= 10) level += 1;
      if (/[a-z]/.test(value) && /[A-Z]/.test(value)) level += 0.5;
      if (/\d/.test(value)) level += 0.5;
      if (/[^A-Za-z0-9]/.test(value)) level += 0.5;
      if (value.length >= 14) level += 0.5;
      level = value.length < 10 ? 1 : Math.min(4, Math.floor(level));
    }
    strength.dataset.level = String(level);
    strengthLabel.textContent = level
      ? `${STRENGTH_TEXT[level]}${value.length < 10 ? ` ${10 - value.length} more character${10 - value.length === 1 ? "" : "s"} needed.` : ""}`
      : "Use at least 10 characters. Mixing letters, numbers and symbols makes it stronger.";
  });

  const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
  const utf8Length = (text) => new TextEncoder().encode(text).length;

  // Attendants sign in with the phone number their host registered.
  const loginByPhone = () => loginForm.elements.method.value === "phone";
  loginForm.addEventListener("change", (event) => {
    if (event.target.name !== "method") return;
    const phone = loginByPhone();
    document.getElementById("login-email-field").hidden = phone;
    document.getElementById("login-phone-field").hidden = !phone;
    setFieldError(loginForm, "email", "");
    setFieldError(loginForm, "phone", "");
    showAlert("");
    (phone ? loginForm.elements.phone : loginForm.elements.email).focus();
  });

  function validateLogin(values) {
    const errors = {};
    if ("phone" in values) {
      if (!/^(\+?880|0)1[3-9]\d{8}$/.test(values.phone.replace(/[\s()-]/g, ""))) {
        errors.phone = "Enter a Bangladeshi mobile number, e.g. 01712345678.";
      }
    } else if (!EMAIL_RE.test(values.email)) errors.email = "Enter a valid email address.";
    if (!values.password) errors.password = "Enter your password.";
    return errors;
  }

  function validateRegister(values) {
    const errors = {};
    if (values.full_name.length < 2) errors.full_name = "Enter your full name.";
    if (!EMAIL_RE.test(values.email)) errors.email = "Enter a valid email address.";
    if (values.phone.replace(/[^\d]/g, "").length < 7) errors.phone = "Enter a valid phone number.";
    if (!/^(\d{10}|\d{13}|\d{17})$/.test(values.nid_no)) errors.nid_no = "NID number must be 10, 13 or 17 digits.";
    if (values.password.length < 10) errors.password = "Password must be at least 10 characters.";
    else if (utf8Length(values.password) > 72) errors.password = "Password is too long (max 72 bytes).";
    if (values.confirm_password !== values.password) errors.confirm_password = "Passwords do not match.";
    return errors;
  }

  // FastAPI 422 responses list errors with a "loc" ending in the field name.
  function serverFieldErrors(detail) {
    const errors = {};
    if (!Array.isArray(detail)) return errors;
    for (const item of detail) {
      const field = item.loc?.[item.loc.length - 1];
      if (typeof field === "string") errors[field] = (item.msg || "Invalid value.").replace(/^Value error, /, "");
    }
    return errors;
  }

  function targetAfterLogin(user) {
    const value = params.get("next");
    if (value && value.startsWith("/") && !value.startsWith("//")) return value;
    return { host: "members/member_2/host-slots.html", driver: "driver.html", attendant: "attendant.html" }[user?.role]
      || "index.html";
  }

  /* ------------------------------------------------------------- submit */

  async function send(form, path, body) {
    const button = form.querySelector("button[type=submit]");
    const label = button.textContent;
    button.disabled = true;
    button.textContent = button.dataset.busyLabel || label;
    try {
      const response = await ParkingLagbeAPI.request(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const result = response.status === 204 ? {} : await response.json().catch(() => ({}));
      if (!response.ok) {
        const fieldErrors = serverFieldErrors(result.detail);
        if (!showErrors(form, fieldErrors)) {
          showAlert(typeof result.detail === "string" ? result.detail
            : response.status >= 500 ? "Something went wrong on the server. Please try again in a moment."
              : "Please check the form and try again.");
        }
        return;
      }
      showAlert(form === registerForm ? "Account created. Taking you in…" : "Signed in. Redirecting…", "success");
      window.location.assign(targetAfterLogin(result.user));
    } catch (error) {
      showAlert("We couldn't reach the account service. Check your connection and try again.");
      console.error("Account request failed:", error);
    } finally {
      button.disabled = false;
      button.textContent = label;
    }
  }

  loginForm.addEventListener("submit", (event) => {
    event.preventDefault();
    clearErrors(loginForm);
    const password = loginForm.elements.password.value;
    const values = loginByPhone()
      ? { phone: loginForm.elements.phone.value.trim(), password }
      : { email: loginForm.elements.email.value.trim(), password };
    if (showErrors(loginForm, validateLogin(values))) return;
    send(loginForm, loginByPhone() ? "/api/v1/auth/attendant-login" : "/api/v1/auth/login", values);
  });

  registerForm.addEventListener("submit", (event) => {
    event.preventDefault();
    clearErrors(registerForm);
    const values = {
      full_name: registerForm.elements.full_name.value.trim(),
      email: registerForm.elements.email.value.trim(),
      phone: registerForm.elements.phone.value.trim(),
      nid_no: registerForm.elements.nid_no.value.replace(/[\s-]/g, ""),
      password: registerForm.elements.password.value,
      confirm_password: registerForm.elements.confirm_password.value,
      role: selectedRole(),
    };
    if (showErrors(registerForm, validateRegister(values))) return;
    const { confirm_password: _confirm, ...body } = values;
    send(registerForm, "/api/v1/auth/register", body);
  });

  setMode(params.get("mode") === "register" ? "register" : "login");
})();
