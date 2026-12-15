"""Provider-neutral discovery and authorization contracts.

These dataclasses do not grant access. Enforcement must happen server-side
at every execution and before returning sensitive metadata or cached results.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class AssetKind(str, Enum):
    SOURCE = "source"
    NAMESPACE = "namespace"
    DATASET = "dataset"
    FIELD = "field"


class Action(str, Enum):
    DISCOVER = "discover"
    QUERY = "query"
    EXPORT = "export"
    MANAGE = "manage"


@dataclass(frozen=True)
class DataAsset:
    """An opaque tenant-scoped asset identity; path is descriptive, not authorization."""
    tenant_id: str
    source_id: str
    asset_id: str
    kind: AssetKind
    display_name: str
    parent_asset_id: str | None = None
    native_path: tuple[str, ...] = ()
    classification: str = "unclassified"

    def __post_init__(self) -> None:
        if not all((self.tenant_id, self.source_id, self.asset_id)):
            raise ValueError("tenant_id, source_id and asset_id are required")
        if self.kind is AssetKind.FIELD and not self.parent_asset_id:
            raise ValueError("Field assets require a parent dataset")


@dataclass(frozen=True)
class ProviderCapabilities:
    discovery: bool = False
    schema_discovery: bool = False
    sql_query: bool = False
    native_user_auth: bool = False
    native_permission_check: bool = False
    row_filtering: bool = False
    column_masking: bool = False
    governed_export: bool = False
    cross_source_transfer: bool = False


@dataclass(frozen=True)
class AccessRequest:
    tenant_id: str
    subject_id: str
    asset: DataAsset
    action: Action
    purpose: str | None = None

    def __post_init__(self) -> None:
        if self.tenant_id != self.asset.tenant_id:
            raise ValueError("Cross-tenant asset reference denied")
        if not self.subject_id:
            raise ValueError("subject_id required")


@dataclass(frozen=True)
class AccessDecision:
    allowed: bool = False
    reason_code: str = "NOT_EVALUATED"
    policy_version: str | None = None
    evidence_ids: tuple[str, ...] = ()

    @classmethod
    def deny(cls, code: str = "NOT_AUTHORIZED") -> "AccessDecision":
        return cls(allowed=False, reason_code=code)


def combine_decisions(analytix: AccessDecision, source: AccessDecision) -> AccessDecision:
    """Both security boundaries must allow. Unknown/unverified => deny.

    A source check must be evaluated using the actual execution principal;
    this helper cannot grant or infer native source permissions.
    """
    if not analytix.allowed:
        return AccessDecision.deny("ANALYTIX_DENIED")
    if not source.allowed:
        return AccessDecision.deny("SOURCE_DENIED_OR_UNVERIFIED")
    return AccessDecision(True, "BOTH_APPROVED", analytix.policy_version,
                          analytix.evidence_ids + source.evidence_ids)
