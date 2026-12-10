import json
import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from backlog_curator.config import load_task
from backlog_curator.ports import Decision, VerifiedDecision, WriteOutcome
from backlog_curator.review import Curator
from backlog_curator.schemas import (
    Answer,
    Disposition,
    Effect,
    Judgment,
    Origin,
    Verdict,
)

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config/curator.example.toml"
TASK = ROOT / "tests/fixtures/task.example.toml"


def cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "backlog_curator.cli", *map(str, args)],
        capture_output=True,
        text=True,
        check=False,
        start_new_session=True,
        timeout=10,
    )


def test_template_and_synthetic_task():
    completed = cli("assess", "--config", CONFIG, TASK)
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert {
        key: item["value"] for key, item in payload["assessment"]["judgments"].items()
    } == {
        "ready": "no",
        "still_relevant": "yes",
        "superseded": "no",
        "already_done": "no",
        "worth_doing": "unknown",
    }
    assert payload["review"]["reasons"] == [
        "ambiguous_evidence",
        "protected_disposition",
    ]
    assert "operation_id" not in payload
    assert cli("--version").stdout.startswith("backlog-curator 0.1.")


def test_cli_rejects_unsupported_template(tmp_path):
    template = tmp_path / "config.toml"
    template.write_text(
        CONFIG.read_text().replace("schema_version = 1", "schema_version = 2")
    )
    completed = cli("assess", "--config", template, TASK)
    assert completed.returncode == 2
    assert "unsupported configuration schema version" in completed.stderr
    assert completed.stdout == ""


def test_cli_reassesses_when_synthetic_evidence_changes(tmp_path):
    task = tmp_path / "task.toml"
    task.write_text(
        TASK.read_text()
        .replace("prerequisites_satisfied = false", "prerequisites_satisfied = true")
        .replace(
            "The sample prerequisite is open.", "The sample prerequisite is satisfied."
        )
    )
    completed = cli("assess", "--config", CONFIG, task)
    assert completed.returncode == 0, completed.stderr
    judgments = json.loads(completed.stdout)["assessment"]["judgments"]
    assert judgments["ready"]["value"] == "yes"
    assert judgments["ready"]["sources"] == ["sample-graph"]
    assert judgments["worth_doing"]["value"] == "unknown"


class Reviews:
    def __init__(self):
        self.items = {}

    def record(self, item):
        self.items.setdefault(item.id, item)

    def lookup(self, review_id):
        return self.items.get(review_id)


class Authority:
    decision = None

    def verify_current(self, review):
        return self.decision


class Writer:
    def __init__(self):
        self.operations = []

    def apply_authorized(self, operation):
        self.operations.append(operation)
        return WriteOutcome.COMMITTED


@pytest.mark.parametrize("action", list(Disposition))
def test_owner_disposition_requires_current_exact_approval(action):
    reviews, authority, writer = Reviews(), Authority(), Writer()
    curator = Curator(reviews)
    assessment = load_task(TASK)
    assessment = replace(
        assessment,
        judgments=replace(
            assessment.judgments,
            worth_doing=Judgment(Answer.NO, "Sample demand is low.", ("sample-notes",)),
        ),
        recommendation=Effect(action, "Update the sample task."),
    )
    item = curator.submit(assessment)
    assert item is not None
    assert item.reasons == ("protected_disposition",)
    assert curator.submit(assessment).id == item.id
    assert list(reviews.items) == [item.id]
    assert writer.operations == []

    assert (
        curator.apply_review(item.id, authority, writer) is WriteOutcome.NOT_AUTHORIZED
    )
    refusal = VerifiedDecision(item.id, "sample-owner", "sample-nonce", Decision.KEEP)
    authority.decision = refusal
    assert (
        curator.apply_review(item.id, authority, writer) is WriteOutcome.NOT_AUTHORIZED
    )
    authority.decision = replace(
        refusal, review_id="different-proposal", decision=Decision.AUTHORIZE
    )
    assert (
        curator.apply_review(item.id, authority, writer) is WriteOutcome.NOT_AUTHORIZED
    )
    assert writer.operations == []

    authority.decision = replace(refusal, decision=Decision.AUTHORIZE)
    assert curator.apply_review(item.id, authority, writer) is WriteOutcome.COMMITTED
    assert curator.apply_review(item.id, authority, writer) is WriteOutcome.COMMITTED
    operation, retried = writer.operations
    assert retried.id == operation.id
    assert operation.review.assessment.recommendation == assessment.recommendation
    assert operation.approval.review_id == item.id
    changed = replace(assessment, inputs=replace(assessment.inputs, task="task-2"))
    changed_item = curator.submit(changed)
    assert changed_item.id != item.id
    assert (
        curator.apply_review(changed_item.id, authority, writer)
        is WriteOutcome.NOT_AUTHORIZED
    )
    changed_effect = replace(
        assessment, recommendation=Effect(action, "Update another field.")
    )
    changed_item = curator.submit(changed_effect)
    assert changed_item.id != item.id
    assert (
        curator.apply_review(changed_item.id, authority, writer)
        is WriteOutcome.NOT_AUTHORIZED
    )
    assert len(writer.operations) == 2


def test_unknown_evidence_escalates_without_an_adverse_recommendation():
    reviews = Reviews()
    assessment = load_task(TASK)
    subject = replace(assessment.inputs.subject, origin=Origin.AGENT_VERIFIED)
    assessment = replace(
        assessment,
        inputs=replace(assessment.inputs, subject=subject),
        recommendation=None,
    )
    item = Curator(reviews).submit(assessment)
    assert item.reasons == ("ambiguous_evidence",)
    assert item.ambiguous == (Verdict.WORTH_DOING,)
    authority, writer = Authority(), Writer()
    authority.decision = VerifiedDecision(
        item.id, "sample-owner", "sample-nonce", Decision.AUTHORIZE
    )
    assert (
        Curator(reviews).apply_review(item.id, authority, writer)
        is WriteOutcome.NOT_AUTHORIZED
    )
    assert writer.operations == []


@pytest.mark.parametrize("surface", ["config", "fixture", "new-example", "readme"])
def test_release_check_rejects_unreviewed_example_values(tmp_path, surface):
    shutil.copytree(ROOT / "config", tmp_path / "config")
    shutil.copytree(ROOT / "tests/fixtures", tmp_path / "tests/fixtures")
    shutil.copy(ROOT / "README.md", tmp_path)
    shutil.copy(ROOT / "CHANGELOG.md", tmp_path)
    assert cli("check-release", tmp_path).returncode == 0
    path, value = {
        "config": ("config/curator.example.toml", "ssh://host.invalid/team"),
        "fixture": ("tests/fixtures/task.example.toml", "unreviewed-value"),
        "new-example": ("extra.example.toml", "unreviewed-value"),
        "readme": ("README.md", "/".join(("", "home", "example-user", "work"))),
    }[surface]
    with (tmp_path / path).open("a") as example:
        example.write(f"\n# {value}\n")
    failure = cli("check-release", tmp_path)
    assert failure.returncode == 1
    assert path in failure.stderr
    assert value not in failure.stderr
