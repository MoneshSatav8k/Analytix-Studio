"""Focused regression checks for enterprise managed catalog/scope onboarding."""
import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / 'app'


def test_managed_catalog_endpoints_are_admin_guarded():
    tree = ast.parse((APP/'routers'/'metadata.py').read_text())
    targets = {'managed_catalogs', 'managed_schemas', 'managed_scopes', 'onboard_selected_schemas'}
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    assert targets <= functions.keys()
    for name in targets:
        fn = functions[name]
        # Catch accidental removal of semantic:manage from the signature.
        assert 'semantic:manage' in ast.unparse(fn.args)


def test_schema_assignment_is_not_a_global_grant():
    source = (APP/'routers'/'data_access_admin.py').read_text()
    block = source[source.index('def add_role_grant('):source.index('@router.delete("/role-grants/{grant_id}")')]
    assert "source_key='shared'" in block
    assert "status='ready'" in block
    assert 'resource_type == "source"' in block


def test_no_metadata_is_sent_to_external_llm_during_onboarding():
    source=(APP/'services'/'metadata_onboarding.py').read_text()
    assert 'def _llm_enrich' in source
    assert 'return {}' in source[source.index('def _llm_enrich'):source.index('def _client')]
