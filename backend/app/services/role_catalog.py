"""Analytix built-in domain role catalog and RBAC helpers.

The catalog deliberately separates:
- platform administration (Platform Super Admin, stored in the platform DB),
- tenant governance (the protected Tenant Admin role), and
- ordinary business/analytics personas.

Only Tenant Admin may receive the reserved tenant-governance permissions.
Business roles may query governed data and use user-facing features, but they
cannot configure the semantic layer or data-access policy.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from sqlalchemy import text
from sqlalchemy.orm import Session

RBAC_CATALOG_VERSION = 1
TENANT_ADMIN_ROLE_KEY = "tenant_admin"
TENANT_ADMIN_ROLE_NAME = "Tenant Admin"
LEGACY_PERSONAL_ROLE_PREFIX = "Custom —"
LEGACY_TEAM_MEMBER_ROLE = "Team Member"

PERMISSION_CATALOG: dict[str, str] = {
    "data:query": "Use Ask AI and run governed analytical queries",
    "genie:access": "Use the Genie analytical workspace",
    "usecase:access": "View and run approved Use Cases",
    "usecase:manage": "Create, edit, preview and delete Use Cases",
    "dashboard:manage": "View and manage analytical dashboards",
    "audit:view": "View tenant governance activity and review context",
    "governance:manage": "Approve, reject or hold governed HITL requests",
    "tenant:manage": "Legacy tenant-management compatibility permission",
    "tenant:admin": "Protected Tenant Admin capability",
    "data_access:manage": "Manage tenant data-access grants, overrides and enforcement",
    "semantic:manage": "Manage the tenant semantic/business layer",
    "schema:read_all": "Administrative visibility across all onboarded tenant schemas and tables",
}

# Manage Tabs may only REDUCE these role-granted feature permissions. It can
# never grant an admin capability or elevate a user beyond their role.
MANAGED_TAB_PERMISSIONS: dict[str, str] = {
    "data:query": "Ask AI",
    "genie:access": "Genie",
    "usecase:access": "Use Cases",
    "dashboard:manage": "Dashboards",
}

ADMIN_ONLY_PERMISSION_CODES = frozenset({
    "tenant:admin",
    "data_access:manage",
    "semantic:manage",
    "schema:read_all",
})


def apply_restrictive_feature_overrides(
    base_permissions: Iterable[str],
    overrides: Iterable[tuple[str, bool]],
) -> set[str]:
    """Apply per-user tab settings without ever granting new permissions.

    Only an explicit ``enabled=False`` can change effective access, and only
    for a code the role already granted. ``enabled=True`` never adds a missing
    permission; role assignment is the only privilege-granting operation.
    """
    base = set(base_permissions)
    effective = set(base)
    for code, enabled in overrides:
        if code in base and not bool(enabled):
            effective.discard(code)
    return effective

BASE_ANALYTICS_PERMISSIONS = (
    "data:query",
    "genie:access",
    "usecase:access",
    "dashboard:manage",
)

TENANT_ADMIN_PERMISSIONS = (
    *BASE_ANALYTICS_PERMISSIONS,
    "usecase:manage",
    "audit:view",
    "governance:manage",
    "tenant:manage",
    "tenant:admin",
    "data_access:manage",
    "semantic:manage",
    "schema:read_all",
)

GOVERNANCE_ROLE_PERMISSIONS = (
    *BASE_ANALYTICS_PERMISSIONS,
    "audit:view",
    "governance:manage",
)

EXECUTIVE_ROLE_PERMISSIONS = (
    *BASE_ANALYTICS_PERMISSIONS,
    "audit:view",
)


@dataclass(frozen=True)
class RoleTemplate:
    key: str
    name: str
    description: str
    permissions: tuple[str, ...] = BASE_ANALYTICS_PERMISSIONS


def _key(name: str) -> str:
    import re
    value = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    return value or "role"


def _role(name: str, description: str, permissions: tuple[str, ...] = BASE_ANALYTICS_PERMISSIONS) -> RoleTemplate:
    return RoleTemplate(_key(name), name, description, permissions)


TENANT_ADMIN_TEMPLATE = RoleTemplate(
    TENANT_ADMIN_ROLE_KEY,
    TENANT_ADMIN_ROLE_NAME,
    "Protected tenant governance administrator. Manages Data Access and the Semantic Layer for this tenant.",
    TENANT_ADMIN_PERMISSIONS,
)

# These are product role templates: common analytical personas that cover the
# domains supported by Analytix. Tenants can still add intentionally named
# custom business roles, but opaque implementation roles are never shown.
DOMAIN_ROLES: dict[str, tuple[RoleTemplate, ...]] = {
    "insurance": (
        _role("Executive", "Executive insurance performance and risk oversight", EXECUTIVE_ROLE_PERMISSIONS),
        _role("Underwriting Manager", "Underwriting portfolio, pricing and risk oversight"),
        _role("Underwriter", "Policy risk assessment and underwriting analysis"),
        _role("Claims Director", "Claims portfolio and operational leadership", EXECUTIVE_ROLE_PERMISSIONS),
        _role("Claims Manager", "Claims operations and team performance management"),
        _role("Claims Analyst", "Claims trend, severity and operational analysis"),
        _role("Actuarial Manager", "Actuarial portfolio and pricing leadership"),
        _role("Actuary", "Pricing, reserving and loss-ratio analysis"),
        _role("Actuarial Analyst", "Actuarial reporting and portfolio analysis"),
        _role("Risk Manager", "Enterprise and portfolio risk monitoring", GOVERNANCE_ROLE_PERMISSIONS),
        _role("Fraud / SIU Analyst", "Fraud, anomaly and special-investigation analysis", GOVERNANCE_ROLE_PERMISSIONS),
        _role("Compliance Manager", "Insurance regulatory and compliance oversight", GOVERNANCE_ROLE_PERMISSIONS),
        _role("Product Manager", "Insurance product performance and portfolio analysis"),
        _role("Policy Administration Manager", "Policy servicing and administration analytics"),
        _role("Distribution / Sales Manager", "Agency, broker and distribution performance analytics"),
        _role("Reinsurance Manager", "Reinsurance exposure and treaty performance analysis"),
        _role("Finance Analyst", "Insurance finance, profitability and expense analysis"),
        _role("Customer Service Manager", "Customer service and retention analysis"),
    ),
    "banking": (
        _role("Executive", "Executive banking performance and risk oversight", EXECUTIVE_ROLE_PERMISSIONS),
        _role("Retail Banking Manager", "Retail banking portfolio performance"),
        _role("Corporate Banking Manager", "Corporate banking portfolio performance"),
        _role("Branch Manager", "Branch operations, deposits and sales analysis"),
        _role("Relationship Manager", "Customer portfolio and relationship analysis"),
        _role("Credit Risk Manager", "Credit risk, delinquency and portfolio oversight", GOVERNANCE_ROLE_PERMISSIONS),
        _role("Credit Analyst", "Credit portfolio and borrower-risk analysis"),
        _role("Loan Portfolio Manager", "Loan portfolio performance and asset-quality analysis"),
        _role("Collections Manager", "Collections, delinquency and recovery performance"),
        _role("Deposit / Product Manager", "Deposit and banking product performance"),
        _role("Treasury / ALM Manager", "Liquidity, treasury and asset-liability analysis"),
        _role("Fraud Analyst", "Transaction and account fraud analysis", GOVERNANCE_ROLE_PERMISSIONS),
        _role("AML Analyst", "AML monitoring and financial-crime analysis", GOVERNANCE_ROLE_PERMISSIONS),
        _role("Compliance Officer", "Banking regulatory and compliance oversight", GOVERNANCE_ROLE_PERMISSIONS),
        _role("Finance / FP&A Analyst", "Bank finance, profitability and planning analysis"),
    ),
    "financial_services": (
        _role("Executive", "Executive financial-services oversight", EXECUTIVE_ROLE_PERMISSIONS),
        _role("Portfolio Manager", "Portfolio performance and allocation analysis"),
        _role("Investment Analyst", "Investment, security and portfolio analysis"),
        _role("Wealth Manager", "Client wealth and portfolio analytics"),
        _role("Relationship Manager", "Client relationship and book-of-business analysis"),
        _role("Risk Manager", "Investment and enterprise risk oversight", GOVERNANCE_ROLE_PERMISSIONS),
        _role("Compliance / AML Analyst", "Compliance, AML and conduct analytics", GOVERNANCE_ROLE_PERMISSIONS),
        _role("Operations Manager", "Financial-services operations performance"),
        _role("Product Manager", "Financial product performance and adoption analysis"),
        _role("Finance Analyst", "Finance, margin and planning analysis"),
        _role("Research Analyst", "Market and investment research analytics"),
    ),
    "healthcare": (
        _role("Executive / Hospital Administrator", "Executive clinical and operational oversight", EXECUTIVE_ROLE_PERMISSIONS),
        _role("Clinical Operations Manager", "Clinical operations and throughput analysis"),
        _role("Department Head", "Department performance and capacity analysis"),
        _role("Nursing Operations Manager", "Nursing staffing and care-delivery analysis"),
        _role("Revenue Cycle Manager", "Revenue-cycle, billing and collection analytics"),
        _role("Billing / Claims Analyst", "Billing and payer-claims analysis"),
        _role("Quality & Patient Safety Manager", "Quality, safety and outcomes governance", GOVERNANCE_ROLE_PERMISSIONS),
        _role("Population Health Analyst", "Population-health and cohort analysis"),
        _role("Healthcare Analyst", "General healthcare operational analysis"),
        _role("Pharmacy Manager", "Pharmacy utilization, inventory and cost analysis"),
        _role("Supply Chain Manager", "Clinical supply-chain and inventory analysis"),
        _role("Finance Analyst", "Healthcare finance and profitability analysis"),
        _role("Compliance Officer", "Healthcare compliance and regulatory oversight", GOVERNANCE_ROLE_PERMISSIONS),
    ),
    "retail": (
        _role("Executive", "Executive retail performance oversight", EXECUTIVE_ROLE_PERMISSIONS),
        _role("Regional Manager", "Regional store and commercial performance"),
        _role("Store Manager", "Store operations and sales performance"),
        _role("Merchandising Manager", "Merchandising and assortment analysis"),
        _role("Category Manager", "Category performance and assortment analytics"),
        _role("Inventory Manager", "Inventory, stock and availability analysis"),
        _role("Demand Planner", "Demand forecasting and replenishment analytics"),
        _role("Supply Chain Manager", "Retail supply-chain performance analysis"),
        _role("Pricing / Promotion Analyst", "Price, promotion and elasticity analysis"),
        _role("E-commerce Manager", "Digital commerce performance analysis"),
        _role("Customer / Loyalty Analyst", "Customer, loyalty and retention analysis"),
        _role("Loss Prevention Analyst", "Shrinkage and loss-prevention analysis", GOVERNANCE_ROLE_PERMISSIONS),
        _role("Retail Analyst", "General retail business analysis"),
        _role("Finance Analyst", "Retail finance and profitability analysis"),
    ),
    "manufacturing": (
        _role("Executive", "Executive manufacturing performance oversight", EXECUTIVE_ROLE_PERMISSIONS),
        _role("Plant Manager", "Plant performance, throughput and cost analytics"),
        _role("Production Manager", "Production efficiency and output analysis"),
        _role("Quality Manager", "Quality, defects and process-control analysis", GOVERNANCE_ROLE_PERMISSIONS),
        _role("Maintenance Manager", "Maintenance reliability and downtime analysis"),
        _role("Operations Analyst", "Manufacturing operations and productivity analysis"),
        _role("Process Engineer / Analyst", "Process performance and optimization analytics"),
        _role("Supply Chain Manager", "Manufacturing supply-chain performance"),
        _role("Procurement Manager", "Supplier, sourcing and procurement analytics"),
        _role("Inventory Manager", "Material and finished-goods inventory analysis"),
        _role("EHS Manager", "Environment, health and safety analytics", GOVERNANCE_ROLE_PERMISSIONS),
        _role("Finance Analyst", "Manufacturing cost and profitability analysis"),
    ),
    "logistics": (
        _role("Executive", "Executive logistics performance oversight", EXECUTIVE_ROLE_PERMISSIONS),
        _role("Operations Manager", "End-to-end logistics operations analysis"),
        _role("Warehouse Manager", "Warehouse productivity and capacity analysis"),
        _role("Transportation Manager", "Transportation cost and service analysis"),
        _role("Fleet Manager", "Fleet utilization, maintenance and cost analysis"),
        _role("Route / Network Planner", "Network, route and capacity analysis"),
        _role("Last-Mile Manager", "Last-mile delivery and SLA performance"),
        _role("Inventory Manager", "Logistics inventory and stock-flow analysis"),
        _role("Customer Service Manager", "Shipment service and customer performance"),
        _role("Procurement Manager", "Carrier and supplier procurement analytics"),
        _role("Logistics Analyst", "General transportation and logistics analysis"),
        _role("Finance Analyst", "Logistics cost and profitability analysis"),
    ),
    "fmcg": (
        _role("Executive", "Executive FMCG performance oversight", EXECUTIVE_ROLE_PERMISSIONS),
        _role("Sales Manager", "Sales and market performance analytics"),
        _role("Channel / Distributor Manager", "Distributor and channel performance"),
        _role("Brand Manager", "Brand performance and consumer analytics"),
        _role("Category Manager", "Category and portfolio analysis"),
        _role("Trade Marketing Manager", "Trade promotion and execution analytics"),
        _role("Demand Planner", "Demand forecasting and planning analytics"),
        _role("Supply Planner", "Supply and fulfillment planning analytics"),
        _role("Manufacturing Operations Manager", "FMCG production performance analysis"),
        _role("Inventory Manager", "Inventory and availability analysis"),
        _role("Sales Analyst", "Sales, channel and product analysis"),
        _role("Finance Analyst", "FMCG finance and profitability analysis"),
    ),
    "education": (
        _role("Institution Administrator", "Executive institutional oversight", EXECUTIVE_ROLE_PERMISSIONS),
        _role("Academic Head", "Academic performance and program oversight"),
        _role("Department Head", "Department and faculty performance analysis"),
        _role("Admissions Manager", "Admissions funnel and enrollment analysis"),
        _role("Student Success Manager", "Retention, progression and student-success analysis"),
        _role("Examination Manager", "Assessment and examination analytics"),
        _role("Placement / Career Manager", "Placement and career-outcome analysis"),
        _role("Academic Analyst", "General academic and student analysis"),
        _role("Finance Manager", "Education finance and fee analysis"),
        _role("Operations Manager", "Campus and institutional operations analysis"),
    ),
    "real_estate": (
        _role("Executive", "Executive real-estate portfolio oversight", EXECUTIVE_ROLE_PERMISSIONS),
        _role("Portfolio / Asset Manager", "Asset and portfolio performance analysis"),
        _role("Property Manager", "Property operations and occupancy analysis"),
        _role("Leasing Manager", "Leasing pipeline and occupancy analytics"),
        _role("Sales Manager", "Sales pipeline and conversion analysis"),
        _role("Project / Construction Manager", "Project progress, cost and schedule analysis"),
        _role("Facility Manager", "Facility operations and maintenance analysis"),
        _role("CRM Manager", "Customer and lead relationship analysis"),
        _role("Procurement Manager", "Vendor and procurement analysis"),
        _role("Real Estate Analyst", "General market, asset and portfolio analysis"),
        _role("Finance Analyst", "Property finance, yield and profitability analysis"),
    ),
    "other": (
        _role("Executive", "Executive business performance oversight", EXECUTIVE_ROLE_PERMISSIONS),
        _role("Business Manager", "Business performance and team analysis"),
        _role("Operations Manager", "Operational performance analysis"),
        _role("Business Analyst", "General business analysis"),
        _role("Data Analyst", "General analytical and reporting access"),
        _role("Finance Analyst", "Finance and profitability analysis"),
        _role("Read Only Viewer", "Governed analytical viewing access", ("usecase:access", "dashboard:manage")),
    ),
}

DEFAULT_ROLE_BY_INDUSTRY = {
    "insurance": "Claims Analyst",
    "banking": "Credit Analyst",
    "financial_services": "Investment Analyst",
    "healthcare": "Healthcare Analyst",
    "retail": "Retail Analyst",
    "manufacturing": "Operations Analyst",
    "logistics": "Logistics Analyst",
    "fmcg": "Sales Analyst",
    "education": "Academic Analyst",
    "real_estate": "Real Estate Analyst",
    "other": "Business Analyst",
}


def normalize_industry(industry: str | None) -> str:
    value = (industry or "other").strip().lower()
    aliases = {
        "financial services": "financial_services",
        "financial-services": "financial_services",
        "real estate": "real_estate",
        "real-estate": "real_estate",
    }
    value = aliases.get(value, value)
    return value if value in DOMAIN_ROLES else "other"


def role_templates_for_industry(industry: str | None) -> tuple[RoleTemplate, ...]:
    key = normalize_industry(industry)
    return (TENANT_ADMIN_TEMPLATE, *DOMAIN_ROLES[key])


def default_role_name(industry: str | None) -> str:
    return DEFAULT_ROLE_BY_INDUSTRY[normalize_industry(industry)]


def _ensure_schema_sqlalchemy(db: Session) -> None:
    db.execute(text("ALTER TABLE roles ADD COLUMN IF NOT EXISTS role_key TEXT"))
    db.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_roles_role_key ON roles(role_key) WHERE role_key IS NOT NULL"))
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS user_feature_overrides (
            user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            permission_code TEXT NOT NULL,
            enabled BOOLEAN NOT NULL DEFAULT true,
            updated_by TEXT,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            PRIMARY KEY (user_id, permission_code)
        )
    """))
    db.execute(text("""
        CREATE TABLE IF NOT EXISTS rbac_catalog_state (
            id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id=1),
            version INT NOT NULL,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """))
    for code, description in PERMISSION_CATALOG.items():
        db.execute(
            text("INSERT INTO permissions(code,description) VALUES (:code,:description) ON CONFLICT(code) DO UPDATE SET description=EXCLUDED.description"),
            {"code": code, "description": description},
        )


def seed_domain_roles(db: Session, industry: str | None, *, migrate_legacy_team_member: bool = False) -> dict:
    """Ensure built-in roles exist in one tenant DB.

    This is idempotent. Built-in role permissions are synchronized to the
    catalog; intentionally named custom roles (role_key IS NULL) are left alone.
    Legacy opaque Custom — UUID roles are also left in place for assigned users
    but are hidden by admin listing endpoints until the user is moved to a real
    business role.
    """
    _ensure_schema_sqlalchemy(db)
    templates = role_templates_for_industry(industry)
    created = 0

    for template in templates:
        row = db.execute(
            text("SELECT id, role_key FROM roles WHERE role_key=:key OR lower(name)=lower(:name) ORDER BY (role_key=:key) DESC LIMIT 1"),
            {"key": template.key, "name": template.name},
        ).mappings().first()
        if row:
            role_id = str(row["id"])
            if not row["role_key"]:
                db.execute(
                    text("UPDATE roles SET role_key=:key, name=:name, description=:description WHERE id=:id"),
                    {"key": template.key, "name": template.name, "description": template.description, "id": role_id},
                )
            else:
                db.execute(
                    text("UPDATE roles SET name=:name, description=:description WHERE id=:id"),
                    {"name": template.name, "description": template.description, "id": role_id},
                )
        else:
            role_id = str(db.execute(
                text("INSERT INTO roles(role_key,name,description) VALUES (:key,:name,:description) RETURNING id"),
                {"key": template.key, "name": template.name, "description": template.description},
            ).scalar_one())
            created += 1

        # System role definitions are authoritative. Admin-only permissions can
        # therefore never drift into a non-admin built-in role.
        db.execute(text("DELETE FROM role_permissions WHERE role_id=:role_id"), {"role_id": role_id})
        if template.permissions:
            db.execute(
                text("""
                    INSERT INTO role_permissions(role_id,permission_id)
                    SELECT :role_id, id FROM permissions WHERE code=ANY(:codes)
                    ON CONFLICT DO NOTHING
                """),
                {"role_id": role_id, "codes": list(template.permissions)},
            )

    migrated_users = 0
    if migrate_legacy_team_member:
        default_name = default_role_name(industry)
        default_id = db.execute(text("SELECT id FROM roles WHERE name=:name"), {"name": default_name}).scalar()
        team_id = db.execute(text("SELECT id FROM roles WHERE name=:name"), {"name": LEGACY_TEAM_MEMBER_ROLE}).scalar()
        if default_id and team_id:
            user_ids = db.execute(
                text("SELECT user_id FROM user_roles WHERE role_id=:role_id"), {"role_id": team_id}
            ).scalars().all()
            for user_id in user_ids:
                db.execute(
                    text("INSERT INTO user_roles(user_id,role_id) VALUES (:user_id,:role_id) ON CONFLICT DO NOTHING"),
                    {"user_id": user_id, "role_id": default_id},
                )
                db.execute(
                    text("DELETE FROM user_roles WHERE user_id=:user_id AND role_id=:role_id"),
                    {"user_id": user_id, "role_id": team_id},
                )
                migrated_users += 1
            # Remove the obsolete role only when no user still references it.
            db.execute(text("DELETE FROM roles WHERE id=:role_id AND NOT EXISTS (SELECT 1 FROM user_roles WHERE role_id=:role_id)"), {"role_id": team_id})

    db.execute(text("""
        INSERT INTO rbac_catalog_state(id,version,updated_at)
        VALUES (1,:version,now())
        ON CONFLICT(id) DO UPDATE SET version=EXCLUDED.version, updated_at=now()
    """), {"version": RBAC_CATALOG_VERSION})
    db.commit()
    return {"created_roles": created, "migrated_team_member_users": migrated_users}


def validate_custom_role_permissions(permission_codes: Iterable[str]) -> None:
    requested = set(permission_codes)
    reserved = sorted(requested & ADMIN_ONLY_PERMISSION_CODES)
    if reserved:
        raise ValueError(
            "Reserved Tenant Admin permissions cannot be assigned to a custom/business role: "
            + ", ".join(reserved)
        )
