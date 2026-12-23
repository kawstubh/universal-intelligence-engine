# Oralyn Razorpay Standard Checkout

## Backend routes

All routes are under the authenticated Doctor API prefix:

- `GET /v1/dental/billing/plans` — membership catalog.
- `POST /v1/dental/billing/order` — creates a Razorpay Order for the selected server-defined plan.
- `POST /v1/dental/billing/verify` — verifies the Checkout HMAC signature and checks that the order belongs to the signed-in clinic.
- `POST /v1/dental/billing/razorpay/webhook` — verifies the Razorpay webhook signature and processes payment capture events.

The API derives the amount from the plan catalog; clients cannot submit an arbitrary amount. The order-creation API enforces the 100-paise minimum. Payment verification does not itself grant an entitlement: the signed `payment.captured` or `order.paid` webhook is the activation authority.

## Server environment

Set these only in the backend deployment environment (Render), never in browser build variables or source control:

- `RAZORPAY_KEY_ID`
- `RAZORPAY_KEY_SECRET`
- `RAZORPAY_WEBHOOK_SECRET`

Use Test Mode credentials for staging. Keep `.env` ignored by Git; the repository's `dental.env.example` contains blank placeholders.

## Razorpay Dashboard

Create a webhook for the environment being tested. For the current staging backend, use:

`https://dr-pranali-dental-api-staging.onrender.com/v1/dental/billing/razorpay/webhook`

Set the webhook secret to the exact value stored as `RAZORPAY_WEBHOOK_SECRET` in that backend environment. Subscribe at minimum to `payment.captured`, `order.paid`, `payment.failed`, `payment.refunded`, and `refund.processed`. Do not reuse the CueScene webhook secret.

## Browser flow

The Doctor Membership page requests an order from the authenticated backend, opens Razorpay Standard Checkout using the returned Key ID and Order ID, and posts the three Checkout response fields to the verification route. Modal dismissal and payment failure are surfaced without activating a membership.

## Test procedure

1. Configure Test Mode credentials and a staging-specific webhook secret in the staging backend environment.
2. Configure the matching webhook in Razorpay Test Mode.
3. Deploy the backend and portal changes to staging.
4. Sign in as a non-master Doctor, open **Membership**, select Clinic or Enterprise, and complete a Razorpay test payment.
5. Confirm the verification response, then confirm the signed capture webhook changes the membership to active.
6. Test modal dismissal, failed payment, invalid signature, and cross-clinic order verification.
7. Keep production keys and production webhook separate; do not enable live charging until staging acceptance passes.
