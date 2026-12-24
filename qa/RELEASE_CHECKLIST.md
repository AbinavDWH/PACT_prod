# PACT v2 Web & QA Release Checklist (INT-03 / INT-05)

## Done
- Web portal foundation, Cognito SRP login, token refresh, logout, `NEW_PASSWORD_REQUIRED` challenge, and `cognito:groups` routing (`admin`, `provider`, `/no-access`).
- Admin dashboard: A0–A11 pipeline rail, telemetry cards, live LLM token terminal, A4 debate cards, A5/A6 plan cards, outbound ACK banner, Leaflet operations map, "Inspect Route" modal (straight-line vectors labeled as not road routes), A8 Gate bar (`approve`, `override`, `pin`, `reject`, `expires_at` countdown, no autopilot toggle), and live `GET /api/v1/admin/gateways` table.
- Provider portal: org-scoped mission queue, masked victim panel, two-party reveal with confirmation modal (in-memory only), provider map, and depot stockpile grid.
- `qa/` suites: contract event & OpenAPI path parity (`contract_events.test.ts`), RBAC role matrix + opt-in staging `403` suite (`rbac.test.ts`), XSS static + DOM suite (`xss.test.tsx`), and KEH-09 dry-run concurrency/DUP/reject-replan suite (`e2e_race.test.ts`).
- Production build (`web/dist/`) verified with mocks off and zero secrets or mock strings in `dist/assets/*.js`.
- **A1 Dedupe rail tick**: `services/pipeline/agents/intake_fn.py` now emits `A1` `agent.entered` and `agent.completed` events after `A0` `run.started` (covered by unit tests in `services/pipeline/tests/test_intake.py`; pending pipeline deploy to staging).

## Blocked
- **S3 / CloudFront deploy (INT-03 / INT-05)**: CloudFront is currently disabled.
- **Live KEH-09 concurrency run**: Requires Abi's approval before enabling `PACT_E2E_LIVE=true` on shared staging.

## Untested Against Staging
- **Passed against mocks / offline**: All `web/` unit tests (19/19) and `qa/` offline/dry-run tests (11/11; 1 opt-in live test skipped).
- **Passed against staging**: Admin dashboard WebSocket & staging connection (verified manually).
- **Not tested**: Live staging RBAC `403` suite, live 10-user concurrent race, live `GET /api/v1/admin/gateways` + approve/suspend, live provider portal + two-party reveal, and live CloudFront SPA fallback.
