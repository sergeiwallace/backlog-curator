"""Owner review and authorization admission."""

from dataclasses import asdict

from .ports import (
    ApprovalVerifier,
    AuthorizedOperation,
    Decision,
    GuardedWritePort,
    ReviewItem,
    ReviewPort,
    WriteOutcome,
)
from .schemas import Assessment, Origin, digest


def review_for(assessment: Assessment) -> ReviewItem | None:
    ambiguous = assessment.judgments.ambiguous
    reasons = []
    if ambiguous:
        reasons.append("ambiguous_evidence")
    if assessment.recommendation is not None:
        reasons.append(
            "adverse_recommendation"
            if assessment.inputs.subject.origin is Origin.AGENT_VERIFIED
            else "protected_disposition"
        )
    if not reasons:
        return None
    identity = {
        "inputs": assessment.inputs.key,
        "effect": asdict(assessment.recommendation)
        if assessment.recommendation
        else None,
        "ambiguity": ambiguous,
    }
    return ReviewItem(digest(identity), assessment, ambiguous, tuple(reasons))


class Curator:
    def __init__(self, reviews: ReviewPort) -> None:
        self.reviews = reviews

    def submit(self, assessment: Assessment) -> ReviewItem | None:
        review = review_for(assessment)
        if review is not None:
            self.reviews.record(review)
        return review

    def apply_review(
        self, review_id: str, authority: ApprovalVerifier, writer: GuardedWritePort
    ) -> WriteOutcome:
        review = self.reviews.lookup(review_id)
        if (
            review is None
            or review.id != review_id
            or review_for(review.assessment) != review
            or review.assessment.recommendation is None
        ):
            return WriteOutcome.NOT_AUTHORIZED
        approval = authority.verify_current(review)
        if (
            approval is None
            or approval.decision is not Decision.AUTHORIZE
            or approval.review_id != review.id
            or not approval.owner
            or not approval.nonce
        ):
            return WriteOutcome.NOT_AUTHORIZED

        # The owning-store transaction rechecks authority and deduplicates this operation.
        operation_id = digest([review.id, approval.nonce])
        return writer.apply_authorized(
            AuthorizedOperation(operation_id, review, approval)
        )
