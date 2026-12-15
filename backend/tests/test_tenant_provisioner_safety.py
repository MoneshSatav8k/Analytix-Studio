import pytest

psycopg2 = pytest.importorskip("psycopg2")
from app.services.tenant_provisioner import _safe_db_name, _validate_managed_db_name


def test_database_name_is_safe_and_tenant_scoped():
    db_name = _safe_db_name("Vantage Insurance", "12345678-abcd-1234-abcd-123456789012")
    assert db_name == "tenant_vantage_insurance_12345678"


@pytest.mark.parametrize("unsafe", ["postgres", "ryze_infinity", "tenant-foo", 'tenant_foo";drop database postgres;--'])
def test_drop_guard_rejects_unsafe_database_names(unsafe):
    with pytest.raises(ValueError):
        _validate_managed_db_name(unsafe)
