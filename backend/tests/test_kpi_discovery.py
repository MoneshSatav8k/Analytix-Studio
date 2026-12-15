from app.services.kpi_discovery import propose_insurance_kpis

class Result:
    def __init__(self, rows): self.rows=rows
    def mappings(self): return self
    def all(self): return self.rows
class FakeDB:
    def __init__(self, rows): self.rows=rows
    def execute(self, _): return Result(self.rows)

def make(field):
    return dict(source_id='source1',catalog_name='insurance',schema_name='gold',table_name='fact',column_name=field)

def test_proposals_only_when_all_required_fields_exist():
    assert propose_insurance_kpis(FakeDB([make('claim_count')])) == []
    rows=propose_insurance_kpis(FakeDB([make('claim_count'),make('earned_exposure')]))
    assert [x['key'] for x in rows] == ['claim_frequency']
    assert rows[0]['publishable'] is False
    assert rows[0]['status']=='suggested'

def test_does_not_guess_from_unrelated_fields():
    assert propose_insurance_kpis(FakeDB([make('customer_age'),make('mobile_number')])) == []
