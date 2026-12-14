# Public Oralyn UIE demonstration — deployment checklist

The public website demo calls the existing UIE API at
`https://universal-intelligence-engine-qi9v.onrender.com`.

## Safety model

- The browser can only select one of the fixed synthetic cases in `public_demo.py`.
- The endpoint does not accept patient IDs or clinic authentication.
- Names are not required; common personal-data patterns (email, phone, Aadhaar-like number, date of birth) are rejected.
- Prompts and IP addresses are not persisted. The database stores only a keyed IP hash and hourly counter.
- Cloudflare Turnstile is required before a request reaches the engine.
- The public route is educational only: it cannot diagnose, prescribe, recommend an individualized treatment, or read clinic records.
- Authenticated Doctor Portal intelligence remains a separate, clinic-scoped route.

## Required Render environment

On the `universal-intelligence-engine` service, configure:

| Variable | Value |
| --- | --- |
| `PUBLIC_UIE_DEMO_ENABLED` | `true` |
| `TURNSTILE_SITE_KEY` | Public site key from the Cloudflare Turnstile widget |
| `TURNSTILE_SECRET_KEY` | Secret key from the same widget (store only in Render) |
| `PUBLIC_UIE_DEMO_RATE_LIMIT_SECRET` | Existing high-entropy secret; do not expose it |
| `UIE_DATABASE_URL` | Existing UIE Postgres connection (already configured) |
| `PUBLIC_UIE_DEMO_HOURLY_LIMIT` | Optional; defaults to 12, maximum 60 |

Do not put the Turnstile secret or rate-limit secret in the website repository or browser code.

## Database prerequisite

Before enabling the feature flag, apply
`002_public_demo_rate_limits.postgres.sql` to the database referenced by
`UIE_DATABASE_URL`, using the UIE runtime database role. The migration creates
only the isolated `uie_demo.uie_public_demo_rate_limits` schema/table and index.
It does not alter existing UIE or Oralyn clinical tables.

## Verify after deployment

1. `GET /v1/public/demo/config` returns `enabled: true` and the Turnstile site key.
2. `GET /v1/public/demo/cases` returns the three fixed synthetic cases.
3. Complete Turnstile and submit a question on `https://www.oralyn.co.in/demo/`.
4. Confirm a response and any public evidence render in the UI.
5. Confirm personal-data patterns are rejected and rate limits return HTTP 429.
6. Confirm `/v1/dental/intelligence/run` remains Doctor-authenticated and patient AI routes remain disabled.

The public demo must not be advertised as a real-patient clinical decision tool.
