import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest

from backlog_curator.config import load_task
from backlog_curator.review import Curator
from backlog_curator.schemas import Trigger, TriggerKind

pytestmark = pytest.mark.skipif(
    os.environ.get("CURATOR_TEST_POSTGRES") != "1",
    reason="set CURATOR_TEST_POSTGRES=1 and configure libpq for a disposable database",
)
TASK = Path(__file__).parent / "fixtures/task.example.toml"


@pytest.fixture
def queue():
    import psycopg
    from psycopg import sql

    from backlog_curator.postgres import PostgresQueue

    schema = "sample_" + uuid4().hex
    try:
        with psycopg.connect("", connect_timeout=5) as connection:
            connection.execute(
                sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema))
            )
    except psycopg.Error as error:
        pytest.fail(
            f"cannot create disposable test schema ({type(error).__name__})",
            pytrace=False,
        )
    conninfo = f"connect_timeout=5 options=-csearch_path={schema}"
    backend = PostgresQueue(conninfo, domain="sample-domain")
    backend.migrate()
    backend.migrate()
    return backend, conninfo


class ReviewSink:
    def __init__(self):
        self.items = {}

    def record(self, item):
        self.items.setdefault(item.id, item)

    def lookup(self, review_id):
        return self.items.get(review_id)


def test_capacity_and_sweep_share_result_across_race_and_retry(queue):
    import psycopg

    backend, conninfo = queue
    synthetic = load_task(TASK)
    original = synthetic.inputs
    capacity = Trigger("sample-chief", TriggerKind.CAPACITY, "event-1", urgency=9)
    sweep = Trigger("sample-scheduler", TriggerKind.SWEEP, "generation-1")
    starting = Barrier(2, timeout=10)

    def submit(trigger):
        starting.wait()
        return backend.submit(original, trigger)

    with ThreadPoolExecutor(max_workers=2) as pool:
        event, periodic = list(pool.map(submit, [capacity, sweep]))

    assert backend.submit(original, capacity) == event
    assert backend.submit(original, sweep) == periodic
    assert event.job_id == periodic.job_id
    assert event.request_id != periodic.request_id
    with psycopg.connect(conninfo) as connection:
        assert connection.execute(
            "SELECT id, priority FROM procrastinate_jobs"
        ).fetchall() == [(event.job_id, 9)]
        records = connection.execute(
            "SELECT producer, kind, source_id, urgency FROM curator_requests ORDER BY kind"
        ).fetchall()
        assert records == [
            ("sample-chief", "capacity", "event-1", 9),
            ("sample-scheduler", "sweep", "generation-1", 0),
        ]
    assert backend.sweep_results(sweep.producer, sweep.source_id, [original]) == ()

    changed_evidence = replace(original, evidence="evidence-2")
    changed_contract = replace(
        original, contract=replace(original.contract, verdict_schema=2)
    )
    for revision in (changed_evidence, changed_contract):
        assert backend.submit(revision, sweep).job_id != event.job_id

    assessed = []
    reviews = ReviewSink()

    def assess(inputs):
        assessed.append(inputs)
        return replace(synthetic, inputs=inputs)

    backend.run_worker(assess, Curator(reviews), wait=False)
    assert len(assessed) == 3
    assert set(assessed) == {original, changed_evidence, changed_contract}
    assert len(reviews.items) == 3
    for revision in (original, changed_evidence, changed_contract):
        status = backend.status(revision.key)
        assert status.state == "succeeded"
        assert status.result_available is True
        expected = replace(synthetic, inputs=revision)
        assert backend.sweep_results(
            sweep.producer, sweep.source_id, [revision, revision]
        ) == (expected,)
    missing = replace(original, evidence="evidence-3")
    assert backend.sweep_results(sweep.producer, sweep.source_id, [missing]) == ()


@pytest.mark.parametrize("table", ["procrastinate_jobs", "curator_requests"])
def test_failed_enqueue_rolls_back_request_and_job(queue, table):
    import procrastinate
    import psycopg
    from psycopg import sql

    backend, conninfo = queue
    inputs = load_task(TASK).inputs
    trigger = Trigger("sample-chief", TriggerKind.CAPACITY, "event-1")
    with psycopg.connect(conninfo) as connection:
        connection.execute(
            """
            CREATE FUNCTION reject_sample_insert() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'sample enqueue failure';
            END;
            $$
            """
        )
        connection.execute(
            sql.SQL(
                "CREATE TRIGGER reject_sample BEFORE INSERT ON {} "
                "FOR EACH ROW EXECUTE FUNCTION reject_sample_insert()"
            ).format(sql.Identifier(table))
        )
    with pytest.raises((psycopg.Error, procrastinate.exceptions.ConnectorException)):
        backend.submit(inputs, trigger)

    with psycopg.connect(conninfo) as connection:
        for record in ("curator_requests", "curator_assessments", "procrastinate_jobs"):
            assert connection.execute(
                sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(record))
            ).fetchone() == (0,)
        connection.execute(
            sql.SQL("ALTER TABLE {} DISABLE TRIGGER reject_sample").format(
                sql.Identifier(table)
            )
        )
    assert backend.submit(inputs, trigger).assessment_key == inputs.key
