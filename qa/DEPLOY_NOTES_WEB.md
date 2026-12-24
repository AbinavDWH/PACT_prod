# PACT v2 Web Portal — S3 & CloudFront Deploy Notes (INT-03 / INT-05)

> Status: CloudFront is currently disabled. Do not deploy until CloudFront is enabled.

## 1. Build & Upload
Run from `web/`:
```bash
npm ci
npm run build
```
Upload `web/dist/` to the S3 static hosting bucket:
- `index.html`: `Cache-Control: no-cache, no-store, must-revalidate`
- `assets/*`: `Cache-Control: public, max-age=31536000, immutable`

## 2. CloudFront SPA Route Fallback
The portal uses `BrowserRouter` (`/login`, `/admin`, `/provider`, `/no-access`). Configure CloudFront Custom Error Responses:
- HTTP **403** -> Response Page Path `/index.html`, HTTP Response Code **200**
- HTTP **404** -> Response Page Path `/index.html`, HTTP Response Code **200**

## 3. Build-Time Vite Environment Variables
Set these before `npm run build` (non-secret client config; never commit `.env` or `.env.local`):
- `VITE_API_BASE_URL=https://5i5cfm250h.execute-api.ap-south-1.amazonaws.com` *(no `/api/v1` suffix)*
- `VITE_WS_URL=wss://zv0fl67gwi.execute-api.ap-south-1.amazonaws.com/staging`
- `VITE_AWS_REGION=ap-south-1`
- `VITE_COGNITO_USER_POOL_ID=ap-south-1_DYhI26qCY`
- `VITE_COGNITO_CLIENT_ID=6lio1g6o4o15b1dd17gk08mc0u`
- `VITE_ENABLE_MOCKS=false` *(production builds also force mocks off via `import.meta.env.DEV`)*

## 4. API Gateway CORS Origin
In `infra/stacks/gateway.yaml` (`GatewayHttpApi.Properties.CorsConfiguration.AllowOrigins` via `AllowedOrigins` parameter):
- Add `https://<cloudfront-domain>` to the comma-delimited `AllowedOrigins` list.
- Keep `http://localhost:5173` on staging only.
