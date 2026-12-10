# Backlog Curator

Backlog Curator evaluates five independent questions about a task: is it ready,
still relevant, superseded, already done, and worth doing? Each answer carries an
evidence reference or a reason why the evidence is missing. This initial package
ships a synthetic evaluator, an optional PostgreSQL queue, and integration
interfaces for application developers. It requires Python 3.11 or later.

## Try the example

From a source checkout with uv available:

```sh
uv build
uv venv .venv
printf '%s\n' "$PWD/dist/backlog_curator-0.1.0-py3-none-any.whl" | uv pip sync -
.venv/bin/backlog-curator --version
.venv/bin/backlog-curator assess --config config/curator.example.toml tests/fixtures/task.example.toml
```

The command returns JSON with five judgments and a review recommending archive
for the sample task. The impact is unknown, and the task was requested by the
owner. The command prints the proposed review and has no tracker credentials.

The TOML template declares roles, routes, adapter selectors, retention, and
coverage budgets. Copy it for your application and provide your own adapters.
The fixture CLI loads that schema and the supplied assessment evidence locally.
Production scheduling and retention enforcement belong to the integrating
application. Keep private configuration and task data outside the source tree.

## Python integration

Use `backlog_curator.schemas` for revision-bound records and
`backlog_curator.ports` for the assessor, queue, review, and writer interfaces.
Use `Curator.submit` to route ambiguous evidence and adverse recommendations to
review. The initial policy reviews every adverse recommendation, including
close, archive, and demote. Review is independent of dispatch eligibility.

Supply a trusted `ApprovalVerifier` and a `GuardedWritePort` to
`Curator.apply_review`. The verifier authenticates the current landed
decision for the exact effect and scope. The writer is responsible for checking
current authority, revisions, and fences in its owning-store transaction and
recording the effect and the operation ID together. The package includes these
interfaces and the admission gate. Signature verification and tracker writes
are provided by an integrating application.

For durable intake, install with the `postgres` extra and use PostgreSQL 15 or
later. Initialize a dedicated queue schema with `PostgresQueue.migrate()`.
Use one queue per authorized domain and supply connection parameters outside
the example config. Submit producer events and sweep subjects through
`PostgresQueue.submit`. Request identity ignores producer and urgency when
coalescing jobs but retains both in provenance. Use `run_worker` with an
assessor and curator, then use `sweep_results` with the sweep's expected input
revisions. Keep Procrastinate job records while application receipts refer to
them. Workers use the library's bounded retries. Operations must reconcile
stalled jobs before enabling unattended recovery.

## Develop and verify

```sh
uv run --with ruff ruff check src tests
uv run --with ruff ruff format --check src tests
uv run backlog-curator check-release .
uv run --extra postgres pytest tests/test_curator_contract.py tests/test_postgres_queue.py
```

Set `CURATOR_TEST_POSTGRES=1` and configure the standard libpq environment
to point to a disposable PostgreSQL database with schema creation permissions.
Each database test uses its own schema. With the opt-in unset, database tests
are skipped. Discard the disposable database after the run.

The release check verifies the reviewed example bundle by digest and checks
source text for private identifiers. Review any intentional example change
before refreshing its digest. Dependency, rights, and hosting reviews are
part of the publication process.

To upgrade, build the desired source release and install its wheel in a new
environment using the commands above with the new filename. Keep the queue
schema and database independently backed up before changing transport versions.
To uninstall, discard the dedicated virtual environment. Database retention and
removal are separate administrator actions.

Report reproducible issues with synthetic inputs and the output of
`backlog-curator --version`. Share sensitive details only through a private
channel confirmed by the maintainer.

Licensed under the [MIT License](LICENSE).
