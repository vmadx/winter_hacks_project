# WinterWasher

A location-aware laundry drying planner. It combines the Open-Meteo forecast with a deterministic Python drying model, then provides a best drying window, outdoor/indoor split, weather and winter advice, hourly moisture contributions, and a 7- or 14-day wash-day planner. Chat can use a Strands agent backed by Amazon Bedrock; its instructions are in `backend/instructions.txt` and it can call the planner for load-specific answers.

## Run locally

Requires Python 3.10+.

```powershell
python backend/local_server.py
```

Open [http://localhost:8000](http://localhost:8000). Allow location access and use HTTPS in hosted deployments (localhost is considered a secure context by modern browsers). The deterministic planner needs no third-party Python packages.

To use Gemini for fit checks, chat, and wind summaries, add your key to `backend/.env`:

```text
GEMINI_API_KEY=your-key-here
GEMINI_MODEL_ID=gemini-2.5-flash
```

Replace `your-key-here` with the key from Google AI Studio. The local server reads `.env` at startup, so restart it after adding the key. If both Gemini and Bedrock are configured, Gemini is used. The key is sent to Google's Gemini API in an HTTP header, not placed in the request URL. Never commit `.env`.

To use the Strands agent with Amazon Bedrock instead, first:

1. Install the agent dependency:

   ```powershell
   python -m pip install -r backend/requirements.txt
   ```

2. In Amazon Bedrock in `ap-south-1`, enable access to **Amazon Nova Micro** (`amazon.nova-micro-v1:0`).
3. Add local authentication to `backend/.env`. To use a Bedrock API key, paste the key after `AWS_BEARER_TOKEN_BEDROCK=`. Alternatively, configure AWS credentials with permission to invoke the model and use an AWS profile.
4. Start the server with:

   ```powershell
   python backend/local_server.py
   ```

   `backend/local_server.py` reads `backend/.env` at startup; values already set in the process environment take precedence. For profile-based authentication instead of an API key, set `$env:AWS_PROFILE = "your-profile"` before starting the server. Restart the server after changing `.env`. AI configuration or invocation errors are returned rather than silently presented as AI answers.

   If Bedrock returns `ValidationException: Operation not allowed`, AWS documents this as an account security restriction; request model-invocation access from [AWS Support](https://repost.aws/knowledge-center/bedrock-invokemodel-api-error). This restriction cannot be corrected in the website or by changing the prompt.

The backend is split into three focused modules: `backend/app.py` handles HTTP requests, `backend/planner.py` calculates drying plans, and `backend/assistant.py` manages the Strands agent and conversation context.

Run backend tests:

```powershell
python -m unittest discover -s tests -v
```

## Deploy to AWS

The SAM stack creates a Python Lambda, HTTP API, private versioned S3 website bucket, and CloudFront distribution with Origin Access Control. CloudFront serves the site over HTTPS and proxies `/api/*` to API Gateway. API routes have a default throttle of 10 requests/second with a burst limit of 20; tune these limits for production traffic. No public S3 access, user account, database, or API key is required.

Prerequisites: AWS CLI configured with deployment permissions, AWS SAM CLI, and Docker (for SAM's Lambda build).

```powershell
sam build --use-container
sam deploy --guided
```

Choose a stack name and region when prompted. The template creates a CloudFront distribution and a public, unauthenticated API; keep the stack's IAM permissions and AWS account policies appropriately scoped. The `BedrockModelId` parameter defaults to `amazon.nova-micro-v1:0`, and the Lambda role is scoped to that model in the stack's region. Enable Nova Micro model access in that region before using chat; choose another model and pass its model ID if Nova Micro is unavailable to your account.

After deployment, publish the static files to the output `WebsiteBucket`:

```powershell
$bucket = aws cloudformation describe-stacks --stack-name winterwasher --query "Stacks[0].Outputs[?OutputKey=='WebsiteBucket'].OutputValue" --output text
aws s3 sync frontend "s3://$bucket" --delete
```

Use the `WebsiteUrl` output to open the site. CloudFront may take several minutes to finish its initial deployment. After updating site files, invalidate cached assets if needed:

```powershell
$distribution = aws cloudformation describe-stacks --stack-name winterwasher --query "Stacks[0].Outputs[?OutputKey=='CloudFrontDistributionId'].OutputValue" --output text
aws cloudfront create-invalidation --distribution-id $distribution --paths "/*"
```

The weather is fetched from the browser using Open-Meteo's public Forecast and Air Quality APIs. Location is requested only after the user presses **Use my location**; after consent, coordinates are stored in that browser's local storage so a page refresh can restore the forecast. Browser notifications for the recommended bring-in cutoff work only while the page is open and the user grants permission. Estimates are directional, not a guarantee: garment area, washer spin, rack spacing, and building ventilation all affect actual drying time.

The planner asks for the load's thickest item as a proxy instead of counting every garment. For an unlisted item, enter its name and thickness; GSM is optional, and `0` means unknown (the estimate then uses a general 350 GSM assumption). Choose when you plan to hang the laundry in the forecast location's local time; the input accepts minute-level times. The dry-by estimate accumulates hourly forecast conditions from that time, including overnight, and reports a finish date/time when it falls within the forecast. The latest outdoor bring-in cutoff is set before sunset using near-sunset temperature, humidity, and dew point; when the load is not expected to dry by then, the estimate switches to the selected indoor setup for the remaining drying time.

The right-column fit check sends hourly temperature, overnight low, rain and wind telemetry, along with the optional workday description, to the configured AI provider. Gemini is preferred when `GEMINI_API_KEY` is set; otherwise Bedrock is used when configured. The profile is saved in browser local storage and sent with fit-check/chat requests; it is not persisted by the API. The agent instructions require recommendations to be based on the provided conditions and profile, without fixed thresholds or canned outfit rules. When AI or the API is unavailable, the page displays the available forecast readings and an explicit unavailable status; it does not generate a wardrobe recommendation from fallback rules.

## API

- `GET /api/health`
- `POST /api/calculate` with `{ "weather": <Open-Meteo forecast plus air_quality>, "load": <form values> }`
- `POST /api/fit-check` with `{ "weather": <Open-Meteo forecast plus air_quality>, "user_profile": { "job": "..." }, "local_now": "YYYY-MM-DDTHH:mm" }`
- `POST /api/chat` with `{ "message": "...", "weather": ..., "load": ..., "result": ..., "history": [...], "user_profile": { "job": "..." }, "local_now": "YYYY-MM-DDTHH:mm" }`

For `/api/calculate`, `load` includes `thickest_item` (`key`, `label`, `thickness_mm`, optional `gsm`), `hang_at` as a forecast-local `YYYY-MM-DDTHH:mm` value, and the setup fields. A custom GSM of `0` means unknown and applies the documented general assumption. The planner uses vapour-pressure deficit, surface pressure, temperature, wind, balcony-facing direction, cloud, precipitation, fabric retention and indoor setup. Indoor humidity is not measured; indoor drying estimates use forecast relative humidity as a proxy and are directional, not guarantees. Forecast and AQI data are request inputs; the API does not persist them.
