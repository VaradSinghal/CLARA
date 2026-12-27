"""Aggregate-only research engine. No query endpoint accepts a patient selector."""
from __future__ import annotations
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
import duckdb
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .pipeline import CATALOG

MIN_COHORT = 10
DRUG_NAMES = sorted({part for name in CATALOG["medications"].values() for part in [name, *name.split(" / ")]})
OPERATORS = {"gt":">", "gte":">=", "lt":"<", "lte":"<=", "eq":"="}

class CohortQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    diagnosis_code: str | None = Field(None, pattern=r"^[0-9]{1,18}$")
    drug: str | None = Field(None, max_length=120)
    min_age_at_first_drug: int | None = Field(None, ge=0, le=120)
    lab_code: str | None = Field(None, pattern=r"^(?:[0-9]{1,18}-[0-9]{1,3}|[A-Z]{1,8})$")
    lab_comparator: Literal["gt","gte","lt","lte","eq"] | None = None
    lab_value: float | None = Field(None, allow_inf_nan=False)
    lab_after_first_drug: bool = False

    @model_validator(mode="after")
    def valid(self):
        if not any([self.diagnosis_code,self.drug,self.lab_code]):
            raise ValueError("At least one clinical criterion is required")
        if self.drug and self.drug not in DRUG_NAMES:
            raise ValueError("Unknown generic drug")
        if self.lab_code not in (None,*CATALOG["numeric_units"]):
            raise ValueError("Unsupported numeric observation code")
        if self.lab_code and (self.lab_comparator is None or self.lab_value is None):
            raise ValueError("Lab code, comparison and value must be provided together")
        if not self.lab_code and (self.lab_comparator is not None or self.lab_value is not None):
            raise ValueError("A lab code is required")
        if self.min_age_at_first_drug is not None and not self.drug:
            raise ValueError("Age criterion requires drug")
        if self.lab_after_first_drug and (not self.drug or not self.lab_code):
            raise ValueError("Temporal criterion requires drug and lab")
        return self

OFFICIAL_QUERY = CohortQuery(diagnosis_code="44054006",drug="metformin",
                             min_age_at_first_drug=18,lab_code="4548-4",
                             lab_comparator="gt",lab_value=5.7,lab_after_first_drug=True)

def cohort_count(con: duckdb.DuckDBPyConnection, q: CohortQuery) -> int:
    cte, join, where, params = "", "", [], []
    if q.drug:
        cte = """WITH first_drug AS (
            SELECT patient_id, MIN(start_date) AS first_date
            FROM medications
            WHERE generic_name = ? OR list_contains(string_split(generic_name, ' / '), ?)
            GROUP BY patient_id
        ) """
        params.extend([q.drug,q.drug])
        join = " JOIN first_drug f ON f.patient_id = p.patient_id"
    if q.diagnosis_code:
        where.append("EXISTS (SELECT 1 FROM conditions c WHERE c.patient_id=p.patient_id AND c.code=?)")
        params.append(q.diagnosis_code)
    if q.min_age_at_first_drug is not None:
        # Anniversary comparison, with Feb 29 -> Feb 28 convention in non-leap years.
        where.append("p.birth_date + (? * INTERVAL 1 YEAR) <= f.first_date")
        params.append(q.min_age_at_first_drug)
    if q.lab_code:
        expression = f"EXISTS (SELECT 1 FROM observations o WHERE o.patient_id=p.patient_id AND o.code=? AND o.value_type='numeric' AND o.value_num {OPERATORS[q.lab_comparator]} ?"
        params.extend([q.lab_code,q.lab_value])
        if q.lab_after_first_drug:
            expression += " AND o.event_date > f.first_date"
        where.append(expression + ")")
    # patients.patient_id is unique and joins are grouped/existence predicates.
    sql=cte+"SELECT COUNT(*) FROM patients p"+join+" WHERE "+(" AND ".join(where) or "TRUE")
    return int(con.execute(sql,params).fetchone()[0])

def report_from(con):
    return json.loads(con.execute("SELECT report FROM metadata").fetchone()[0])

def release(db: Path, query: CohortQuery) -> dict:
    with duckdb.connect(str(db),read_only=True) as con:
        count=cohort_count(con,query)
        report=report_from(con)
    # Do not leak small counts in any response, including receipts and errors.
    if count < MIN_COHORT:
        return {"status":"suppressed","minimum_cohort":MIN_COHORT,
                "message":"Result not released: minimum cohort threshold not met."}
    criteria=query.model_dump(exclude_none=True)
    receipt_material={"dataset_sha256":report["dataset_sha256"],
                      "pipeline_version":report["pipeline_version"],
                      "catalog_sha256":report["catalog_sha256"],
                      "criteria":criteria,"query_engine_version":"1","count":count}
    receipt=hashlib.sha256(json.dumps(receipt_material,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    return {"status":"released","count":count,"minimum_cohort":MIN_COHORT,
            "receipt":{**receipt_material,"receipt_sha256":receipt,
                       "unit":CATALOG["numeric_units"][query.lab_code]["unit"] if query.lab_code else None,
                       "generated_at":datetime.now(timezone.utc).isoformat(),
                       "method":"Distinct patients; earliest drug date; written calendar days; diagnosis at any date."}}
