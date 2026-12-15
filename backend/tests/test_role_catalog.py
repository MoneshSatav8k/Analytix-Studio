from app.services.role_catalog import (
    ADMIN_ONLY_PERMISSION_CODES,
    DOMAIN_ROLES,
    MANAGED_TAB_PERMISSIONS,
    PERMISSION_CATALOG,
    TENANT_ADMIN_ROLE_KEY,
    TENANT_ADMIN_ROLE_NAME,
    TENANT_ADMIN_TEMPLATE,
    apply_restrictive_feature_overrides,
    default_role_name,
    role_templates_for_industry,
)


def test_every_domain_has_exactly_one_protected_tenant_admin():
    for industry in DOMAIN_ROLES:
        templates = role_templates_for_industry(industry)
        admins = [r for r in templates if r.key == TENANT_ADMIN_ROLE_KEY]
        assert len(admins) == 1, industry
        assert admins[0].name == TENANT_ADMIN_ROLE_NAME


def test_tenant_admin_has_every_reserved_admin_permission():
    assert ADMIN_ONLY_PERMISSION_CODES.issubset(set(TENANT_ADMIN_TEMPLATE.permissions))


def test_business_roles_never_receive_reserved_admin_permissions():
    for industry, roles in DOMAIN_ROLES.items():
        for role in roles:
            leaked = set(role.permissions) & ADMIN_ONLY_PERMISSION_CODES
            assert not leaked, f"{industry}/{role.name} leaked {sorted(leaked)}"


def test_templates_never_expose_legacy_implementation_roles():
    for industry in DOMAIN_ROLES:
        names = [r.name for r in role_templates_for_industry(industry)]
        assert "Team Member" not in names
        assert not any(name.startswith("Custom —") for name in names)


def test_default_role_is_real_business_role_not_tenant_admin():
    for industry, roles in DOMAIN_ROLES.items():
        default = default_role_name(industry)
        assert default != TENANT_ADMIN_ROLE_NAME
        assert default in {r.name for r in roles}


def test_all_template_permissions_exist_in_catalog():
    known = set(PERMISSION_CATALOG)
    for industry in DOMAIN_ROLES:
        for role in role_templates_for_industry(industry):
            unknown = set(role.permissions) - known
            assert not unknown, f"{industry}/{role.name} has unknown permissions {sorted(unknown)}"


def test_role_names_and_keys_are_unique_within_each_domain():
    for industry in DOMAIN_ROLES:
        templates = role_templates_for_industry(industry)
        names = [r.name.lower() for r in templates]
        keys = [r.key for r in templates]
        assert len(names) == len(set(names)), industry
        assert len(keys) == len(set(keys)), industry


def test_manage_tabs_can_never_manage_admin_permissions():
    assert not (set(MANAGED_TAB_PERMISSIONS) & ADMIN_ONLY_PERMISSION_CODES)
    assert set(MANAGED_TAB_PERMISSIONS) == {
        "data:query",
        "genie:access",
        "usecase:access",
        "dashboard:manage",
    }


def test_feature_override_can_revoke_genie_without_changing_role():
    base = {"data:query", "genie:access", "dashboard:manage"}
    effective = apply_restrictive_feature_overrides(
        base, [("genie:access", False)]
    )
    assert "genie:access" not in effective
    assert "data:query" in effective
    assert "dashboard:manage" in effective


def test_feature_override_cannot_elevate_beyond_role():
    base = {"data:query"}
    effective = apply_restrictive_feature_overrides(
        base, [("genie:access", True), ("semantic:manage", True)]
    )
    assert effective == {"data:query"}
