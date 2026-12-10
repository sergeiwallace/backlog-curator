"""PostgreSQL request and result records on the Procrastinate transport."""

from collections.abc import Collection
from dataclasses import asdict
from importlib.resources import files

import procrastinate
import psycopg
from procrastinate.job_context import JobContext
from psycopg.types.json import Jsonb

from .ports import Assessor
from .review import Curator
from .schemas import Assessment, AssessmentInput, IntakeReceipt, QueueStatus, Trigger

_TASK = "backlog_curator.assess"
_QUEUE = "backlog_curator"
_HEARTBEAT_LIMIT = 30


class PostgresQueue:
    """Use a dedicated queue schema in an authorized domain database."""

    def __init__(self, conninfo: str, *, domain: str) -> None:
        if not domain:
            raise ValueError("queue requires a domain")
        self._conninfo = conninfo
        self._domain = domain

    def _app(self) -> procrastinate.App:
        return procrastinate.App(
            connector=procrastinate.PsycopgConnector(conninfo=self._conninfo)
        )

    def migrate(self) -> None:
        """Install the pinned transport schema and the initial application migration."""
        migration = files("backlog_curator").joinpath("migrations/001_queue.sql")
        with psycopg.connect(self._conninfo) as connection:
            connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(current_schema() || %s, 0))",
                (":backlog_curator",),
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS curator_schema_migrations (
                    version integer PRIMARY KEY
                )
                """
            )
            installed = connection.execute(
                "SELECT 1 FROM curator_schema_migrations WHERE version = 1"
            ).fetchone()
            if installed is None:
                connection.execute(self._app().schema_manager.get_schema())
                connection.execute(migration.read_text(encoding="utf-8"))
                connection.execute("INSERT INTO curator_schema_migrations VALUES (1)")

    def submit(self, inputs: AssessmentInput, trigger: Trigger) -> IntakeReceipt:
        if inputs.subject.domain != self._domain:
            raise ValueError("assessment domain does not match this queue")
        key = inputs.key
        with psycopg.connect(self._conninfo) as connection:
            # The transaction commits the identity, library job, and trigger together.
            created = connection.execute(
                """
                INSERT INTO curator_assessments (key, inputs) VALUES (%s, %s)
                ON CONFLICT (key) DO NOTHING RETURNING key
                """,
                (key, Jsonb(asdict(inputs))),
            ).fetchone()
            if created:
                job_id = (
                    self._app()
                    .configure_task(
                        _TASK,
                        connection=connection,
                        queue=_QUEUE,
                        lock=inputs.subject.identity,
                        lock_mode="mutex",
                        priority=trigger.urgency,
                    )
                    .defer(assessment_key=key)
                )
                connection.execute(
                    "UPDATE curator_assessments SET job_id = %s WHERE key = %s",
                    (job_id, key),
                )
            else:
                (job_id,) = connection.execute(
                    "SELECT job_id FROM curator_assessments WHERE key = %s", (key,)
                ).fetchone()
                connection.execute(
                    """
                    UPDATE procrastinate_jobs SET priority = %s
                    WHERE id = %s AND status = 'todo' AND priority < %s
                    """,
                    (trigger.urgency, job_id, trigger.urgency),
                )
            request = connection.execute(
                """
                INSERT INTO curator_requests (assessment_key, producer, kind, source_id, urgency)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (assessment_key, producer, kind, source_id) DO NOTHING
                RETURNING id
                """,
                (
                    key,
                    trigger.producer,
                    trigger.kind,
                    trigger.source_id,
                    trigger.urgency,
                ),
            ).fetchone()
            if request is None:
                request = connection.execute(
                    """
                    SELECT id FROM curator_requests
                    WHERE assessment_key = %s AND producer = %s AND kind = %s AND source_id = %s
                    """,
                    (key, trigger.producer, trigger.kind, trigger.source_id),
                ).fetchone()
            (request_id,) = request
        return IntakeReceipt(request_id, job_id, key)

    def status(self, assessment_key: str) -> QueueStatus | None:
        with psycopg.connect(self._conninfo) as connection:
            row = connection.execute(
                """
                SELECT a.job_id, j.status, a.review_routed
                FROM curator_assessments a JOIN procrastinate_jobs j ON j.id = a.job_id
                WHERE a.key = %s
                """,
                (assessment_key,),
            ).fetchone()
        return QueueStatus(assessment_key, *row) if row else None

    def sweep_results(
        self, producer: str, generation: str, expected: Collection[AssessmentInput]
    ) -> tuple[Assessment, ...]:
        keys = {
            inputs.key for inputs in expected if inputs.subject.domain == self._domain
        }
        with psycopg.connect(self._conninfo) as connection:
            rows = connection.execute(
                """
                SELECT a.result FROM curator_assessments a
                WHERE a.review_routed AND a.key = ANY(%s) AND EXISTS (
                    SELECT 1 FROM curator_requests r
                    WHERE r.assessment_key = a.key AND r.kind = 'sweep'
                    AND r.producer = %s AND r.source_id = %s
                )
                ORDER BY a.key
                """,
                (list(keys), producer, generation),
            ).fetchall()
        return tuple(Assessment.from_payload(result) for (result,) in rows)

    def run_worker(
        self, assessor: Assessor, curator: Curator, *, wait: bool = True
    ) -> None:
        """Run the assessor and route its durable recommendations through the review port."""
        app = self._app()

        @app.task(
            name=_TASK,
            queue=_QUEUE,
            pass_context=True,
            retry=procrastinate.RetryStrategy(max_attempts=3, exponential_wait=2),
        )
        def evaluate(context: JobContext, assessment_key: str) -> None:
            self._evaluate(context, assessment_key, assessor, curator)

        app.run_worker(
            queues=[_QUEUE], wait=wait, stalled_worker_timeout=_HEARTBEAT_LIMIT
        )

    def _evaluate(
        self, context: JobContext, key: str, assessor: Assessor, curator: Curator
    ) -> None:
        job = context.job
        with psycopg.connect(self._conninfo) as connection:
            inputs, result, routed = connection.execute(
                "SELECT inputs, result, review_routed FROM curator_assessments WHERE key = %s",
                (key,),
            ).fetchone()
        if routed:
            return

        snapshot = AssessmentInput.from_payload(inputs)
        if result is None:
            assessment = assessor(snapshot)
            if assessment.inputs != snapshot:
                raise ValueError("assessment revisions do not match the queued inputs")
            result = asdict(assessment)
            with psycopg.connect(self._conninfo) as connection:
                # Procrastinate serializes claim changes on this row. Verify the current
                # attempt and database heartbeat while holding the same row lock.
                current = connection.execute(
                    """
                    SELECT 1 FROM procrastinate_jobs j
                    JOIN procrastinate_workers w ON w.id = j.worker_id
                    WHERE j.id = %s AND j.worker_id = %s AND j.attempts = %s
                    AND j.status = 'doing' AND NOT j.abort_requested
                    AND w.last_heartbeat > clock_timestamp() - %s * interval '1 second'
                    FOR UPDATE OF j
                    """,
                    (job.id, job.worker_id, job.attempts, _HEARTBEAT_LIMIT),
                ).fetchone()
                if current is None:
                    raise RuntimeError(
                        "assessment job no longer holds the current claim"
                    )
                connection.execute(
                    "UPDATE curator_assessments SET result = %s WHERE key = %s",
                    (Jsonb(result), key),
                )

        # A retry reads the stored result and coalesces the same review if delivery
        # or its acknowledgement was interrupted.
        curator.submit(Assessment.from_payload(result))
        with psycopg.connect(self._conninfo) as connection:
            connection.execute(
                "UPDATE curator_assessments SET review_routed = true "
                "WHERE key = %s AND NOT review_routed",
                (key,),
            )
