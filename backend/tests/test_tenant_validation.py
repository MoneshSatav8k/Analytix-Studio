import pytest

from app.services.tenant_validation import canonical_tenant_name, canonical_industry


def test_tenant_name_collapses_whitespace():
    assert canonical_tenant_name("  Vantage   Insurance  ") == "Vantage Insurance"


@pytest.mark.parametrize(
    "value",
    ["", "   ", "1234567890", "Bad%%Name", "Name=Test", "<script>", "A/B", "A_B"],
)
def test_tenant_name_rejects_invalid_values(value):
    with pytest.raises(ValueError):
        canonical_tenant_name(value)


def test_tenant_name_accepts_letters_numbers_and_spaces():
    assert canonical_tenant_name("3M India 2026") == "3M India 2026"


def test_company_rejects_unknown_industry():
    with pytest.raises(ValueError):
        canonical_industry("crypto_exchange")


def test_company_normalizes_industry_case_and_spaces():
    assert canonical_industry("  BANKING  ") == "banking"
