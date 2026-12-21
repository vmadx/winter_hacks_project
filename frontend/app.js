const THICKEST_ITEMS = [
  { key: "lightweight_layer", label: "Sports wear", description: "(moisture-wicking cloth)", thickness: 0.5, gsm: 150 },
  { key: "tshirt", label: "T-shirt", thickness: 1, gsm: 180 },
  { key: "towel", label: "Towel", thickness: 2, gsm: 500 },
  { key: "jeans", label: "Jeans", thickness: 2, gsm: 350 },
  { key: "winter_shirt", label: "Winter shirt / hoodie", thickness: 2, gsm: 340 }
];

const $ = (selector) => document.querySelector(selector);
const garmentOptions = $("#garment-options");
const customItemFields = $("#custom-item-fields");
let weatherData = null;
let weatherLocation = null;
let lastResult = null;
let reminderTimer = null;
let toastTimer = null;
let chatBusy = false;
let chatHistory = [];
let hangTimeManuallySet = false;

function dateTimeLocalValue(date, timeZone) {
  let parts;
  if (timeZone) {
    try {
      parts = new Intl.DateTimeFormat("en-CA", {
        timeZone, year: "numeric", month: "2-digit", day: "2-digit",
        hour: "2-digit", minute: "2-digit", hourCycle: "h23"
      }).formatToParts(date);
    } catch (error) {
      console.warn("Could not format hang time in the forecast timezone:", error);
    }
  }
  if (parts) {
    const values = Object.fromEntries(parts.map(({ type, value }) => [type, value]));
    return `${values.year}-${values.month}-${values.day}T${values.hour}:${values.minute}`;
  }
  const pad = (value) => String(value).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function configureHangTimeInput() {
  const input = $("#hang-time");
  const timeZone = weatherData?.timezone || Intl.DateTimeFormat().resolvedOptions().timeZone;
  const nowValue = dateTimeLocalValue(new Date(), timeZone);
  input.min = nowValue;
  const times = weatherData?.hourly?.time || [];
  if (times.length) input.max = times[times.length - 1].slice(0, 16);
  $("#hang-time-zone").textContent = weatherData?.timezone?.replaceAll("_", " ") || "your local timezone";
  if (!hangTimeManuallySet) input.value = nowValue;
}

function setHangTimeToNow() {
  hangTimeManuallySet = false;
  configureHangTimeInput();
}

function getUserProfile() {
  return { job: $("#user-job").value.trim().slice(0, 120) };
}

function restoreUserProfile() {
  try {
    const saved = JSON.parse(localStorage.getItem("winterwasher.profile") || "{}");
    if (typeof saved.job === "string") $("#user-job").value = saved.job.slice(0, 120);
  } catch (error) {
    console.warn("Could not read the saved workday profile from this device:", error);
  }
}

function saveUserProfile() {
  const profile = getUserProfile();
  try {
    if (profile.job) localStorage.setItem("winterwasher.profile", JSON.stringify(profile));
    else localStorage.removeItem("winterwasher.profile");
  } catch (error) {
    console.warn("Could not save the workday profile on this device:", error);
  }
}

function appendFormattedText(container, text) {
  const fragment = document.createDocumentFragment();
  const lines = String(text || "").trim().split(/\r?\n/);
  let paragraphLines = [];
  let list = null;

  function appendInline(parent, value) {
    const markdown = /\*\*(.+?)\*\*|\*(.+?)\*/g;
    let position = 0;
    let match;
    while ((match = markdown.exec(value))) {
      parent.append(document.createTextNode(value.slice(position, match.index)));
      const formatted = document.createElement(match[1] ? "strong" : "em");
      formatted.textContent = match[1] || match[2];
      parent.append(formatted);
      position = markdown.lastIndex;
    }
    parent.append(document.createTextNode(value.slice(position)));
  }

  function flushParagraph() {
    if (!paragraphLines.length) return;
    const paragraph = document.createElement("p");
    appendInline(paragraph, paragraphLines.join(" "));
    fragment.append(paragraph);
    paragraphLines = [];
  }

  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (!line) {
      flushParagraph();
      list = null;
      continue;
    }

    const bullet = line.match(/^[*-]\s+(.+)$/);
    if (bullet) {
      flushParagraph();
      if (!list) {
        list = document.createElement("ul");
        fragment.append(list);
      }
      const item = document.createElement("li");
      appendInline(item, bullet[1]);
      list.append(item);
      continue;
    }

    list = null;
    const heading = line.match(/^(?:#{1,3}\s+|\*\*(.+?)\*\*:?\s*$)/);
    if (heading) {
      flushParagraph();
      const title = document.createElement("h3");
      title.textContent = (heading[1] || line.replace(/^#{1,3}\s+/, "")).replace(/:$/, "");
      fragment.append(title);
      continue;
    }
    paragraphLines.push(line);
  }
  flushParagraph();
  container.replaceChildren(fragment);
}

function renderFitCheck(data) {
  appendFormattedText($("#fit-check-suggestion"), data.reply);
  const telemetry = data.telemetry || {};
  const facts = [];
  if (Number.isFinite(telemetry.current_temperature_c)) facts.push(`Now ${Math.round(telemetry.current_temperature_c)}°C`);
  if (Number.isFinite(telemetry.high_today_c)) facts.push(`High ${Math.round(telemetry.high_today_c)}°C`);
  if (Number.isFinite(telemetry.overnight_low_c)) facts.push(`Overnight low ${Math.round(telemetry.overnight_low_c)}°C`);
  if (Number.isFinite(telemetry.rain_probability_next_12h_max)) {
    facts.push(`Rain ${Math.round(telemetry.rain_probability_next_12h_max)}%`);
  }
  if (Number.isFinite(telemetry.wind_speed_next_12h_max_kmh)) {
    facts.push(`Wind up to ${Math.round(telemetry.wind_speed_next_12h_max_kmh)} km/h`);
  }
  const container = $("#fit-check-telemetry");
  container.replaceChildren(...facts.map((fact) => {
    const chip = document.createElement("span");
    chip.textContent = fact;
    return chip;
  }));
  container.hidden = facts.length === 0;
  $("#fit-check-status").textContent = data.notice || (data.mode === "bedrock"
    ? "AI suggestion grounded in your local forecast."
    : "AI wardrobe advice is unavailable.");
}

function forecastWallTime(value) {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(value || "");
  if (!match) return null;
  return Date.UTC(
    Number(match[1]), Number(match[2]) - 1, Number(match[3]),
    Number(match[4]), Number(match[5])
  );
}

function buildLocalFitTelemetry() {
  const hourly = weatherData?.hourly || {};
  const nowText = dateTimeLocalValue(new Date(), weatherData?.timezone);
  const nowMs = forecastWallTime(nowText);
  if (nowMs === null) throw new Error("The current forecast-local time is invalid.");
  const times = hourly.time || [];
  const rows = times.map((value, index) => ({
    index, time: String(value).slice(0, 16), ms: forecastWallTime(value)
  })).filter((row) => row.ms !== null);
  const todayRows = rows.filter((row) => row.time.slice(0, 10) === nowText.slice(0, 10));
  const next12Hours = rows.filter((row) => row.ms >= nowMs && row.ms < nowMs + 12 * 60 * 60 * 1000);
  if (!todayRows.length || !next12Hours.length) {
    throw new Error("The current hourly forecast is unavailable.");
  }
  const numberAt = (field, index) => {
    const raw = hourly[field]?.[index];
    if (raw === null || raw === undefined || raw === "") return null;
    const value = Number(raw);
    return Number.isFinite(value) ? value : null;
  };
  const nearest = todayRows.reduce((best, row) =>
    Math.abs(row.ms - nowMs) < Math.abs(best.ms - nowMs) ? row : best
  );
  const daily = weatherData.daily || {};
  const dailyIndex = (daily.time || []).indexOf(nowText.slice(0, 10));
  const todayTemps = todayRows
    .map((row) => numberAt("temperature_2m", row.index))
    .filter((value) => value !== null);
  const rawDailyHigh = daily.temperature_2m_max?.[dailyIndex];
  const dailyHigh = rawDailyHigh === null || rawDailyHigh === undefined || rawDailyHigh === ""
    ? null
    : Number(rawDailyHigh);
  const highToday = Number.isFinite(dailyHigh)
    ? dailyHigh
    : todayTemps.length ? Math.max(...todayTemps) : null;
  const midnight = Date.UTC(
    new Date(nowMs).getUTCFullYear(),
    new Date(nowMs).getUTCMonth(),
    new Date(nowMs).getUTCDate()
  );
  const nowHour = new Date(nowMs).getUTCHours();
  const nightStart = nowHour < 7 ? nowMs : Math.max(nowMs, midnight + 18 * 60 * 60 * 1000);
  const nightEnd = midnight + (nowHour < 7 ? 7 : 31) * 60 * 60 * 1000;
  const nightTemps = rows
    .filter((row) => row.ms >= nightStart && row.ms < nightEnd)
    .map((row) => numberAt("temperature_2m", row.index))
    .filter((value) => value !== null);
  const valuesFor = (field) => next12Hours
    .map((row) => numberAt(field, row.index))
    .filter((value) => value !== null);
  const rain = valuesFor("precipitation_probability");
  const wind = valuesFor("wind_speed_10m");
  const telemetry = {
    current_temperature_c: numberAt("temperature_2m", nearest.index),
    high_today_c: highToday,
    overnight_low_c: nightTemps.length ? Math.min(...nightTemps) : null,
    rain_probability_next_12h_max: rain.length ? Math.max(...rain) : null,
    wind_speed_next_12h_max_kmh: wind.length ? Math.max(...wind) : null
  };

  return telemetry;
}

async function updateFitCheck() {
  if (!weatherData) {
    $("#fit-check-status").textContent = "Check your location first to get a fit check.";
    return;
  }
  const button = $("#fit-check-button");
  button.disabled = true;
  button.textContent = "Checking the forecast…";
  $("#fit-check-suggestion").textContent = "Updating today’s fit check from your local forecast…";
  $("#fit-check-telemetry").hidden = true;
  $("#fit-check-status").textContent = "Reading today’s temperature, rain and wind forecast…";
  try {
    const fitCheck = await postApi("/api/fit-check", {
      weather: weatherData,
      user_profile: getUserProfile(),
      local_now: dateTimeLocalValue(new Date(), weatherData.timezone)
    });
    renderFitCheck(fitCheck);
  } catch (error) {
    console.warn("AI fit check unavailable; showing forecast telemetry without a recommendation:", error);
    try {
      renderFitCheck({
        reply: "The AI fit-check service is unavailable. Forecast readings are shown below; no wardrobe recommendation was generated.",
        mode: "unavailable",
        telemetry: buildLocalFitTelemetry(),
        notice: `Fit-check AI unavailable: ${error.message}`
      });
    } catch (telemetryError) {
      $("#fit-check-suggestion").textContent = "The AI fit-check service is unavailable, and local forecast readings could not be summarized.";
      $("#fit-check-telemetry").hidden = true;
      $("#fit-check-status").textContent = `Fit check unavailable: ${error.message}; telemetry error: ${telemetryError.message}`;
    }
  } finally {
    button.disabled = false;
    button.textContent = "Update fit check";
  }
}

function renderGarmentOptions() {
  const presets = THICKEST_ITEMS.map((item) => `
    <label class="garment-option">
      <input class="visually-hidden" type="radio" name="thickest-item" value="${item.key}">
      <span class="garment-option-card">
        <strong>${item.label}</strong>
        ${item.description ? `<small class="garment-option-description">${item.description}</small>` : ""}
        <span>${item.thickness} mm</span>
        <small>(≈${item.gsm} g/m²)</small>
      </span>
    </label>`).join("");
  garmentOptions.innerHTML = `${presets}
    <label class="garment-option">
      <input class="visually-hidden" type="radio" name="thickest-item" value="other">
      <span class="garment-option-card">
        <strong>Other item</strong>
        <span>Enter thickness</span>
        <small>Custom GSM</small>
      </span>
    </label>`;

  garmentOptions.addEventListener("change", (event) => {
    const isCustom = event.target.value === "other";
    customItemFields.hidden = !isCustom;
    for (const input of customItemFields.querySelectorAll("input")) {
      input.disabled = !isCustom;
    }
    $("#custom-item-name").required = isCustom;
    $("#custom-item-thickness").required = isCustom;
  });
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
    configureHangTimeInput();
    const currentHour = weatherData.hourly.time.findIndex((time) => new Date(time).getTime() >= Date.now() - 3600000);
    const temperature = weatherData.hourly.temperature_2m[currentHour >= 0 ? currentHour : 0];
    const region = weatherData.timezone?.replaceAll("_", " ") || "your area";
    setLocationStatus(
      `Forecast ready · ${region}`,
      `${Number.isFinite(temperature) ? `${Math.round(temperature)}°C now · ` : ""}Saved on this device so your forecast can reload.`
    );
    $("#calculate-button").disabled = false;
    $("#fit-check-button").disabled = false;
    $("#location-button").textContent = "Refresh weather";
    updateFitCheck();
  } catch (error) {
    weatherData = null;
    $("#calculate-button").disabled = true;
    $("#fit-check-button").disabled = true;
    $("#fit-check-suggestion").textContent = "Share your local forecast for a weather-aware outfit suggestion.";
    $("#fit-check-telemetry").hidden = true;
    $("#fit-check-status").textContent = "Waiting for local weather.";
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
  const selected = $('input[name="thickest-item"]:checked');
  const load = {
    balcony_direction: $("#balcony-direction").value,
    indoor_setup: $("#indoor-setup").value,
    colour: $("#colour").value,
    colourfast: $("#colourfast").checked,
    hang_at: $("#hang-time").value
  };
  if (!selected) return load;

  if (selected.value === "other") {
    const label = $("#custom-item-name").value.trim();
    const thickness = Number($("#custom-item-thickness").value);
    const gsm = Number($("#custom-item-gsm").value || 0);
    if (label && Number.isFinite(thickness) && thickness >= 0.1 && thickness <= 20) {
      load.thickest_item = { key: "other", label, thickness_mm: thickness, gsm };
    }
  } else {
    const item = THICKEST_ITEMS.find((candidate) => candidate.key === selected.value);
    if (item) {
      load.thickest_item = {
        key: item.key,
        label: item.label,
        thickness_mm: item.thickness,
        gsm: item.gsm
      };
    }
  }
  return load;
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
  $("#drying-time").textContent = result.estimated_hours_capped
    ? `${formatHours(result.estimated_hours)}+`
    : formatHours(result.estimated_hours);
  $("#estimated-finish").textContent = result.estimated_finish_label || "—";
  $("#finish-note").textContent = result.estimated_finish_at
    ? "local forecast date and time"
    : result.estimated_finish_label
      ? "forecast ends before it dries"
      : "finish time unavailable";
  $("#best-window").textContent = result.best_window ? `${formatClock(result.best_window.start)} – ${formatClock(result.best_window.end)}` : "No good window";
  $("#window-quality").textContent = result.best_window ? `${result.best_window.hours} useful forecast hours` : "Consider a different day";
  $("#bring-in-time").textContent = result.bring_in_at
    ? formatClock(result.bring_in_at)
    : "Keep indoors";
  $("#bring-in-note").textContent = result.bring_in_note || "No outdoor cutoff recommended.";
  $("#split-plan").textContent = result.split_plan;
  $("#conditions").textContent = result.conditions;
  $("#wind-summary").textContent = result.wind_summary
    || (result.wind_summary_error
      ? `AI wind summary unavailable: ${result.wind_summary_error}`
      : "AI wind summary unavailable.");
  $("#indoor-estimate").textContent = result.indoor_estimate;
  $("#planner-range").textContent = `NEXT ${result.planner.days} DAYS`;
  $("#planner-caption").textContent = result.planner.days === 14
    ? "We looked two weeks ahead for a brighter day for this item."
    : result.verdict.type === "indoor"
      ? "Future-day estimates assume outdoor drying; today’s plan is indoors due to current conditions."
      : "Forecast days are in date order; the selected thickest item guides each time estimate.";
  const recommendations = result.planner.recommendations || [];
  $("#day-list").innerHTML = recommendations.map((day) => {
    const timeLabel = day.estimated_hours_capped
      ? `${formatHours(day.estimated_hours)}+`
      : formatHours(day.estimated_hours);
    return `
      <li class="day-row${day.is_best_day ? " best-day" : ""}">
        <div class="day-row-main">
          <span class="day-name">${escapeHtml(day.label)}</span>
          <span class="day-condition">${escapeHtml(day.conditions)}</span>
          <span class="day-hours">${timeLabel}</span>
        </div>
      </li>`;
  }).join("") || '<li class="day-row">No forecast days available.</li>';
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
  const content = document.createElement(sender === "user" ? "p" : "div");
  if (sender === "user") {
    content.textContent = text;
  } else {
    content.className = "message-copy";
    appendFormattedText(content, text);
  }
  const time = document.createElement("span");
  time.className = "message-time";
  time.textContent = sender === "user" ? "You" : "WinterWasher";
  message.append(content, time);
  $("#chat-messages").append(message);
  $("#chat-messages").scrollTop = $("#chat-messages").scrollHeight;
}

async function sendChat(text, showUserMessage = true) {
  if (chatBusy || !text.trim()) return;
  if (showUserMessage) addMessage(text, "user");
  chatBusy = true;
  $("#chat-status").textContent = "Thinking about your forecast…";
  $("#chat-send").disabled = true;
  try {
    const response = await postApi("/api/chat", {
      message: text,
      load: collectLoad(),
      user_profile: getUserProfile(),
      local_now: weatherData ? dateTimeLocalValue(new Date(), weatherData.timezone) : null,
      weather: weatherData,
      result: lastResult,
      history: chatHistory.slice(-8)
    });
    chatHistory = [
      ...chatHistory,
      { role: "user", content: text },
      { role: "assistant", content: response.reply }
    ].slice(-8);
    addMessage(response.reply, "assistant");
    $("#chat-status").textContent = response.mode === "gemini"
      ? "Answered with Gemini"
      : response.mode === "bedrock"
        ? "Answered with Bedrock"
        : "Local plan advice";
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
    showToast("All set. Keep this tab open and we’ll remind you at the recommended bring-in time.");
  };
}

function thickestItemError() {
  const selected = $('input[name="thickest-item"]:checked');
  if (!selected) return "Choose the bulkiest or thickest item in the wash.";
  if (selected.value !== "other") return "";

  if (!$("#custom-item-name").value.trim()) return "Enter a name for the other item.";
  const thickness = Number($("#custom-item-thickness").value);
  if (!Number.isFinite(thickness) || thickness < 0.1 || thickness > 20) {
    return "Enter a thickness between 0.1 and 20 mm.";
  }
  const gsmValue = $("#custom-item-gsm").value;
  const gsm = Number(gsmValue);
  if (gsmValue && (!Number.isFinite(gsm) || (gsm !== 0 && (gsm < 50 || gsm > 1000)))) {
    return "Enter 0 if GSM is unknown, or a value between 50 and 1000.";
  }
  return "";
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
  const itemError = thickestItemError();
  if (itemError) {
    error.textContent = itemError;
    error.hidden = false;
    return;
  }
  if (!$("#hang-time").value) {
    error.textContent = "Choose when you’ll hang the laundry.";
    error.hidden = false;
    return;
  }
  const load = collectLoad();
  const button = $("#calculate-button");
  button.disabled = true;
  button.querySelector("span:first-child").textContent = "Checking the forecast…";
  try {
    const result = await postApi("/api/calculate", { weather: weatherData, load });
    renderResult(result);
    const selected = result.load_summary.thickest_item;
    const opening = `I’ve made a plan using ${selected.label} (${selected.thickness_mm} mm) as the thickest item. ${result.summary} ${result.advice[0] || ""}`;
    sendChat(opening, false);
  } catch (apiError) {
    error.textContent = `We couldn’t calculate your plan: ${apiError.message} Please try again.`;
    error.hidden = false;
  } finally {
    button.disabled = false;
    button.querySelector("span:first-child").textContent = "Build my drying plan";
  }
}

renderGarmentOptions();
setHangTimeToNow();
$("#hang-time").addEventListener("input", () => { hangTimeManuallySet = true; });
$("#hang-now").addEventListener("click", setHangTimeToNow);
$("#location-button").addEventListener("click", locateUser);
$("#user-profile-form").addEventListener("submit", (event) => {
  event.preventDefault();
  saveUserProfile();
  updateFitCheck();
});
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
restoreUserProfile();
restoreSavedLocation();
