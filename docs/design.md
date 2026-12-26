# Design and failure modes

## From a command to a decision

```mermaid
flowchart LR
    I[Authenticated subject] --> A[FastAPI]
    A --> W[Lock workspace row]
    W --> P[Pure transition function]
    P --> T[(PostgreSQL transaction)]
    T --> J[Event and receipt]
    T --> S[Current state and checkpoints]
    T --> Q[Check queue]
    Q --> C[Hourly projection worker]
    J --> R[Replay verifier]
    S --> R
```

Each workspace is a single ordered stream. Commands take a row lock, check identity, look up previous receipts and then read `clock_timestamp()` **after** waiting for the lock. A transaction that observes a time earlier than the last accepted event refuses the write. The event, receipt, current state, optional checkpoint and queue record commit together. Different workspaces use different locks. State transitions depend only on the previous state, actor, command, sequence and timestamp.

Members have groups and a clearance from 0 to 3. Resources declare a minimum clearance, environment and operations. Matching selectors are conjunctive across dimensions, with any match inside each dimension. Empty optional selectors are unrestricted. Unknown targets, disabled members, insufficient clearance and unmatched operations are denied. An explicit deny wins. Approval beats a standing allow. Overlapping approval rules use the shortest time limit and require security if any matching rule asks for it.

A ticket is pending for at most 24 hours. A second vote must come from a different person, even if one person has both roles. The final vote starts the lease. Expiry is exclusive: at the exact deadline the right is already gone. No timer or cleanup worker is part of the decision path. Replacing a policy closes every active or pending ticket. That conservative choice makes even an unrelated policy edit potentially disruptive; the preview includes that cost.

## History, integrity and recovery

`REPEATABLE READ READ ONLY` gives the reader a consistent workspace and journal. Point-in-time reads start at the nearest checkpoint (event 1, then every 64 events), apply subsequent commands up to the requested timestamp and evaluate expiry at that timestamp. For equal timestamps the highest sequence wins. Ordinary historical reads trust the checkpoint. A full verification starts from genesis, hashes canonical JSON with UTC timestamps, verifies predecessor links and recomputes each receipt and checkpoint. It also compares the latest timestamp, sequence, digest and state to the cached head.

The database trigger rejects updates, deletes and truncation of journal entries. The SHA-256 chain detects accidental edits and broken links. Someone with database-owner privileges can disable triggers or replace a whole chain. Preserve trusted head digests independently for `verify --anchor`. An anchor authenticates the prefix only to the extent that the external copy is trustworthy. Back up PostgreSQL separately. Replaying a journal cannot recover missing events.

The worker claims queue rows with `FOR UPDATE SKIP LOCKED`. Dequeue and ordered counter upserts share a transaction. A crash rolls both back. Multiple workers can run concurrently. Run `accessreplay worker --once` to drain the backlog or `accessreplay rebuild-counters TENANT` to reconstruct a tenant's counters from the journal. Rebuilding blocks writers for that tenant and removes old queue rows before recomputing counts. The dashboard can lag; checks always read the authoritative state.

## Operational scope

The service targets modest workspaces. Directory limits are 250 people, 100 resources and 80 rules. A full impact comparison is proportional to people × declared operations × rules. Snapshots contain all tickets and proposals, so size and serialization costs grow over time. Writes, including recorded checks, serialize per tenant. Replay pages through 64 entries at a time but remains linear in journal length. For a high-volume deployment, separate the decision log from authorization mutations, partition the journal and bound projection size before increasing throughput.

The directory is initialized from a file. Membership sync, automated issuer key rotation, provisioning connectors, rate limits and long-term archival are outside the project. Authorization isolation is enforced in the application and its tenant-qualified queries. The demo actor selector is deliberately isolated from authenticated mode. The audit log contains accepted commands and recorded evaluations; invalid API requests and authentication failures need separate operational logging.

## Compose

Set `POSTGRES_PASSWORD` to a random alphanumeric value, `ACCESSREPLAY_ISSUER` and `ACCESSREPLAY_AUDIENCE` to the issuer's values, and `ACCESSREPLAY_PUBLIC_KEY` to an absolute path to its public key. The bundled stack exposes the authenticated API on host loopback. It has no demo selector.

```sh
docker compose up --build -d
docker compose run --rm migrate init north src/accessreplay/examples/studio.json
docker compose run --rm migrate verify north
docker compose down
```

The migration job uses an advisory transaction lock and checksums previously applied migrations. Its successful exit gates the API and worker. `docker compose down` leaves the named database volume in place. For real deployments use separate migration and runtime database roles, a managed secret store, an ingress with TLS and request limits, and a dedicated database. The Compose example shares one database owner for local use.
