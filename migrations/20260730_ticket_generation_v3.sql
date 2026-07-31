BEGIN;

CREATE TABLE IF NOT EXISTS market_odds (
    id BIGSERIAL PRIMARY KEY,
    fixture_id BIGINT NOT NULL REFERENCES fixtures(id) ON DELETE CASCADE,
    bookmaker VARCHAR(40) NOT NULL DEFAULT 'BETANO',
    market_code VARCHAR(80) NOT NULL,
    market_label VARCHAR(255) NOT NULL,
    odd DOUBLE PRECISION NOT NULL CHECK (odd > 1.0),
    captured_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    source_url VARCHAR(1000),
    active BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT uq_market_odd_fixture_bookmaker_market
        UNIQUE (fixture_id, bookmaker, market_code)
);

CREATE INDEX IF NOT EXISTS ix_market_odds_fixture_id
    ON market_odds (fixture_id);

ALTER TABLE ticket_selections
    ADD COLUMN IF NOT EXISTS market_code VARCHAR(80);

ALTER TABLE ticket_selections
    ADD COLUMN IF NOT EXISTS odd_source VARCHAR(40);

ALTER TABLE ticket_selections
    ADD COLUMN IF NOT EXISTS odd_captured_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS ix_ticket_selections_market_code
    ON ticket_selections (market_code);

COMMIT;
