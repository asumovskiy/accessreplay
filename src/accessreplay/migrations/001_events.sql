CREATE TABLE workspaces (
    tenant text PRIMARY KEY,
    name text NOT NULL,
    created_at timestamptz NOT NULL,
    head bigint NOT NULL CHECK (head > 0),
    last_time timestamptz NOT NULL,
    digest text NOT NULL,
    state jsonb NOT NULL
);

CREATE TABLE events (
    tenant text NOT NULL REFERENCES workspaces(tenant),
    seq bigint NOT NULL CHECK (seq > 0),
    at timestamptz NOT NULL,
    actor text NOT NULL,
    command jsonb NOT NULL,
    receipt jsonb NOT NULL,
    previous text NOT NULL,
    digest text NOT NULL,
    request_id uuid NOT NULL,
    PRIMARY KEY (tenant, seq),
    UNIQUE (tenant, actor, request_id)
);
CREATE INDEX events_at ON events (tenant, at DESC, seq DESC);
CREATE INDEX events_kind ON events (tenant, (command->>'kind'), seq DESC);

CREATE FUNCTION refuse_event_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'The event journal is append-only';
END;
$$;
CREATE TRIGGER immutable_journal BEFORE UPDATE OR DELETE OR TRUNCATE ON events
    FOR EACH STATEMENT EXECUTE FUNCTION refuse_event_change();

CREATE TABLE checkpoints (
    tenant text NOT NULL,
    seq bigint NOT NULL,
    state jsonb NOT NULL,
    PRIMARY KEY (tenant, seq),
    FOREIGN KEY (tenant, seq) REFERENCES events(tenant, seq)
);
