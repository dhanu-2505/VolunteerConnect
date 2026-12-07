const statusElement = document.getElementById("connection-status");
const menuToggle = document.querySelector(".menu-toggle");
const navlinks = document.querySelector(".navlinks");

if (statusElement && !document.body.dataset.live) {
  statusElement.hidden = true;
}

if (menuToggle && navlinks) {
  menuToggle.addEventListener("click", () => {
    const open = navlinks.classList.toggle("open");
    menuToggle.setAttribute("aria-expanded", String(open));
  });
}

const profileMenu = document.querySelector(".profile-menu");
const profileTrigger = document.querySelector(".profile-trigger");
const profileDropdown = document.querySelector(".profile-dropdown");

function setProfileMenuOpen(open) {
  if (!profileMenu || !profileTrigger || !profileDropdown) return;
  profileMenu.classList.toggle("is-open", open);
  profileTrigger.setAttribute("aria-expanded", String(open));
  profileDropdown.setAttribute("aria-hidden", String(!open));
}

if (profileMenu && profileTrigger && profileDropdown) {
  profileTrigger.addEventListener("click", () => {
    setProfileMenuOpen(profileTrigger.getAttribute("aria-expanded") !== "true");
  });
  document.addEventListener("click", (event) => {
    if (!profileMenu.contains(event.target)) setProfileMenuOpen(false);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && profileTrigger.getAttribute("aria-expanded") === "true") {
      setProfileMenuOpen(false);
      profileTrigger.focus();
    }
  });
  profileDropdown.querySelectorAll("a, button").forEach((item) => {
    item.addEventListener("click", () => setProfileMenuOpen(false));
  });
}

const savedTheme = localStorage.getItem("vc-theme");
if (savedTheme === "light") document.body.classList.add("light");
document.querySelectorAll(".theme-toggle").forEach((button) => {
  button.addEventListener("click", () => {
    document.body.classList.toggle("light");
    localStorage.setItem("vc-theme", document.body.classList.contains("light") ? "light" : "dark");
  });
});

document.querySelectorAll(".toast-message button").forEach((button) => {
  button.addEventListener("click", () => button.closest(".toast-message").remove());
});

const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
const observer = new IntersectionObserver((entries) => {
  entries.forEach((entry) => {
    if (entry.isIntersecting) {
      entry.target.classList.add("visible");
      observer.unobserve(entry.target);
    }
  });
}, {threshold: .12});
document.querySelectorAll(".reveal").forEach((element) => observer.observe(element));

document.querySelectorAll("[data-count]").forEach((element) => {
  const target = Number(element.dataset.count || 0);
  if (reduceMotion) {
    element.textContent = target.toLocaleString();
    return;
  }
  const duration = 900;
  const started = performance.now();
  function update(now) {
    const progress = Math.min((now - started) / duration, 1);
    element.textContent = Math.round(target * (1 - Math.pow(1 - progress, 3))).toLocaleString();
    if (progress < 1) requestAnimationFrame(update);
  }
  requestAnimationFrame(update);
});

document.querySelectorAll("[data-password-toggle]").forEach((button) => {
  button.addEventListener("click", () => {
    const input = button.closest(".password-wrap").querySelector("input");
    input.type = input.type === "password" ? "text" : "password";
    button.innerHTML = input.type === "password" ? '<i class="bi bi-eye"></i>' : '<i class="bi bi-eye-slash"></i>';
  });
});

const passwordInput = document.querySelector("[data-password-strength]");
if (passwordInput) {
  const meter = passwordInput.closest("form").querySelector(".strength");
  passwordInput.addEventListener("input", () => {
    const value = passwordInput.value;
    let score = 0;
    if (value.length >= 8) score++;
    if (/[A-Z]/.test(value) && /[a-z]/.test(value)) score++;
    if (/\d/.test(value)) score++;
    if (/[^A-Za-z0-9]/.test(value)) score++;
    meter.dataset.strength = String(score);
  });
}

document.querySelectorAll(".data-chart").forEach((chart) => {
  const bars = [...chart.querySelectorAll("[data-value]")];
  const maximum = Math.max(...bars.map((bar) => Number(bar.dataset.value || 0)), 1);
  bars.forEach((bar) => {
    requestAnimationFrame(() => {
      bar.style.width = `${Math.max((Number(bar.dataset.value || 0) / maximum) * 100, 3)}%`;
    });
  });
});

const modal = document.createElement("div");
modal.className = "shift-modal";
modal.innerHTML = '<div class="shift-modal-card"><div class="section-head" style="margin-bottom:12px"><h3 id="shift-modal-title"></h3><button type="button" class="icon-button" data-modal-close aria-label="Close"><i class="bi bi-x"></i></button></div><p class="muted" id="shift-modal-event"></p><p id="shift-modal-zone"></p><p id="shift-modal-time"></p><span class="status open" id="shift-modal-seats"></span></div>';
document.body.appendChild(modal);
document.querySelectorAll("[data-shift-title]").forEach((button) => {
  button.addEventListener("click", () => {
    document.getElementById("shift-modal-title").textContent = button.dataset.shiftTitle;
    document.getElementById("shift-modal-event").textContent = button.dataset.shiftEvent;
    document.getElementById("shift-modal-zone").textContent = `Zone: ${button.dataset.shiftZone}`;
    document.getElementById("shift-modal-time").textContent = button.dataset.shiftTime;
    document.getElementById("shift-modal-seats").textContent = `${button.dataset.shiftSeats} seats`;
    modal.classList.add("open");
  });
});
modal.addEventListener("click", (event) => {
  if (event.target === modal || event.target.closest("[data-modal-close]")) modal.classList.remove("open");
});

const calendarGrid = document.querySelector(".calendar-grid[data-calendar-month]");
if (calendarGrid) {
  const cells = [...calendarGrid.querySelectorAll(".calendar-day")];
  const viewButtons = document.querySelectorAll("[data-calendar-view]");
  function setCalendarView(view) {
    viewButtons.forEach((button) => button.classList.toggle("active", button.dataset.calendarView === view));
    calendarGrid.dataset.view = view;
    const currentDay = calendarGrid.dataset.calendarMonth === new Date().toISOString().slice(0, 7)
      ? Number(calendarGrid.dataset.today)
      : Number(cells.find((cell) => Number(cell.dataset.day) > 0)?.dataset.day || 1);
    const selectedCell = cells.find((cell) => Number(cell.dataset.day) === currentDay);
    const selectedWeek = selectedCell ? selectedCell.dataset.week : "0";
    cells.forEach((cell) => {
      const visible = view === "month"
        || (view === "week" && cell.dataset.week === selectedWeek)
        || (view === "day" && Number(cell.dataset.day) === currentDay);
      cell.hidden = !visible;
    });
  }
  viewButtons.forEach((button) => button.addEventListener("click", () => setCalendarView(button.dataset.calendarView)));
  setCalendarView("month");
}

let inFlight = false;
async function pollDashboard() {
  if (inFlight || !document.body.dataset.live) return;
  inFlight = true;
  try {
    const response = await fetch("/api/live-dashboard/", {headers: {"X-Requested-With": "XMLHttpRequest"}});
    if (!response.ok) throw new Error("Live update failed");
    const data = await response.json();
    Object.entries(data).forEach(([key, value]) => {
      document.querySelectorAll(`[data-live-value="${key}"]`).forEach((element) => element.textContent = value);
    });
    (data.shift_availability || []).forEach((shift) => {
      document.querySelectorAll(`[data-live-seat="${shift.id}"]`).forEach((element) => {
        element.textContent = `${shift.available} / ${shift.capacity}`;
      });
      document.querySelectorAll(`[data-shift-signup="${shift.id}"]`).forEach((button) => {
        button.disabled = shift.available === 0 || shift.status === "cancelled";
      });
    });
    if (window.refreshDashboardCharts && data.chart_data) window.refreshDashboardCharts(data.chart_data);
    if (statusElement) {
      statusElement.textContent = `Live · ${new Date(data.timestamp).toLocaleTimeString()}`;
      statusElement.className = "connection-status live";
    }
  } catch (error) {
    if (statusElement) {
      statusElement.textContent = "Live data unavailable";
      statusElement.className = "connection-status error";
    }
  } finally {
    inFlight = false;
  }
}
if (document.body.dataset.live) {
  pollDashboard();
  setInterval(pollDashboard, 10000);
}
