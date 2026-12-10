"""Revision-bound assessment and producer records."""

import hashlib
import json
from dataclasses import asdict, dataclass, fields
from enum import StrEnum


def digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


class Origin(StrEnum):
    OWNER_REQUESTED = "owner_requested"
    UNVERIFIED = "unverified"
    AGENT_VERIFIED = "agent_verified"


class Verdict(StrEnum):
    READY = "ready"
    STILL_RELEVANT = "still_relevant"
    SUPERSEDED = "superseded"
    ALREADY_DONE = "already_done"
    WORTH_DOING = "worth_doing"


class Answer(StrEnum):
    YES = "yes"
    NO = "no"
    UNKNOWN = "unknown"


class Disposition(StrEnum):
    CLOSE = "close"
    ARCHIVE = "archive"
    DEMOTE = "demote"


@dataclass(frozen=True, slots=True)
class Subject:
    domain: str
    store: str
    key: str
    origin: Origin

    def __post_init__(self) -> None:
        object.__setattr__(self, "origin", Origin(self.origin))
        if not all(
            isinstance(x, str) and x.strip()
            for x in (self.domain, self.store, self.key)
        ):
            raise ValueError("subject requires domain, store, and stable key")

    @property
    def identity(self) -> str:
        return digest([self.domain, self.store, self.key])


@dataclass(frozen=True, slots=True)
class EvaluationContract:
    policy: str
    rubric: str
    verdict_schema: int

    def __post_init__(self) -> None:
        if type(self.verdict_schema) is not int or self.verdict_schema < 1:
            raise ValueError("verdict schema must be a positive integer")


@dataclass(frozen=True, slots=True)
class AssessmentInput:
    subject: Subject
    task: str
    graph: str
    ask: str
    target: str
    evidence: str
    contract: EvaluationContract

    def __post_init__(self) -> None:
        revisions = (self.task, self.graph, self.ask, self.target, self.evidence)
        revisions += (self.contract.policy, self.contract.rubric)
        if not all(isinstance(x, str) and x.strip() for x in revisions):
            raise ValueError(
                "assessment inputs require explicit source and contract revisions"
            )

    @property
    def key(self) -> str:
        return digest(asdict(self))

    @classmethod
    def from_payload(cls, payload: dict) -> "AssessmentInput":
        subject = Subject(**payload["subject"])
        contract = EvaluationContract(**payload["contract"])
        revisions = {
            key: value
            for key, value in payload.items()
            if key not in ("subject", "contract")
        }
        return cls(subject=subject, contract=contract, **revisions)


@dataclass(frozen=True, slots=True)
class Judgment:
    value: Answer
    reason: str
    sources: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "value", Answer(self.value))
        if not isinstance(self.sources, (tuple, list)) or not all(
            isinstance(x, str) and x.strip() for x in self.sources
        ):
            raise ValueError("judgment sources must be reference strings")
        object.__setattr__(self, "sources", tuple(self.sources))
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("judgment requires a reason")
        if self.value is not Answer.UNKNOWN and not self.sources:
            raise ValueError("a yes or no judgment requires an evidence reference")


@dataclass(frozen=True, slots=True)
class Judgments:
    ready: Judgment
    still_relevant: Judgment
    superseded: Judgment
    already_done: Judgment
    worth_doing: Judgment

    @property
    def ambiguous(self) -> tuple[Verdict, ...]:
        return tuple(
            Verdict(item.name)
            for item in fields(self)
            if getattr(self, item.name).value is Answer.UNKNOWN
        )


@dataclass(frozen=True, slots=True)
class Effect:
    action: Disposition
    effect: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "action", Disposition(self.action))
        if not isinstance(self.effect, str) or not self.effect.strip():
            raise ValueError("a disposition requires an exact proposed effect")


@dataclass(frozen=True, slots=True)
class Assessment:
    inputs: AssessmentInput
    judgments: Judgments
    recommendation: Effect | None = None

    @classmethod
    def from_payload(cls, payload: dict) -> "Assessment":
        return cls(
            inputs=AssessmentInput.from_payload(payload["inputs"]),
            judgments=Judgments(
                **{
                    key: Judgment(**value)
                    for key, value in payload["judgments"].items()
                }
            ),
            recommendation=Effect(**payload["recommendation"])
            if payload["recommendation"]
            else None,
        )


class TriggerKind(StrEnum):
    CAPACITY = "capacity"
    PRIORITY = "priority"
    REPAIR = "repair"
    SWEEP = "sweep"


@dataclass(frozen=True, slots=True)
class Trigger:
    producer: str
    kind: TriggerKind
    source_id: str
    urgency: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", TriggerKind(self.kind))
        if not all(
            isinstance(x, str) and x.strip() for x in (self.producer, self.source_id)
        ):
            raise ValueError("trigger requires producer and source identity")
        if type(self.urgency) is not int or not 0 <= self.urgency <= 2**31 - 1:
            raise ValueError("trigger urgency must be a nonnegative PostgreSQL integer")


@dataclass(frozen=True, slots=True)
class IntakeReceipt:
    request_id: int
    job_id: int
    assessment_key: str


@dataclass(frozen=True, slots=True)
class QueueStatus:
    assessment_key: str
    job_id: int
    state: str
    result_available: bool
