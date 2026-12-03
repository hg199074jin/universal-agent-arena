"""Delivery versions and operator decisions (BA04).

Decisions are independent append-only records (R17 constrains Run state only);
each Decision supersedes prior approvals for its claim. DeliveryVersions are
immutable per version; superseding creates a new version and never mutates the
old one. Delivery synthesis works only from decided claims and renders MD/JSON
consistently from an anonymous (blind) projection.
"""
from .version import (
    DecisionError,
    DeliveryError,
    create_decision,
    create_delivery_version,
    current_decision_version,
    supersede_delivery_version,
)
from .synthesis import build_delivery
from .validation import validate_delivery

__all__ = [
    "DecisionError",
    "DeliveryError",
    "create_decision",
    "create_delivery_version",
    "current_decision_version",
    "supersede_delivery_version",
    "build_delivery",
    "validate_delivery",
]
