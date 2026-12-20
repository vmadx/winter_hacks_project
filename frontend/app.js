const REGULAR_ITEMS = [
  { key: "tops", label: "Tops · daily wear", weight: 180, retention: 0.65, area: 0.65, factor: 1.0 },
  { key: "bottoms", label: "Bottoms · daily wear", weight: 350, retention: 0.62, area: 1.15, factor: 0.78 },
  { key: "office_wear", label: "Office wear", weight: 240, retention: 0.45, area: 0.8, factor: 0.95 },
  { key: "gym_wear", label: "Gym wear", weight: 110, retention: 0.35, area: 0.55, factor: 1.35 },
  { key: "undergarments", label: "Undergarments & socks", weight: 55, retention: 0.4, area: 0.22, factor: 1.15 },
  { key: "towels", label: "Towels", weight: 500, retention: 1.1, area: 1.2, factor: 0.55 },
  { key: "bedsheets", label: "Bedsheets & pillowcases", weight: 700, retention: 0.75, area: 2.2, factor: 0.65 }
];

const WINTER_ITEMS = [
  { key: "scarf", label: "Scarf", gsm: 250, area: 0.45, retention: 0.75, factor: 0.68, slow: false },
  { key: "cardigan", label: "Cardigan", gsm: 300, area: 1.5, retention: 0.8, factor: 0.52, slow: false },
  { key: "sweater", label: "Sweater / pullover", gsm: 350, area: 1.5, retention: 0.85, factor: 0.45, slow: false },
  { key: "hoodie", label: "Hoodie", gsm: 340, area: 1.7, retention: 0.8, factor: 0.48, slow: false },
  { key: "fleece_jacket", label: "Fleece jacket", gsm: 250, area: 1.8, retention: 0.55, factor: 0.82, slow: false },
  { key: "denim_jacket", label: "Denim / cotton jacket", gsm: 400, area: 1.8, retention: 0.8, factor: 0.42, slow: false },
  { key: "puffer_jacket", label: "Puffer jacket", gsm: 250, area: 2, retention: 0.55, factor: 0.32, slow: true },
  { key: "thermals", label: "Thermals", gsm: 200, area: 1.1, retention: 0.45, factor: 0.92, slow: false },
  { key: "woolen_coat", label: "Woolen coat", gsm: 500, area: 2.1, retention: 0.75, factor: 0.3, slow: true },
  { key: "blanket", label: "Blanket", gsm: 400, area: 3.2, retention: 0.85, factor: 0.28, slow: true },
  { key: "woolens", label: "Other woolens", gsm: 350, area: 1.35, retention: 0.8, factor: 0.38, slow: true }
];

const $ = (selector) => document.querySelector(selector);
const loadFields = $("#load-fields");
const winterFields = $("#winter-fields");
let weatherData = null;
let weatherLocation = null;
let lastResult = null;
let reminderTimer = null;
let toastTimer = null;
let chatBusy = false;
let pendingHoodieCount = null;

function renderLoadFields() {
  loadFields.innerHTML = REGULAR_ITEMS.map((item) => `
    <div class="load-field">
      <label for="load-${item.key}">${item.label}</label>
      <input id="load-${item.key}" name="${item.key}" type="number" min="0" max="60" value="0" inputmode="numeric" aria-label="${item.label} count">
    </div>`).join("");
  winterFields.innerHTML = WINTER_ITEMS.map((item) => `
    <div class="winter-field">
      <span class="winter-item">${item.label}</span>
      <label class="winter-control" for="gsm-${item.key}">GSM
        <input id="gsm-${item.key}" type="number" min="50" max="1000" step="10" value="${item.gsm}" aria-label="${item.label} GSM">
      </label>
      <label class="winter-control" for="count-${item.key}">Count
        <input id="count-${item.key}" type="number" min="0" max="30" value="0" inputmode="numeric" aria-label="${item.label} count">
      </label>
    </div>`).join("");
}

function showToast(message) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.add("show");
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => toast.classList.remove("show"), 3800);
}

function setLocationStatus(title, detail) {
  $("#location-title").textContent = title;
  $("#location-detail").textContent = detail;
}

async function fetchWeather(latitude, longitude) {
  const params = new URLSearchParams({
    latitude: latitude.toFixed(4),
    longitude: longitude.toFixed(4),
    hourly: "temperature_2m,relative_humidity_2m,dew_point_2m,surface_pressure,pressure_msl,wind_speed_10m,wind_direction_10m,cloud_cover,precipitation_probability,uv_index",
    daily: "sunrise,sunset,uv_index_max,precipitation_probability_max,temperature_2m_max,temperature_2m_min",
    forecast_days: "15",
    timezone: "auto"
  });
  const airParams = new URLSearchParams({
    latitude: latitude.toFixed(4),
    longitude: longitude.toFixed(4),
    hourly: "us_aqi,pm2_5,pm10",
    forecast_days: "5",
    timezone: "auto"
  });
  const [forecastResponse, airResponse] = await Promise.all([
    fetch(`https://api.open-meteo.com/v1/forecast?${params}`),
    fetch(`https://air-quality-api.open-meteo.com/v1/air-quality?${airParams}`).catch((error) => {
      console.warn("Air-quality forecast is unavailable:", error);
      return null;
    })
  ]);
  if (!forecastResponse.ok) throw new Error(`Forecast service returned ${forecastResponse.status}.`);
  const forecast = await forecastResponse.json();
  let air = null;
  if (airResponse && airResponse.ok) air = await airResponse.json();
  else if (airResponse) console.warn("Air-quality forecast is unavailable:", airResponse.status);
  return { ...forecast, air_quality: air };
}

async function locateUser() {
  if (!navigator.geolocation) {
    setLocationStatus("Location isn’t available in this browser", "Try opening the page in a browser with location access.");
    return;
  }
  $("#location-button").disabled = true;
  $("#location-button").textContent = "Finding you…";
  setLocationStatus("Checking your local weather…", "Waiting for location permission and the forecast.");
  try {
    const position = await new Promise((resolve, reject) => navigator.geolocation.getCurrentPosition(resolve, reject, {
      enableHighAccuracy: false, timeout: 12000, maximumAge: 300000
    }));
    weatherLocation = { latitude: position.coords.latitude, longitude: position.coords.longitude };
    try {
      localStorage.setItem("winterwasher.location", JSON.stringify(weatherLocation));
    } catch (storageError) {
      console.warn("Could not save your location on this device:", storageError);
    }
    await loadForecastForLocation(weatherLocation);
  } catch (error) {
    const message = error.code === 1 ? "Location permission was denied. Allow it in your browser and try again." :
      error.code === 3 ? "Finding your location timed out. Please try again." :
        error.message || "Could not load your forecast.";
    setLocationStatus("We couldn’t get the forecast", message);
    showToast(message);
    $("#location-button").textContent = "Try again";
  } finally {
    $("#location-button").disabled = false;
  }
}

async function loadForecastForLocation(location) {
  $("#location-button").disabled = true;
  $("#location-button").textContent = "Loading forecast…";
  setLocationStatus("Checking your local weather…", "Using the location you chose on this device.");
  try {
    weatherData = await fetchWeather(location.latitude, location.longitude);
    const currentHour = weatherData.hourly.time.findIndex((time) => new Date(time).getTime() >= Date.now() - 3600000);
    const temperature = weatherData.hourly.temperature_2m[currentHour >= 0 ? currentHour : 0];
    const region = weatherData.timezone?.replaceAll("_", " ") || "your area";
    setLocationStatus(
      `Forecast ready · ${region}`,
      `${Number.isFinite(temperature) ? `${Math.round(temperature)}°C now · ` : ""}Saved on this device so your forecast can reload.`
    );
    $("#calculate-button").disabled = false;
    $("#location-button").textContent = "Refresh weather";
  } catch (error) {
    weatherData = null;
    $("#calculate-button").disabled = true;
    throw error;
  } finally {
    $("#location-button").disabled = false;
  }
}

async function restoreSavedLocation() {
  let savedLocation;
  try {
    const stored = localStorage.getItem("winterwasher.location");
    if (!stored) return;
    savedLocation = JSON.parse(stored);
  } catch (error) {
    console.warn("Could not read the saved location from this device:", error);
    return;
  }
  if (
    !savedLocation ||
    !Number.isFinite(savedLocation.latitude) ||
    !Number.isFinite(savedLocation.longitude) ||
    Math.abs(savedLocation.latitude) > 90 ||
    Math.abs(savedLocation.longitude) > 180
  ) {
    localStorage.removeItem("winterwasher.location");
    return;
  }
  weatherLocation = savedLocation;
  try {
    await loadForecastForLocation(savedLocation);
  } catch (error) {
    setLocationStatus("We couldn’t reload your forecast", error.message || "Try refreshing the weather.");
    $("#location-button").textContent = "Try again";
  }
}

function collectLoad() {
  const regular = {};
  for (const item of REGULAR_ITEMS) regular[item.key] = Number($(`#load-${item.key}`).value) || 0;
  const winter = {};
  for (const item of WINTER_ITEMS) {
    winter[item.key] = {
      count: Number($(`#count-${item.key}`).value) || 0,
      gsm: Number($(`#gsm-${item.key}`).value) || item.gsm
    };
  }
  return {
    regular,
    winter,
    notes: $("#load-notes").value.trim(),
    balcony_direction: $("#balcony-direction").value,
    indoor_setup: $("#indoor-setup").value,
    colour: $("#colour").value,
    colourfast: $("#colourfast").checked
  };
}

async function postApi(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body)
  });
  let data;
  try { data = await response.json(); } catch { throw new Error("The planning service returned an unreadable response."); }
  if (!response.ok) throw new Error(data.error || `Planning service returned ${response.status}.`);
  return data;
}

function formatHours(hours) {
  if (hours == null || !Number.isFinite(hours)) return "—";
  if (hours < 1) return "Under 1 hr";
  const whole = Math.floor(hours);
  const mins = Math.round((hours - whole) * 60 / 15) * 15;
  return mins >= 60 ? `${whole + 1} hrs` : mins ? `${whole}h ${mins}m` : `${whole} hrs`;
}

function formatClock(dateString) {
  if (!dateString) return "—";
  const date = new Date(dateString);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" }).format(date);
}

function renderResult(result) {
  lastResult = result;
  $("#results-panel").hidden = false;
  $("#verdict-title").textContent = result.verdict.title;
  $("#verdict-badge").textContent = result.verdict.label;
  $("#verdict-badge").classList.toggle("indoor", result.verdict.type === "indoor");
  $("#result-summary").textContent = result.summary;
  $("#drying-time").textContent = formatHours(result.estimated_hours);
  $("#best-window").textContent = result.best_window ? `${formatClock(result.best_window.start)} – ${formatClock(result.best_window.end)}` : "No good window";
  $("#window-quality").textContent = result.best_window ? `${result.best_window.hours} useful forecast hours` : "Consider a different day";
  $("#bring-in-time").textContent = formatClock(result.bring_in_at);
  $("#split-plan").textContent = result.split_plan;
  $("#conditions").textContent = result.conditions;
  $("#indoor-estimate").textContent = result.indoor_estimate;
  $("#planner-range").textContent = `NEXT ${result.planner.days} DAYS`;
  $("#planner-caption").textContent = result.planner.days === 14
    ? "We looked two weeks ahead for a brighter bedsheet day."
    : "The best forecast days for this load.";
  $("#day-list").innerHTML = result.planner.recommendations.map((day, index) => `
    <li class="day-row${index === 0 ? " best-day" : ""}">
      <span class="day-name">${escapeHtml(day.label)}</span>
      <span class="day-condition">${escapeHtml(day.conditions)}</span>
      <span class="day-hours">${formatHours(day.estimated_hours)}</span>
    </li>`).join("") || '<li class="day-row">No forecast days available.</li>';
  $("#advice-list").innerHTML = result.advice.map((advice) => `<div class="advice-item">${escapeHtml(advice)}</div>`).join("");
  $("#results-panel").scrollIntoView({ behavior: "smooth", block: "start" });
  scheduleReminder(result.bring_in_at);
}

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (char) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[char]);
}

function addMessage(text, sender) {
  const message = document.createElement("div");
  message.className = `message ${sender === "user" ? "user-message" : "assistant-message"}`;
  const paragraph = document.createElement("p");
  paragraph.textContent = text;
  const time = document.createElement("span");
  time.className = "message-time";
  time.textContent = sender === "user" ? "You" : "WinterWasher";
  message.append(paragraph, time);
  $("#chat-messages").append(message);
  $("#chat-messages").scrollTop = $("#chat-messages").scrollHeight;
}

async function sendChat(text, showUserMessage = true) {
  if (chatBusy || !text.trim()) return;
  if (showUserMessage) addMessage(text, "user");
  if (pendingHoodieCount !== null && (/^(yes|y|sure|confirm|please|go ahead)\b/i.test(text.trim()) || /^(add them|add the hoodies)[.! ]*$/i.test(text.trim()))) {
    const count = pendingHoodieCount;
    pendingHoodieCount = null;
    $("#count-hoodie").value = count;
    addMessage(`Done — I’ve set the hoodie count to ${count}. I’ll update your estimate now.`, "assistant");
    $("#laundry-form").requestSubmit();
    return;
  }
  if (pendingHoodieCount !== null && /^(no|n|no thanks|keep it|leave it)\b/i.test(text.trim())) {
    pendingHoodieCount = null;
    addMessage("No problem — I’ve left the form as it was. Your current plan uses the counts you entered.", "assistant");
    return;
  }
  chatBusy = true;
  $("#chat-status").textContent = "Thinking about your forecast…";
  $("#chat-send").disabled = true;
  try {
    const response = await postApi("/api/chat", {
      message: text,
      load: collectLoad(),
      weather: weatherData,
      result: lastResult
    });
    addMessage(response.reply, "assistant");
    $("#chat-status").textContent = response.mode === "bedrock"
      ? "Phrased with Bedrock"
      : response.mode && response.mode.startsWith("deterministic (Bedrock unavailable")
        ? "Bedrock unavailable · using deterministic advice"
        : "Deterministic advice";
  } catch (error) {
    addMessage(`I couldn’t reach the advice service just now: ${error.message} You can still use the drying plan above.`, "assistant");
  } finally {
    chatBusy = false;
    if ($("#chat-status").textContent === "Thinking about your forecast…") {
      $("#chat-status").textContent = "Here when you need me";
    }
    $("#chat-send").disabled = false;
  }
}

function scheduleReminder(bringInAt) {
  window.clearTimeout(reminderTimer);
  const button = $("#reminder-button");
  button.textContent = "Set reminder";
  if (!bringInAt) return;
  const when = new Date(bringInAt).getTime();
  if (!Number.isFinite(when) || when <= Date.now()) {
    button.textContent = "No reminder needed";
    return;
  }
  button.onclick = async () => {
    if (!("Notification" in window)) {
      showToast("Browser notifications aren’t supported here.");
      return;
    }
    let permission = Notification.permission;
    if (permission === "default") permission = await Notification.requestPermission();
    if (permission !== "granted") {
      showToast("Allow notifications in your browser to set a reminder.");
      return;
    }
    const reminderAt = when;
    if (reminderAt <= Date.now()) {
      showToast("It’s nearly time to bring the laundry in.");
      new Notification("WinterWasher", { body: "Bring your laundry in soon; evening air gets damp." });
      return;
    }
    window.clearTimeout(reminderTimer);
    reminderTimer = window.setTimeout(() => {
      new Notification("WinterWasher · bring it in", {
        body: "Bring your laundry in now, before the evening air gets damp."
      });
      button.textContent = "Reminder set";
    }, reminderAt - Date.now());
    button.textContent = "Reminder set";
    showToast("All set. Keep this tab open and we’ll remind you 45 minutes before sunset.");
  };
}

async function calculate(event) {
  event.preventDefault();
  const error = $("#form-error");
  error.hidden = true;
  if (!weatherData) {
    error.textContent = "First, use your location so we can build a plan from today’s forecast.";
    error.hidden = false;
    return;
  }
  const load = collectLoad();
  const totalItems = Object.values(load.regular).reduce((sum, count) => sum + count, 0) +
    Object.values(load.winter).reduce((sum, item) => sum + item.count, 0);
  if (!totalItems) {
    error.textContent = "Add at least one item to your wash before calculating.";
    error.hidden = false;
    return;
  }
  const button = $("#calculate-button");
  button.disabled = true;
  button.querySelector("span:first-child").textContent = "Checking the forecast…";
  try {
    const result = await postApi("/api/calculate", { weather: weatherData, load });
    renderResult(result);
    const hoodieNote = load.notes.match(/\b(\d+)\s+hoodies?\b/i);
    pendingHoodieCount = hoodieNote && Number(hoodieNote[1]) > load.winter.hoodie.count
      ? Number(hoodieNote[1])
      : null;
    const opening = `I’ve made a plan for your ${totalItems}-item load. ${result.summary} ${result.advice[0] || ""}`;
    sendChat(opening, false);
  } catch (apiError) {
    error.textContent = `We couldn’t calculate your plan: ${apiError.message} Please try again.`;
    error.hidden = false;
  } finally {
    button.disabled = false;
    button.querySelector("span:first-child").textContent = "Build my drying plan";
  }
}

renderLoadFields();
$("#location-button").addEventListener("click", locateUser);
$("#laundry-form").addEventListener("submit", calculate);
$("#chat-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = $("#chat-input");
  const text = input.value.trim();
  if (text) {
    input.value = "";
    sendChat(text);
  }
});
document.querySelectorAll(".suggestion-chip").forEach((button) => {
  button.addEventListener("click", () => {
    if (!weatherData) {
      showToast("Check your location first, then I can tailor an answer to your forecast.");
      return;
    }
    sendChat(button.dataset.question);
  });
});
restoreSavedLocation();
