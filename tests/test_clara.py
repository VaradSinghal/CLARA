import csv
import json
from pathlib import Path
import duckdb
import pytest
from fastapi.testclient import TestClient
from clara.pipeline import build, REQUIRED, calendar_day
from clara.research import cohort_count, CohortQuery, OFFICIAL_QUERY, release
from clara.api import create_app

def write_fixture(folder: Path):
    folder.mkdir()
    rows = {t: [] for t in REQUIRED}
    def add(table, **kw):
        rows[table].append({**{c:"" for c in REQUIRED[table]}, **kw})
    for i in range(15):
        pid=f"TEST-{i}"
        birth="1980-01-01" if i!=11 else "2010-01-01"
        add("patients",Id=pid,BIRTHDATE=birth,FIRST="Fixture",LAST="Person",
            ADDRESS="SYNTHETIC ADDRESS",SSN=f"FIXTURE-{i}",DRIVERS=f"DL-{i}")
        add("conditions",PATIENT=pid,ENCOUNTER="enc"+pid,CODE="44054006",
            START="2020-06-01",DESCRIPTION="Diabetes")
        add("medications",PATIENT=pid,ENCOUNTER="enc"+pid,PAYER="testpayer",CODE="860975",
            DESCRIPTION="Metformin",START="2020-01-01T23:59:00Z")
        # 0–9 qualify; 10 is same calendar day; 11 is a child; 12 exactly 5.7;
        # 13 prior day; 14 wrong lab code. Diagnosis after drug is valid.
        day={10:"2020-01-01T23:59:59Z",13:"2019-12-31T23:59:00Z"}.get(i,"2020-01-02T00:00:00Z")
        add("observations",PATIENT=pid,ENCOUNTER="",CODE="4548-4" if i!=14 else "4544-3",
            DATE=day,VALUE="5.7" if i==12 else "6.2",UNITS="%",TYPE="numeric",DESCRIPTION="Test")
    # Later adult prescription cannot override underage first dose.
    add("medications",PATIENT="TEST-11",ENCOUNTER="enc2",PAYER="testpayer",CODE="860975",
        DESCRIPTION="Metformin",START="2029-01-01",STOP="2028-12-31")
    # Duplicate row plus an extra qualifying lab for patient 0.
    rows["observations"].append(rows["observations"][0].copy())
    add("observations",PATIENT="TEST-0",ENCOUNTER="enc3",CODE="4548-4",
        DATE="2020-02-01",VALUE="8",UNITS="%",TYPE="numeric",DESCRIPTION="Test")
    add("observations",PATIENT="TEST-10",CODE="4548-4",DATE="2020-02-01",
        VALUE="8",UNITS="mg/dL",TYPE="numeric",DESCRIPTION="Wrong unit")
    add("observations",PATIENT="TEST-10",CODE="4548-4",DATE="2020-02-30",
        VALUE="8",UNITS="%",TYPE="numeric",DESCRIPTION="Impossible date")
    add("observations",PATIENT="GHOST",CODE="4548-4",DATE="2020-02-01",
        VALUE="8",UNITS="%",TYPE="numeric",DESCRIPTION="Unknown person")
    add("observations",PATIENT="TEST-0",CODE="10834-0",DATE="2020-01-02",
        VALUE="25",UNITS="g/L",TYPE="numeric",DESCRIPTION="Globulin")
    add("observations",PATIENT="TEST-0",CODE="33914-3",DATE="2020-01-02",
        VALUE="90",UNITS="mL/min",TYPE="numeric",DESCRIPTION="Unindexed rate")
    for table, records in rows.items():
        with (folder/(table+".csv")).open("w",newline="") as f:
            writer=csv.DictWriter(f,fieldnames=REQUIRED[table]);writer.writeheader();writer.writerows(records)

@pytest.fixture(scope="module")
def built(tmp_path_factory):
    base=tmp_path_factory.mktemp("local-fixture")
    data=base/"data";write_fixture(data)
    db=base/"output"/"clara.duckdb"
    report=build(data,db)
    return db,report,data

def test_official_cohort_counts_distinct_and_temporal_rules(built):
    db,_,_=built
    with duckdb.connect(str(db),read_only=True) as con:
        assert cohort_count(con,OFFICIAL_QUERY)==10

def test_rejected_and_removed_rows_are_accounted_for(built):
    db,report,_=built
    assert report["tables"]["observations"]["rejected"]==4
    assert report["tables"]["observations"]["duplicate"]==1
    assert report["tables"]["medications"]["reasons"]["repair:reversed_optional_date_cleared"]==1
    with duckdb.connect(str(db),read_only=True) as con:
        for reason in ("incompatible_lab_unit","invalid_required_date","unknown_patient","exact_duplicate"):
            assert con.execute("select count(*) from audit where reason=?",[reason]).fetchone()[0]>=1
        assert con.execute("select value_num,unit from observations where code='10834-0'").fetchone()==(2.5,"g/dL")
        for table in report["tables"].values():
            assert table["input"]==table["accepted"]+table["rejected"]+table["duplicate"]

def test_tokenization_stable_no_identifiers(built):
    db,_,data=built
    key=db.parent/"pseudonym.key"
    copy=db.parent/"copy.duckdb"
    build(data,copy,key)
    with duckdb.connect(str(db),read_only=True) as c1, duckdb.connect(str(copy),read_only=True) as c2:
        p1=c1.execute("select patient_id,name_token,address_token,ssn_token,driver_token from patients order by 1").fetchall()
        assert p1==c2.execute("select patient_id,name_token,address_token,ssn_token,driver_token from patients order by 1").fetchall()
        assert all("TEST-" not in str(x) and "FIXTURE-" not in str(x) and "SYNTHETIC ADDRESS" not in str(x) for x in p1)

def test_api_suppresses_small_cohorts_and_rejects_patient_selector(built):
    db,_,_=built
    client=TestClient(create_app(db))
    outcome=client.get("/api/official")
    assert outcome.status_code==200 and outcome.json()["count"]==10
    q=OFFICIAL_QUERY.model_dump(exclude_none=True)
    q["lab_value"]=7.9
    response=client.post("/api/cohort",json=q)
    assert response.status_code==200 and response.json()["status"]=="suppressed"
    assert "count" not in response.json() and "receipt" not in response.json()
    q["patient_id"]="TEST-0"
    attacked=client.post("/api/cohort",json=q)
    assert attacked.status_code==422 and "TEST-0" not in attacked.text
    assert client.get("/api/patients").status_code==404

def test_calendar_dates_not_utc_normalized():
    assert calendar_day("2020-01-01T23:50:00-08:00").isoformat()=="2020-01-01"
    with pytest.raises(ValueError):
        calendar_day("2020-02-30")

def test_receipt_reproducible(built):
    db,_,_=built
    a=release(db,OFFICIAL_QUERY);b=release(db,OFFICIAL_QUERY)
    assert a["receipt"]["receipt_sha256"]==b["receipt"]["receipt_sha256"]

def test_cohort_under_ten_including_zero(built):
    db,_,_=built
    for criteria in [CohortQuery(diagnosis_code="999999"), CohortQuery(lab_code="10834-0",lab_comparator="gt",lab_value=0)]:
        response=release(db,criteria)
        assert response["status"]=="suppressed" and "count" not in response

def test_failed_rebuild_preserves_previous_store(built, tmp_path):
    db, _, _ = built
    data = tmp_path / "source"
    write_fixture(data)
    (data/"observations.csv").write_text("bad_header\n")
    before = db.read_bytes()
    with pytest.raises(ValueError):
        build(data, db)
    assert db.read_bytes() == before


def test_audit_corruption_prevents_publication(built):
    from clara.pipeline import verify_store
    db, report, _ = built
    with duckdb.connect(str(db)) as con:
        con.execute("BEGIN")
        try:
            con.execute("DELETE FROM audit WHERE action='reject'")
            with pytest.raises(RuntimeError, match="Audit"):
                verify_store(con, report["tables"])
        finally:
            con.execute("ROLLBACK")

def test_annual_activity_requires_ten_distinct_people(built):
    db, _, _ = built
    series = TestClient(create_app(db)).get("/api/activity").json()
    assert series["medications"] == {"2020": 15}
    assert "2019" not in series["observations"]
