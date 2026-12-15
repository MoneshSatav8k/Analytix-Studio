"""Static regression checks that sensitive credentials are not placed in URL parameters."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

def test_rotation_secrets_are_json_body_parameters():
    backend = (ROOT / "backend/app/routers/credentials.py").read_text()
    frontend = (ROOT / "frontend/src/lib/api.ts").read_text()
    assert "body: RotateSecretRequest" in backend
    assert "new_pat: str," not in backend
    assert "new_key: str," not in backend
    assert "rotate-pat?" not in frontend
    assert "rotate-llm-key?" not in frontend
    assert 'body: JSON.stringify({ secret: newPat })' in frontend
    assert 'body: JSON.stringify({ secret: newKey })' in frontend

def test_status_never_returns_stored_identifiers_or_secrets():
    backend = (ROOT / "backend/app/routers/credentials.py").read_text()
    status = backend.split("class CredentialsStatus(BaseModel):",1)[1].split("\n\ndef ",1)[0]
    for field in ("databricks_host:", "databricks_warehouse_id:", "databricks_genie_space_id:", "databricks_pat_masked:"):
        assert field not in status
    assert "Cache-Control" in backend
