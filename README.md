# WinterWasher

A location-aware laundry drying planner. It combines the Open-Meteo forecast with a deterministic Python drying model, then provides a best drying window, outdoor/indoor split, weather and winter advice, and a 7- or 14-day wash-day planner. The chat is useful without an LLM; optionally enable Amazon Bedrock through Strands for friendly phrasing of the same deterministic advice.

## Run locally

Requires Python 3.10+.

```powershell
python backend/local_server.py
```

Open [http://localhost:8000](http://localhost:8000). Allow location access and use HTTPS in hosted deployments (localhost is considered a secure context by modern browsers). No local Python packages are needed for the deterministic planner. To try the optional Strands/Bedrock phrasing locally, install `backend/requirements.txt` and configure AWS credentials plus `BEDROCK_MODEL_ID`.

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

Choose a stack name and region when prompted. The template creates a CloudFront distribution and a public, unauthenticated API; keep the stack's IAM permissions and AWS account policies appropriately scoped. The optional `BedrockModelId` parameter defaults to blank, which keeps chatbot responses deterministic. To enable LLM phrasing, choose a Bedrock model available in the deployment region, pass its model ID during guided deployment, and ensure the account has model access. The template grants the Lambda Bedrock invoke actions; review the model resource scope before production use.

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

The weather is fetched from the browser using Open-Meteo's public Forecast and Air Quality APIs. Location is requested only after the user presses **Use my location**; after consent, coordinates are stored in that browser's local storage so a page refresh can restore the forecast. Browser notifications for the sunset reminder work only while the page is open and the user grants permission. Estimates are directional, not a guarantee: garment area, washer spin, rack spacing, and building ventilation all affect actual drying time.

## API

- `GET /api/health`
- `POST /api/calculate` with `{ "weather": <Open-Meteo forecast plus air_quality>, "load": <form values> }`
- `POST /api/chat` with `{ "message": "...", "weather": ..., "load": ..., "result": ... }`

The model uses vapour-pressure deficit, surface pressure, temperature, wind, balcony-facing direction, cloud, precipitation, fabric retention and indoor setup. Forecast and AQI data are user-provided request inputs; the API does not persist them.
