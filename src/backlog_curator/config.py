"""Load versioned configuration and synthetic assessment input from TOML."""

import tomllib
from dataclasses import dataclass
from pathlib import Path

from . import CONTRACT_VERSION
from .schemas import Answer, Assessment, Verdict

_SYNTHETIC_FACTS = {
    Verdict.READY: ("prerequisites_satisfied", "unclaimed", "criteria_present"),
    Verdict.STILL_RELEVANT: ("target_supported", "need_current"),
    Verdict.SUPERSEDED: ("successor_exists", "obligations_covered"),
    Verdict.ALREADY_DONE: ("landed", "criteria_covered"),
    Verdict.WORTH_DOING: ("impact_justifies_effort",),
}


class UnsupportedConfigVersion(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class Routes:
    evidence: str
    model: str
    review: str


@dataclass(frozen=True, slots=True)
class Ports:
    evidence: str
    queue: str
    review: str
    writer: str


@dataclass(frozen=True, slots=True)
class Coverage:
    sweep_interval_minutes: int
    maximum_age_days: int
    oldest_share_percent: int

    def __post_init__(self) -> None:
        values = (
            self.sweep_interval_minutes,
            self.maximum_age_days,
            self.oldest_share_percent,
        )
        if (
            any(type(value) is not int or value < 1 for value in values)
            or self.oldest_share_percent > 100
        ):
            raise ValueError("invalid coverage budget")


@dataclass(frozen=True, slots=True)
class Config:
    schema_version: int
    roles: tuple[str, ...]
    routes: Routes
    ports: Ports
    assessment_retention_days: int
    coverage: Coverage


def read_toml(path: Path) -> dict:
    with path.open("rb") as stream:
        return tomllib.load(stream)


def load_config(path: Path) -> Config:
    data = read_toml(path)
    schema = data.pop("schema_version", None)
    if type(schema) is not int or schema != CONTRACT_VERSION:
        raise UnsupportedConfigVersion
    if data.keys() != {"roles", "routes", "ports", "retention", "coverage"}:
        raise ValueError("invalid configuration sections")
    roles = data["roles"]
    if (
        not isinstance(roles, list)
        or not roles
        or set(roles) - {"producer", "assessor", "reviewer", "writer"}
    ):
        raise ValueError("invalid configuration roles")
    retention = data["retention"]["assessment_days"]
    if type(retention) is not int or retention < 1:
        raise ValueError("retention must be a positive number of days")
    return Config(
        schema,
        tuple(roles),
        Routes(**data["routes"]),
        Ports(**data["ports"]),
        retention,
        Coverage(**data["coverage"]),
    )


def load_task(path: Path) -> Assessment:
    data = read_toml(path)
    facts = data["evidence"]
    if not isinstance(facts, dict) or facts.keys() != _SYNTHETIC_FACTS.keys():
        raise ValueError("synthetic task requires evidence for all five judgments")
    judgments = {}
    for verdict, required in _SYNTHETIC_FACTS.items():
        evidence = facts[verdict]
        if not isinstance(evidence, dict) or evidence.keys() - {
            *required,
            "reason",
            "sources",
        }:
            raise ValueError("unknown synthetic evidence field")
        values = [evidence.get(name) for name in required]
        if any(value is not None and type(value) is not bool for value in values):
            raise ValueError("synthetic evidence facts must be booleans")
        if False in values:
            value = Answer.NO
        elif None in values:
            value = Answer.UNKNOWN
        else:
            value = Answer.YES
        judgments[verdict] = {
            "value": value,
            "reason": evidence["reason"],
            "sources": evidence["sources"],
        }
    return Assessment.from_payload(
        {
            "inputs": {
                "subject": data["subject"],
                "contract": data["contract"],
                **data["revisions"],
            },
            "judgments": judgments,
            "recommendation": data.get("recommendation"),
        }
    )
