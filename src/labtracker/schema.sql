-- labtracker schema. Safe to run more than once.

CREATE TABLE IF NOT EXISTS reports (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    collected_on date,
    file_sha256  text NOT NULL UNIQUE,  -- stops the same PDF being saved twice
    page_count   integer,
    status       text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'saved')),
    imported_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS results (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    report_id     bigint NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    position      integer NOT NULL,     -- order printed on the report
    page          integer,
    panel         text,
    test          text NOT NULL,        -- name as printed
    loinc         text,
    value         text NOT NULL,        -- as printed, e.g. "92", "<1", "NEGATIVE"
    value_num     numeric,
    unit          text,
    ref_range     text,                 -- as printed on this report
    lab_flag      text,                 -- what the lab printed: H, L, HH, LL, or "out" for red text
    computed_flag text,                 -- ours, against ref_range: H, L, A (text mismatch) or null
    source        text NOT NULL DEFAULT 'parser' CHECK (source IN ('parser', 'claude')),
    confirmed     boolean NOT NULL DEFAULT true,
    UNIQUE (report_id, position)
);

CREATE INDEX IF NOT EXISTS results_loinc_idx ON results (loinc);
CREATE INDEX IF NOT EXISTS results_test_idx ON results (test);

-- Tables seen on a report that the parser did not read rows from.
CREATE TABLE IF NOT EXISTS skipped_tables (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    report_id  bigint NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    page       integer,
    heading    text,
    header     text NOT NULL
);

-- The comparator of a censored value: "<10" is stored as value_num 10, value_cmp "<".
ALTER TABLE results ADD COLUMN IF NOT EXISTS value_cmp text
    CHECK (value_cmp IN ('<', '<=', '>', '>='));

-- Test rows printed with a note instead of a result ("SEE NOTE:", "NOT APPLICABLE").
CREATE TABLE IF NOT EXISTS not_reported (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    report_id  bigint NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    page       integer,
    panel      text,
    test       text NOT NULL,
    text       text NOT NULL        -- as printed in place of a value
);

-- Labs that grade results in tiers (Optimal / Borderline / Increased Risk):
-- every tier as printed, [{"label", "level", "range"}], and the tier the value is in.
ALTER TABLE results ADD COLUMN IF NOT EXISTS ref_zones jsonb;
ALTER TABLE results ADD COLUMN IF NOT EXISTS zone text;

ALTER TABLE reports ADD COLUMN IF NOT EXISTS layout text;  -- which reader read it

-- Results read with OCR from a scanned report have source 'ocr' and start
-- unconfirmed: they count only once a person has checked them on import
-- review. ocr_check says, in words, why OCR may have misread the row.
-- Results written out by hand in a results file have source 'manual'.
ALTER TABLE results DROP CONSTRAINT IF EXISTS results_source_check;
ALTER TABLE results ADD CONSTRAINT results_source_check
    CHECK (source IN ('parser', 'claude', 'ocr', 'manual'));
ALTER TABLE results ADD COLUMN IF NOT EXISTS ocr_check text;

-- A picture of the line each scanned row was read from, cut from the scan
-- when it was read, so a person can check the value against what is
-- printed, at import and later. Only the row's own line is kept, not the
-- page. The box is where the line is on the page, in PDF points.
CREATE TABLE IF NOT EXISTS scan_strips (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    report_id  bigint NOT NULL REFERENCES reports(id) ON DELETE CASCADE,
    result_id  bigint NOT NULL UNIQUE REFERENCES results(id) ON DELETE CASCADE,
    page       integer NOT NULL,
    x0         real NOT NULL,
    top        real NOT NULL,
    x1         real NOT NULL,
    bottom     real NOT NULL,
    width      integer NOT NULL,  -- of the picture, in pixels
    height     integer NOT NULL,
    png        bytea NOT NULL
);

-- The collection date is checked like a value, so a scan keeps a strip of
-- it too: one per report, with no result.
ALTER TABLE scan_strips ALTER COLUMN result_id DROP NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS scan_strips_date_idx ON scan_strips (report_id)
    WHERE result_id IS NULL;

-- The lab order ids a report was read from, for sources that give them
-- (a C-CDA record export). An export holds every order each time it is
-- downloaded, so orders already stored are skipped by id.
ALTER TABLE reports ADD COLUMN IF NOT EXISTS order_ids text[];
CREATE INDEX IF NOT EXISTS reports_order_ids_idx ON reports USING gin (order_ids);

-- Lab comments were kept for a while; most were the same canned line on
-- every draw, so they are no longer stored.
ALTER TABLE results DROP COLUMN IF EXISTS comment;

-- A note about the day a draw was taken ("4 weeks on a statin"), one line.
-- It belongs to the collection date, not to one report: reports collected
-- the same day share it, and it outlives a report deleted to be imported
-- again.
CREATE TABLE IF NOT EXISTS draw_notes (
    collected_on date PRIMARY KEY,
    note         text NOT NULL CHECK (note <> '')
);
