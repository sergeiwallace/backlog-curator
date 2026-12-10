CREATE TABLE curator_assessments (
    key text PRIMARY KEY,
    inputs jsonb NOT NULL,
    job_id bigint UNIQUE REFERENCES procrastinate_jobs(id),
    result jsonb,
    review_routed boolean NOT NULL DEFAULT false,
    CHECK (NOT review_routed OR result IS NOT NULL)
);

CREATE TABLE curator_requests (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    assessment_key text NOT NULL REFERENCES curator_assessments(key),
    producer text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('capacity', 'priority', 'repair', 'sweep')),
    source_id text NOT NULL,
    urgency integer NOT NULL CHECK (urgency >= 0),
    UNIQUE (assessment_key, producer, kind, source_id)
);

CREATE INDEX curator_sweep_requests ON curator_requests (producer, source_id, assessment_key)
WHERE kind = 'sweep';
