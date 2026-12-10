"""Ports for host-owned evidence, review, authority, and writes."""

from collections.abc import Collection
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from .schemas import (
    Assessment,
    AssessmentInput,
    IntakeReceipt,
    QueueStatus,
    Trigger,
    Verdict,
)


class Assessor(Protocol):
    def __call__(self, inputs: AssessmentInput) -> Assessment:
        """Evaluate every verdict against the supplied read-only revisions."""
        ...


class Queue(Protocol):
    def submit(self, inputs: AssessmentInput, trigger: Trigger) -> IntakeReceipt: ...

    def status(self, assessment_key: str) -> QueueStatus | None: ...

    def sweep_results(
        self, producer: str, generation: str, expected: Collection[AssessmentInput]
    ) -> tuple[Assessment, ...]: ...


@dataclass(frozen=True, slots=True)
class ReviewItem:
    id: str
    assessment: Assessment
    ambiguous: tuple[Verdict, ...]
    reasons: tuple[str, ...]


class ReviewPort(Protocol):
    def record(self, review: ReviewItem) -> None:
        """Create or coalesce the review without replacing a landed decision."""
        ...

    def lookup(self, review_id: str) -> ReviewItem | None: ...


class Decision(StrEnum):
    KEEP = "keep"
    REVISE = "revise"
    AUTHORIZE = "authorize"


@dataclass(frozen=True, slots=True)
class VerifiedDecision:
    review_id: str
    owner: str
    nonce: str
    decision: Decision


class ApprovalVerifier(Protocol):
    def verify_current(self, review: ReviewItem) -> VerifiedDecision | None:
        """Authenticate the owner and landed decision against current trust and revision.

        Return authority only for the exact review and effect, with no newer refusal,
        revocation, conflicting operation, or missing proof.
        """
        ...


@dataclass(frozen=True, slots=True)
class AuthorizedOperation:
    id: str
    review: ReviewItem
    approval: VerifiedDecision


class WriteOutcome(StrEnum):
    NOT_AUTHORIZED = "not_authorized"
    COMMITTED = "committed"
    REJECTED = "rejected"
    PENDING = "pending"


class GuardedWritePort(Protocol):
    def apply_authorized(self, operation: AuthorizedOperation) -> WriteOutcome:
        """Persist intent before apply. Atomically recheck current authority, fence and
        inputs, consume the nonce, and record the effect or rejection by operation ID.
        Reconciling the same ID returns the durable outcome and never reapplies it.
        """
        ...
