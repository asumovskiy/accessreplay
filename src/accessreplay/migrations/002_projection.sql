-- Project authorization checks independently of the request transaction.
CREATE TABLE projection_queue (
    tenant text NOT NULL,
    seq bigint NOT NULL,
    PRIMARY KEY (tenant, seq),
    FOREIGN KEY (tenant, seq) REFERENCES events(tenant, seq)
);
CREATE TABLE hourly_decisions (
    tenant text NOT NULL REFERENCES workspaces(tenant),
    hour timestamptz NOT NULL,
    resource text NOT NULL,
    effect text NOT NULL,
    total bigint NOT NULL CHECK (total > 0),
    PRIMARY KEY (tenant, hour, resource, effect)
);
