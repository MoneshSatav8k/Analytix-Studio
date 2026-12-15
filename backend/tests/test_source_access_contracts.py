"""Self-contained contract tests; no Databricks or database required."""
import pytest
from app.data_sources.access_contracts import (
    Action, AccessDecision, AccessRequest, AssetKind, DataAsset,
    ProviderCapabilities, combine_decisions,
)


def asset(tenant="tenant_a"):
    return DataAsset(tenant, "source_1", "asset_1", AssetKind.DATASET, "Claims")


def test_cross_tenant_reference_rejected():
    with pytest.raises(ValueError, match="Cross-tenant"):
        AccessRequest("tenant_b", "user", asset(), Action.QUERY)


def test_no_permission_is_default():
    assert not AccessDecision().allowed
    assert not ProviderCapabilities().native_permission_check
    assert not ProviderCapabilities().cross_source_transfer


@pytest.mark.parametrize("analytix,source,expected", [
    (False, False, False), (False, True, False),
    (True, False, False), (True, True, True),
])
def test_composition_needs_both_approvals(analytix, source, expected):
    assert combine_decisions(AccessDecision(analytix), AccessDecision(source)).allowed is expected


def test_field_requires_parent():
    with pytest.raises(ValueError, match="parent"):
        DataAsset("a", "s", "f", AssetKind.FIELD, "sensitive")


def test_asset_path_does_not_grant_access():
    req = AccessRequest("tenant_a", "user_1", asset(), Action.QUERY)
    assert req.asset.native_path == ()
    assert not AccessDecision().allowed
