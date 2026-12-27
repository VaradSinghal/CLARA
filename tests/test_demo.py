from fastapi.testclient import TestClient
from app import app

def test_public_examples():
    client = TestClient(app)
    examples = client.get("/api/catalog").json()["examples"]
    for example in examples:
        result = client.post("/api/cohort", json=example["query"]).json()
        if result["status"] == "released":
            assert result["count"] >= 10
        else:
            assert "count" not in result and "receipt" not in result
    assert client.post("/api/cohort", json={"patient_id": "fixture"}).status_code == 422
    assert client.get("/output/clara.duckdb").status_code == 404
    assert client.get("/static/../demo.json").status_code == 404
