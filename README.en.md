# AccessReplay

[![Tests](https://github.com/asumovskiy/accessreplay/actions/workflows/tests.yml/badge.svg)](https://github.com/asumovskiy/accessreplay/actions/workflows/tests.yml)

AccessReplay reconstructs temporary access at a specified point in time from a PostgreSQL event journal. In the [expiry test](tests/test_engine.py#L48-L57), the final approval at 12:03 starts a 45-minute grant. The deployment is allowed at 12:47:59.999999 UTC and requires approval again at 12:48:00. No background timer is involved.

The service also replays historical checks under a proposed policy. Provisioning and deployments remain with external systems. The Russian-language demo uses eight fictional employees and six resources. API names, command-line help and design notes are in English.

![Local dashboard showing temporary grants, hourly decisions, and the review queue](docs/dashboard.png)

## Run the demo

Use Python 3.10+ and the PostgreSQL 16 or 17 server tools. From a checkout, activate a virtual environment and run as a regular user:

```sh
python -m pip install -e .
python tools/demo_database.py
```

If the PostgreSQL tools are outside `PATH`, pass `--bin` with the directory containing `initdb` and `pg_ctl`. The launcher creates a local cluster under `build/demo-db`, generates its password, binds PostgreSQL to loopback and keeps the data between runs. Stop with Ctrl+C. You can also set `ACCESSREPLAY_DATABASE` to a dedicated PostgreSQL DSN and run `accessreplay serve --demo` directly. The demo applies migrations and seeds the reserved workspace `meridian_demo` once.

Open **[127.0.0.1:8770](http://127.0.0.1:8770/)** on the same computer. The demo lets anyone on that computer select a synthetic identity. Keep it off proxies, tunnels and shared hosts.

### A two-minute walkthrough

1. Open **Заявки** (requests). On a fresh database, Nina's deployment request `#190` has one of two approvals. The first reviewer cannot provide the second vote.
2. Click the name in the top right, choose **Мира Белова** (security), open Nina's request and enter a reason of at least eight characters. Click **Подтвердить**. The 45-minute lease starts now.
3. In **Проверка доступа**, select **Нина Ларина**, **Платёжный сервис** and **Развёртывание**. Compare the current result with the result one minute before the vote. Recording a current check adds a journal entry; explaining a past one is read-only.
4. Open **Политики** and click **Пример ограничения**. **Сравнить права** evaluates all 120 subject/resource/action combinations. **Повторить журнал** evaluates the proposed policy against actual past checks. Neither button publishes it.
5. In **Журнал аудита**, open an event to inspect its command, receipt and chain links. **Проверить целостность** reconstructs state from the beginning.

![A policy preview showing exactly which employees and operations change](docs/diff.png)

## Two questions, two comparisons

| Operation | Semantics |
| --- | --- |
| Current impact | Simulate publishing a changed policy now. This closes **all** pending tickets and live leases. Report changes in effects or approval conditions, including operations nobody has attempted. |
| Historical replay | Reconstruct the state before each recorded check and substitute the candidate rules. Keep grants only when their approval conditions match. Count changed effects. Do not invent hypothetical approvals. |

Totals cover the whole calculation. Responses sample at most 250 current changes or 100 historical ones and advertise truncation. The CLI can gate a policy change in CI. With `ACCESSREPLAY_DATABASE` set:

```sh
accessreplay diff meridian_demo src/accessreplay/examples/read-only.json --fail-on-gain
accessreplay diff meridian_demo src/accessreplay/examples/read-only.json --history
accessreplay verify meridian_demo
```

`--fail-on-gain` returns exit code 3 when a previously non-allowed operation becomes allowed. It does not block changes to approval conditions alone. Keep the `head` and `digest` from a trusted verification outside the database. A later `verify TENANT --anchor NUMBER:SHA256` checks the old link as well as the current state. This matters because a database owner can rewrite an entire unanchored journal.

## Authenticated API

`accessreplay serve` requires `ACCESSREPLAY_DATABASE`, `ACCESSREPLAY_ISSUER`, `ACCESSREPLAY_AUDIENCE` and `ACCESSREPLAY_PUBLIC_KEY` (path to a PEM RSA public key). It does not serve the demo UI. The configured issuer signs RS256 tokens containing `iss`, `aud`, `sub`, `tenant`, `iat` and `exp`. Maximum lifetime: one hour. Subjects must be local directory IDs. The service reads roles from the tenant directory. A client cannot choose its tenant or privileges in a command.

```sh
accessreplay migrate
accessreplay init north src/accessreplay/examples/studio.json
accessreplay serve
```

The OpenAPI schema lives at `/openapi.json`. Send a bearer token for `north` and a fresh UUID `Idempotency-Key` with `POST /api/commands`. For example, as subject `nina`:

```json
{
  "kind": "request",
  "resource": "billing",
  "action": "deploy",
  "minutes": 45,
  "reason": "Release the approved billing fix"
}
```

See the [HTTP contract](docs/api.md) for a complete request, review, evaluation and revocation sequence. [Design notes](docs/design.md) cover consistency, failure handling, threat assumptions and deployment with Compose.

## Tests

```sh
python -m pip install -e ".[dev,browser]"
python -m playwright install chromium
ruff check .
ruff format --check .
python -m mypy
python -m pytest -q
```

Set `ACCESSREPLAY_TEST_DATABASE` to a disposable PostgreSQL DSN for integration tests. Each test creates and drops its own randomly named schema. Set `ACCESSREPLAY_BROWSER=chromium` or `chrome` for browser tests. Tests with missing prerequisites are skipped. CI runs both on Linux and checks the package on Windows.

The dashboard uses locally hosted [Manrope fonts](src/accessreplay/web/fonts/OFL.txt) under the SIL Open Font License.
