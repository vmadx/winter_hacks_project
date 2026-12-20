# WinterWasher : Feature & Tech Stack Spec

A winter-inclined clothes-drying advisor with a built-in chatbot. Inspired by bambiker.github.io/drycloth, extended with location-aware weather, mixed laundry input, balcony direction, and indoor fallback planning.

## 1. Goal

Tell the user **how long** their laundry will take to dry, **when** to hang it, **where** (outside, inside, or a mix), and **when to bring it in**, using live weather telemetry for their location.

## 2. User Workflow

1. App loads and fetches the user’s location (browser Geolocation).
2. App fetches weather telemetry for that location and **stands by**.
3. User enters the laundry load (types and counts) and balcony direction.
4. User clicks **Calculate**.
5. The drying model runs and outputs hours needed, best drying window, and a split plan if needed.
6. The chatbot (always on standby) **auto-activates** and explains the result with UV, wind, AQI, and winter advice.

## 3. Inputs

### 3.1 Location and telemetry (automatic)

- Latitude and longitude from the browser.
- Elevation and **surface air pressure** (lower pressure at altitude speeds evaporation).
- Hourly: temperature, humidity, dew point, wind speed and direction, cloud cover, precipitation probability, UV index.
- Daily: sunrise, sunset, UV max.
- Air quality (AQI, PM2.5, PM10).

### 3.2 Laundry load (user)

A mixed load is supported. The user adds counts per category in one wash cycle:

- Tops (daily wear)
- Bottoms (daily wear)
- Office wear
- Gym wear
- Undergarments and socks
- Towels
- Bedsheets and pillowcases
- Winter wear (hoodies, scarves, cardigans, sweaters, jackets, puffer jackets, thermals, blankets; see 3.2.1)
- Woolens

Example: tops = 5, bottoms = 5, undergarments = 10, gym = 3, towels = 2.

Each category has a lookup entry: typical dry weight, water retention after spin, and fabric drying speed (cotton and towels slow, synthetics and gym wear fast, thick winter wear slowest).

#### 3.2.1 Winter wear (approx GSM)

The user picks winter items and counts. The app uses an approximate fabric weight (GSM, grams per square metre) per item to estimate water held and drying speed. Defaults are approximate and the user can override any GSM value.

| Item | Approx GSM (g/m²) | Drying note |
| --- | --- | --- |
| Scarf (wool or acrylic) | 200-300 | Small but absorbent; dry flat |
| Cardigan (knit) | 250-350 | Dry flat, not on a hanger |
| Sweater or pullover (knit) | 300-400 | Slow; dry flat and in shade if wool |
| Hoodie (fleece-lined cotton) | 280-400 | Slow; hang inside out, hood and pocket dry last |
| Fleece jacket | 200-300 | Fast for its weight |
| Denim or cotton jacket | 340-450 | Slow; collar and seams stay damp |
| Puffer jacket | Shell 60-90 + fill 100-300 | Slowest; fill clumps, shake it out while drying |
| Thermals | 150-250 | Medium |
| Woolen coat | 400-600 | Slowest; dry flat in shade, finish indoors |
| Blanket (fleece or cotton) | 300-500 | Slowest; needs indoor finishing |

Higher GSM and layered items (puffers, coats) get slower rates and are flagged for indoor finishing in the split plan.

#### 3.2.2 Extra notes (free text)

An optional box, “Anything else about this load?”, lets the user add details the form cannot capture. Example: “some are dark clothes but they don’t release color. there are 3 hoodies.”

The chatbot reads the note and:

- Treats the named dark clothes as colourfast, so the inside-out or avoid-sun UV warning is skipped for them.
- Adds the 3 hoodies to the winter-wear count if they are not already entered, and asks the user to confirm.
- Keeps the form values if the note conflicts with them, until the user confirms the change in chat.

### 3.3 Configuration (user)

- **Balcony direction** (8 compass points).
- Optional: colour tags (white, dark, bright) for UV advice, and whether dark items bleed colour.
- Optional: indoor drying setup (heater, fan, dehumidifier, closed room).

## 4. Calculate Output

1. **Estimated drying hours** for the whole load.
2. **Best drying window**: the 3-4 hours with the lowest humidity and highest temperature from the hourly forecast (for example, hang between 11 AM and 3 PM).
3. **Split plan** if the window is not enough, for example: outside for 2 hours, then inside under a fan for 3 hours.
4. **Bring-in time** before sunset (see section 6.5).
5. **Verdict**: dry outside, dry partly outside, or dry indoors today.

## 5. Drying Model (deterministic code, not the LLM)

- Evaporation rate proportional to (saturation vapour pressure at T minus actual vapour pressure) x (a + b x wind speed) divided by air pressure.
- Drying time = total water in the load divided by the adjusted rate.
- Non-linear **cold-air penalty**: air at 8 C holds far less moisture than air at 25 C, so low temperatures are penalised steeply.
- Multipliers for: fabric type, cloud cover, balcony sun exposure, wind direction relative to the balcony, and winter conditions.
- Hourly simulation: the model walks through the day hour by hour, so it can build the window and split plan. Water load per item = approx GSM x garment area x retention factor (see 3.2.1).

## 6. Feature List

### 6.1 Weather and drying conditions

- **Dew point and fog check:** if the dew point is close to the air temperature, clothes will not dry and may gain moisture. Warn “Don’t hang today.”
- **Morning dew/fog window:** advise hanging only after the dew clears (usually 10-11 AM), not at wash time.
- **Best drying window:** computed from the hourly forecast.
- **Cloud cover and rain/drizzle check:** thick overcast or rain probability triggers “Dry indoors today.”
- **Altitude and air pressure:** pressure is included in the evaporation formula.
- **Frost warning:** below about 2 C, clothes dry very slowly or stiffen. Warn the user.

### 6.2 Wind and balcony logic

- Compute the angle between the wind’s “from” direction and the balcony’s facing direction.
- Wind blowing outward from the balcony is best. Crosswise (about 90 degrees) is good. Straight into the balcony is moderate.
- Example: for a southwest-facing balcony, northeast wind is best, and southeast or northwest wind is good.
- Chatbot message examples: “Gentle breeze, good day to dry” or “Poor airflow today.”

### 6.3 UV advice

UV does not dry clothes directly. It sanitises and brightens them by killing odour-causing bacteria, dust mites and mold spores, and by breaking down stain molecules.

- **High UV index:** recommend drying white clothes, towels, bedsheets, pillowcases, gym wear and heavily soiled clothes. For dark or brightly coloured clothes, avoid sun or turn them **inside out** to prevent fading.
- **Low UV index:** check the load. If it contains bedsheets (or similar), say today’s UV is low and find the day with the highest UV in the look-ahead range, and suggest that day instead.

### 6.4 Air quality (AQI)

- On high-smog days, clothes pick up particulates and odour. Suggest indoor drying.
- Show AQI in the result and let it influence the verdict.

### 6.5 Winter-specific reminders

- **Bring-in reminder:** using the day’s sunset time, tell the user to bring clothes in 30-60 minutes early (for example, sunset at 6:30 PM means bring in before 5:30 PM) so they settle to room temperature.
- **Cold vs damp:** cold clothes feel damp. Advise checking seams, waistbands and pockets for trapped moisture.
- **Cut-off rule:** if estimated drying extends beyond the bring-in time, move to the indoor plan for the rest.
- **Finishing option:** 10-15 minutes in a dryer or an iron pass for thick items.
- **Thick winter wear:** extra spin or wring before hanging.
- **Wool care:** dry woolens flat and in shade, not on a hanger or in direct sun.
- **Notification:** browser notification at sunset minus 45 minutes (while the tab is open).

### 6.6 Indoor fallback (priority feature)

When outdoor drying is poor, the app gives an indoor drying estimate for each setup:

- Near a heater
- With a fan
- With a dehumidifier
- Closed room with no airflow (worst case, shown for comparison)

Tips shown with the estimate:

- Ventilate the room.
- Do not overcrowd the rack.
- Space clothes out and keep heavy items on the outer edges.

The split plan (outside X hours, then inside Y hours) uses these estimates.

### 6.7 Wash-day planner

- Looks at the **next 7 days** and suggests the best day to do laundry.
- If the load contains **bedsheets**, it looks at the **next 14 days**, since bedsheets can wait for a good (sunny, high UV, dry) day.
- Ranks days by drying time, UV, rain, fog, and AQI.

## 7. Chatbot

- Always visible on the page, on standby.
- **Auto-activates on Calculate** and receives weather, the calculation result, load, and balcony direction.
- Gives friendly advice on wind, UV, AQI, window, indoor fallback, and bring-in time.
- Answers follow-up questions (for example, “Can I dry my jacket today?” or “When is the best day for bedsheets?”).
- The LLM only **phrases** the advice. All numbers and rules come from deterministic code and tools.

### Agent tools

- `get_weather(lat, lon)`
- `calculate_drying(load, balcony_direction, weather)`
- `get_best_window(hourly_forecast)`
- `get_indoor_estimate(load, setup)`
- `check_uv_advice(load, uv)`
- `get_wind_quality(wind_dir, balcony_dir)`
- `get_aqi()`
- `plan_wash_day(load, days=7 or 14)`
- `winter_reminder(sunset)`

Additional tools: `parse_user_notes(text)` reads the free-text note, and `get_garment_weight(item, gsm)` returns the water load per item.

## 8. Tech Stack

| Layer | Choice | Purpose |
| --- | --- | --- |
| Frontend | HTML/CSS/JS (or React) | UI, forms, chat widget |
| Location | Browser Geolocation API | Lat/lon |
| Frontend hosting | **AWS Amplify** (or **S3**) | Static hosting with a shareable link |
| API | **Amazon API Gateway** | `/calculate` and `/chat` endpoints |
| Compute | **AWS Lambda** (Python) | Drying model, planner, chat handler |
| Chatbot | **Strands Agents** (inside Lambda) | Agent loop with tools |
| LLM | Model via Amazon Bedrock | Friendly phrasing of advice |
| Storage (optional) | **DynamoDB** | Saved balcony direction, past cycles, weather cache |
| Auth (optional) | **Cognito** | User accounts |
| Local build/test | **SAM CLI** | Build and invoke Lambdas locally |
| Local AWS emulation | **LocalStack** | Fake S3, DynamoDB, API Gateway without an AWS account |
| Weather data | Open-Meteo Forecast API | Temp, humidity, dew point, wind, pressure, cloud, rain, UV, sunrise/sunset, elevation |
| Air quality | Open-Meteo Air Quality API | AQI, PM2.5, PM10 |
| Background alerts (optional) | EventBridge Scheduler + SNS | Push/SMS when the tab is closed |

Open-Meteo and EventBridge/SNS are outside the provided AWS tool list, but are the simplest fit for weather data and background alerts.

## 9. Architecture

1. Browser gets location, then calls API Gateway.
2. Lambda fetches Open-Meteo (forecast and air quality) and optionally caches it in DynamoDB.
3. Lambda runs the drying model, window finder, and planner.
4. Result is returned to the UI and passed to the Strands agent.
5. Agent produces the chatbot message.
6. Frontend shows the result and schedules the bring-in notification.

## 10. Build Order

1. Static page, geolocation, and Open-Meteo fetch.
2. Laundry input UI and balcony direction.
3. Drying-time formula (test in plain Python first).
4. Hourly window finder, split plan, and indoor fallback.
5. Dew point, fog, frost, cloud/rain, and AQI rules.
6. Wind-direction, UV, and sunset reminder logic.
7. 7-day and 14-day wash-day planner.
8. Wrap in Lambda and API Gateway (test with SAM CLI and LocalStack).
9. Add the Strands chatbot with tools.
10. Deploy the frontend to Amplify and add notifications.

## 11. Priorities

Highest value for least effort: **indoor fallback, best drying window, dew point check, and AQI.**
