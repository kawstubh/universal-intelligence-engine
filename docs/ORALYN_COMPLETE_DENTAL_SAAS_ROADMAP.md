# Oralyn Complete Dental SaaS — Build Roadmap

**Working branch:** `feat/oralyn-complete-dental-saas`  
**Baseline:** current deployed backend branch `feat/dental-production-stack-v1` and current deployed portal branch `feat/oralyn-desktop-app`  
**Release policy:** staging-first; no production deploy or destructive migration without a separately verified release gate.

## Product objective

Deliver a multi-tenant dental practice management SaaS with clinical depth, clinic operations, patient experience, platform administration, commercial subscriptions, and enterprise-grade security. Oralyn is dental-specialist software; it is not a hospital CRM clone.

## Existing capabilities to preserve

- Existing Dr Pranali tenant, patient records, appointments, clinical history, doctor identities, sessions, and production behavior.
- Approved multi-tenant organisation/workspace architecture and workspace-scoped authorization.
- Separate Patient, Doctor, and Assistant portal boundaries.
- Patient-facing AI diagnosis remains disabled. Clinical intelligence is Doctor-only.
- Existing Android package IDs, signing configuration, and app identity remain unchanged.
- Existing brand assets and approved Oralyn visual identity remain unchanged.
- Existing membership prices: Dr Pranali Master complimentary; Clinic ₹4,999/month; Enterprise ₹9,999/month.

## Workstreams and acceptance criteria

### 1. Dental clinical record
- FDI odontogram with tooth/surface-level findings and history.
- Periodontal charting with dated measurements.
- Treatment plans with versioning, staged procedures, estimates, acceptance and completion status.
- Clinical notes, prescriptions, allergies/medical history, consent and attachments.
- Imaging timeline with X-ray/photo metadata and before/after comparison.
- Every clinical operation is workspace-scoped, audited, and restricted to authorized clinical roles.

### 2. Clinic operations
- Doctor/chair/resource calendar, appointment queue, walk-ins, waitlist, emergency slots, rescheduling and no-show tracking.
- Reception and Assistant work queues with least-privilege access.
- Multi-doctor and multi-branch scheduling.
- Patient recall, follow-up tasks, reminders and communication preferences.

### 3. Finance and revenue cycle
- Estimates, invoices, receipts, advances, instalments, refunds, credit notes and outstanding balances.
- Reconciliation and payment-method reporting.
- GST-ready invoice fields and exports; tax calculations must be configurable and reviewed for applicable rules.
- Doctor-wise, service-wise, branch-wise and period-wise financial reporting.
- Immutable payment and invoice audit trail; idempotent payment callbacks.

### 4. Inventory, procurement and dental laboratory
- Item catalogue, units, suppliers, purchase orders, goods receipt, stock movements and consumption.
- Batch/lot, expiry, reorder thresholds, stock adjustments and wastage.
- Link consumables to procedures where practical.
- Lab case orders, vendor, patient, shade/specification, dispatch, due date, received status, remake and cost tracking.

### 5. Patient engagement
- Patient portal for appointments, approved treatment plans, bills, receipts, documents and communication.
- Digital consent and treatment-plan acceptance.
- Recall campaigns and opt-in WhatsApp/SMS/email notifications.
- Family/dependent patient relationships with explicit authorization.
- No patient-facing diagnosis, risk scoring or treatment recommendation by AI.

### 6. Staff and clinic administration
- Doctor, Assistant, receptionist and administrator identities with role-based permissions.
- Staff onboarding/deactivation, branch assignment, attendance and leave.
- Configurable clinic profile, working hours, services, fees, chair/resource setup and notification settings.
- Audit log for administrative and sensitive data access.

### 7. SaaS control plane and subscriptions
- Platform admin: clinic onboarding, tenant lifecycle, plan catalogue, entitlements, support and usage monitoring.
- Clinic admin: branch, user, service and subscription management.
- Plan terms: monthly, quarterly, half-yearly, annual and admin-defined custom durations.
- Dr Pranali Master complimentary access; Clinic ₹4,999/month; Enterprise ₹9,999/month.
- Implement true recurring Razorpay Subscriptions for auto-renewing monthly plans, separate test/live configuration, webhook signature validation, idempotency, retries, failed-payment grace periods, cancellation, refund and entitlement reconciliation.
- Never treat browser redirect or client-side verification as proof of payment.

### 8. Security, reliability and compliance
- Enforce tenant isolation in every API and persistence query; test cross-tenant access.
- MFA option, secure session lifecycle, least privilege and admin audit.
- Encrypt traffic and sensitive stored data; private object storage with signed, short-lived upload/download intents and malware scanning.
- Rate limits shared across instances; secure CORS, CSP, secrets management and dependency scanning.
- Automated backups, documented recovery objectives, and tested restore drills.
- Monitoring, structured redacted logs, alerting, health/readiness checks and rollback.
- Define data retention, export, correction and deletion workflows; obtain legal review for applicable Indian privacy and healthcare obligations.

### 9. Quality gates
- Unit, API, integration, migration, tenant-isolation, role-boundary, accessibility and browser/mobile responsive tests.
- PostgreSQL-backed staging acceptance, not SQLite-only proof.
- End-to-end clinic journey: onboarding → patient → appointment → consultation → chart → treatment plan → consent → invoice → payment → receipt → recall.
- Payment lifecycle: success, failure, duplicate/out-of-order webhook, refund, renewal, cancellation and grace-period expiry.
- Production release only after staging acceptance and explicit migration/deployment review.

## Delivery sequence

1. Baseline inventory and gap audit of backend routes, schema/migrations, portal pages, role matrix, tests, deployed service configuration and current failures.
2. Stabilize tenant/auth/security foundations and close existing release blockers.
3. Complete clinical record workflows.
4. Complete scheduling, patient engagement and Assistant operations.
5. Complete finance, inventory, procurement and lab workflows.
6. Complete SaaS administration and recurring subscriptions.
7. Run security, performance, backup/restore and full acceptance testing.
8. Release in controlled stages with rollback readiness.

## Engineering guardrails

- Build on the existing repositories and approved architecture; do not rewrite working modules without evidence.
- Additive migrations only; preserve existing tenant data and identities.
- Work in feature branches and staging first. Do not merge broad unrelated branch histories.
- Never expose or commit credentials. Preserve CueScene credentials and configuration.
- Do not enable patient-facing AI.
- Do not claim a module is complete until its API, persistence, UI, permissions and tests are all verified.
