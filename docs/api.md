# HTTP contract

The authenticated service expects `Authorization: Bearer <token>`. In the loopback demo only, set `X-Demo-Actor` to a name from the sample directory instead. Demo identities never address an authenticated tenant. The examples below refer to a newly initialized **empty journal after its bootstrap event**, not the pre-populated browser demo.

## Deployment lease

Send each JSON object below as a separate `POST /api/commands` with a distinct UUID in `Idempotency-Key` and `Content-Type: application/json`. The authenticated subject changes between steps. Use the sequence numbers returned by the service if another client is writing to the same workspace.

| Actor | Request body | Result |
| --- | --- | --- |
| `nina` | `{"kind":"request","resource":"billing","action":"deploy","minutes":45,"reason":"Deploy invoice fix"}` | `seq=2`, `ticket=2`, pending |
| `timur` | `{"kind":"review","ticket":2,"expected":2,"lane":"reviewer","approve":true,"reason":"Change reviewed"}` | `seq=3`, pending |
| `mira` | `{"kind":"review","ticket":2,"expected":3,"lane":"security","approve":true,"reason":"Window confirmed"}` | `seq=4`, active |
| `nina` | `{"kind":"check","target":{"subject":"nina","resource":"billing","action":"deploy"}}` | `seq=5`, allow, `grant=2` |
| `mira` | `{"kind":"revoke","ticket":2,"expected":4,"reason":"Release complete"}` | `seq=6`, revoked |
| `nina` | `{"kind":"check","target":{"subject":"nina","resource":"billing","action":"deploy"}}` | `seq=7`, approval |

`expected` is the ticket's last update, not the latest event in the workspace. An unrelated check does not invalidate the review. Failure to match returns `409 stale_ticket`. A rejected vote closes the ticket immediately. A requester can withdraw their own ticket. Security can revoke any live or pending ticket.

An accepted command returns `seq`, `at`, `replayed` and its receipt. A retry of the same mutation with the same body, tenant, subject and key returns its historical receipt. A different body gets `409 idempotency_conflict`. Every live `check` needs a fresh key, even for a retry. A recorded deny is a successful evaluation with HTTP 200. Only a fresh response with `effect=allow` authorizes the caller's intended operation. The resource server still has to enforce the result and bind it to the right subject.

## Other commands

* `propose`: editor, `base` (active policy revision), `policy` (an object containing `rules`) and `reason`.
* `publish`: security, `proposal`, `approve` and `reason`. The author cannot approve or reject their own proposal. A proposal based on a superseded revision is stale.
* `suspend`: security, `person`, `disabled` and `reason`. A user cannot suspend themselves. Suspension invalidates open tickets involving that person as requester or approver. Re-enabling an account never resurrects those tickets.

Any active member can request access for themselves. Only auditors may check another person's access. The server rejects unexpected fields and requires an 8 to 500 character justification on mutations. Keep secrets and personal data out of these fields. They remain in the journal.

## Queries

| Method and path | Access and behavior |
| --- | --- |
| `GET /health` | Readiness check against PostgreSQL. |
| `GET /api/workspace` | Current directory, resources, policy, proposals and tickets filtered by role. Includes `updated` for review commands. |
| `POST /api/explain` | Body is a target object. Any member may inspect their own current access. Auditors may supply a timezone-aware ISO 8601 `at` query parameter or inspect other subjects. |
| `GET /api/history` | Auditor only. Filter by `kind`. `limit` ranges from 1 to 200. Pass the returned `before` as the exclusive cursor for the next page. |
| `POST /api/simulate` | Body is a policy. Editor, auditor or security. Add `?history=true` as an auditor for replay. |
| `GET /api/integrity` | Auditor only. Verify the chain, receipts, checkpoints and current state. |
| `GET /api/activity` | Auditor only. Hourly aggregates for the current UTC hour and previous 23 buckets. `pending` is the backlog for this workspace. |

Errors use 401 for unavailable identity, 403 for missing permissions, 404 for missing objects, 409 for state conflicts and 422 for invalid input. A database outage or clock regression may return 503. Treat errors, timeouts and unknown effects as no permission.
