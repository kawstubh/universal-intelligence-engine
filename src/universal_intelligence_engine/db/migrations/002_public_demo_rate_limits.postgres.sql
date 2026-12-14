-- UIE public demo rate-limit storage (PostgreSQL / Neon).
-- Apply with the UIE runtime database role before enabling PUBLIC_UIE_DEMO_ENABLED.
-- Stores only keyed visitor hashes and hourly hit counters; never prompts or IPs.

BEGIN;

CREATE SCHEMA IF NOT EXISTS uie_demo;

CREATE TABLE IF NOT EXISTS uie_demo.uie_public_demo_rate_limits (
    bucket_key TEXT NOT NULL,
    window_start BIGINT NOT NULL,
    hits INTEGER NOT NULL CHECK (hits >= 0),
    PRIMARY KEY (bucket_key, window_start)
);

CREATE INDEX IF NOT EXISTS idx_uie_public_demo_rate_limits_window
    ON uie_demo.uie_public_demo_rate_limits (window_start);

GRANT USAGE ON SCHEMA uie_demo TO CURRENT_USER;
GRANT SELECT, INSERT, UPDATE, DELETE
    ON TABLE uie_demo.uie_public_demo_rate_limits TO CURRENT_USER;

COMMIT;
