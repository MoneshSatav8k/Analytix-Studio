"""Pure tenant identity validation shared by API code and unit tests."""
import re

ALLOWED_INDUSTRIES = {"insurance", "banking", "healthcare", "financial_services", "retail", "manufacturing", "logistics", "fmcg", "education", "real_estate", "other"}
TENANT_NAME_RE = re.compile(r"^[A-Za-z0-9]+(?: [A-Za-z0-9]+)*$")


def canonical_tenant_name(value: str) -> str:
    """Normalize whitespace and enforce a conservative business-name policy."""
    value = " ".join((value or "").strip().split())
    if len(value) < 2:
        raise ValueError("Company name must be at least 2 characters")
    if len(value) > 120:
        raise ValueError("Company name must be 120 characters or fewer")
    if not re.search(r"[A-Za-z]", value):
        raise ValueError("Company name must contain at least one letter")
    if not TENANT_NAME_RE.fullmatch(value):
        raise ValueError("Company name may contain only letters, numbers and spaces")
    return value


def canonical_industry(value: str) -> str:
    value = (value or "").strip().lower()
    if value not in ALLOWED_INDUSTRIES:
        raise ValueError("Select a valid industry")
    return value
