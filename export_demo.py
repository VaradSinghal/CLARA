"""Regenerate only the public aggregate examples from a local synthetic build."""
import json
from pathlib import Path
from fastapi.testclient import TestClient
from clara.api import create_app
from clara.research import OFFICIAL_QUERY

def export():
    client = TestClient(create_app())
    def get(path):
        response = client.get('/api/' + path)
        response.raise_for_status()
        return response.json()
    data = {k: get(k) for k in ('activity','quality','catalog','official')}
    data['examples'] = []
    official = OFFICIAL_QUERY.model_dump(exclude_none=True)
    for label, filters in [
        ('Official study', official),
        ('Type 2 diabetes at any date', {'diagnosis_code':'44054006'}),
        ('Any metformin prescription', {'drug':'metformin'}),
        ('HbA1c above 5.7% at any date', {'lab_code':'4548-4','lab_comparator':'gt','lab_value':5.7}),
        ('Official study with HbA1c above 6.0%', dict(official,lab_value=6)),
        ('Suppression test', {'diagnosis_code':'999999999999999999'}),
    ]:
        query = dict({'lab_after_first_drug':False}, **filters)
        response = client.post('/api/cohort',json=query)
        response.raise_for_status()
        result = response.json()
        if result['status']=='released':
            assert result['count']>=10
        else:
            assert 'count' not in result and 'receipt' not in result
        data['examples'].append(dict(label=label,query=query,result=result))
    Path('clara/demo.json').write_text(json.dumps(data,indent=2)+'\n')

if __name__=='__main__':
    export()
