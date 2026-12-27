# CLARA — Clinical Layer for Anonymized Research Access

Local, reproducible clinical cohort research for Dumroo Hackathon 2026, Problem 3.

Despite the product name, the current prototype provides **pseudonymization and aggregate disclosure controls**, not a guarantee of full anonymization.

## Run locally

Python 3.11+; tested on Python 3.12 and DuckDB 2.0.1. Download the official four-file synthetic dataset using the link in the problem statement. Extract into a private directory **outside** Git.

```bash
python -m venv .venv
# macOS/Linux: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
python profile_data.py --data-dir /path/to/coherent-clinical-data-csv
python pipeline.py --data-dir /path/to/coherent-clinical-data-csv
python -m pytest -q
python -m uvicorn clara.api:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000. API documentation: http://127.0.0.1:8000/docs.

The one-command pipeline writes a normalized local DuckDB and a persistent private HMAC key under `output/`. For another source folder, pass `--db output/another.duckdb`; pass `--key /private/path/pseudonym.key` to preserve or isolate pseudonym domains intentionally. Never commit the database, source CSVs, key, or private audit rows.

### Endpoints
- `GET /api/quality`: aggregate ETL ledger (row diagnostics, not cohort counts)
- `GET /api/catalog`: supported generic drug ingredients and lab codes/units
- `GET /api/official`: required research question
- `POST /api/cohort`: validated custom aggregate criteria (diagnosis, drug, lab, age and temporal constraints)

Example:

```json
{
  "diagnosis_code": "44054006",
  "drug": "metformin",
  "min_age_at_first_drug": 18,
  "lab_code": "4548-4",
  "lab_comparator": "gt",
  "lab_value": 5.7,
  "lab_after_first_drug": true
}
```

The actual source count is calculated at runtime; no answer or patient identifier is hardcoded. A released answer includes a repeatable receipt hash; small cohorts return no number.

## Design
- CSV streaming with explicit source schema, typed date parsing and deterministic code mappings.
- Exact row duplicates removed before calendar-day normalization; legitimate repeat measurements still exist. All row-count outcomes reconcile.
- Blank optional dates and encounter IDs are preserved as missing; malformed/reversed optional dates cleared and audited. Invalid required dates, unknown patients, unsupported codes/units and invalid numbers rejected and audited.
- Clinical drug catalog derived from the source descriptions and manually normalized to generics, including brand-to-ingredient mappings. Numeric-unit catalog derived from observed code/unit pairs; unseen codes/units require explicit review in `clara/catalog.json` rather than uncontrolled inference.
- All identifier fields needed for joins are keyed pseudonyms. Names, addresses and government IDs are replaced with tokens in the operator-only database. Geography, direct names, free-form descriptions, expenses and other unused fields are not retained. Text observation values become opaque categorical tokens; numeric observation values remain numeric.
- Audit entries use source file + record ordinal + fixed reason, never original values. The audit ledger is operator-only, not returned by the API.
- Source dates remain as written calendar days. Feb 29 anniversaries use Feb 28 in non-leap years. Optional date shifting is not implemented.
- Minimum count 10 is enforced for every research query, including zero. Pydantic forbids extra fields and rejects unsupported selectors; SQL is parameterized and all predicates are fixed. Suppressed responses include no count or receipt.
- Local-only research prototype. Not production-grade anonymization, authorization, medical advice or compliance. The clean DB and secret remain private.

## Limitations and privacy
A threshold alone cannot stop differencing attacks: two overlapping released counts may isolate a person. Production deployment should enforce authenticated researcher access, query-history review/canonicalization, complementary suppression and a formal privacy budget or differential privacy. It should also restrict operator access, protect the key and database with appropriate encryption and retention rules, and assess reidentification risk. The prototype does not implement these controls or expose arbitrary SQL.

Unit caveat: source LOINC 33914-3 contains both indexed and unindexed eGFR units. Lacking body-surface-area conversion evidence, unindexed mL/min is quarantined rather than relabeled. LOINC 10834-0 converts g/L to g/dL; the three enzyme tests normalize [iU]/L to U/L. The source's intended clinical meanings are not independently certified; the mappings are explicit and reviewable.

## Test and demo
Run `python -m pytest -q`. Tests generate small synthetic fixtures from the source schema; no real or official patient rows are committed. Tests include incompatible unit, impossible date, unknown patient, duplicates, same-day exclusion, threshold equality, underage first treatment, suppression, and rejected individual filtering.

See [dataset profile](docs/DATA_PROFILE.md) and [design notes / AI log](docs/DESIGN_AND_AI_LOG.md).

## Reading the dashboard

**Overview** shows row counts for the current import. The annual chart counts accepted clinical events. Switch between observations, medications and conditions, change the displayed time span or select a year for its exact event count. Years follow source calendar dates. A gap means no releasable total. The latest year may cover only part of a calendar year.

**Data quality** reconciles each file and lists the rules that fired. A missing encounter can coexist with a rejected measurement. Use the mutually exclusive row outcomes to compute totals.

**Cohort builder** counts distinct people. The featured study checks age at first prescription and excludes same-day tests. Change the criteria and run again to test another question. **Research receipt** saves the latest released result locally. A suppressed query never creates a receipt.

**Privacy tests** sends two controlled requests to the local API. The automated tests also inject bad clinical inputs and check that failed rebuilds preserve the previous database.

The activity endpoint uses a fixed set of domains and returns up to 40 annual totals per domain. Every year shown must include at least ten distinct people. This release rule does not prevent inference from repeated related queries.

## Data attribution

The hackathon extract comes from the [Coherent Data Set](https://registry.opendata.aws/synthea-coherent-data/) by MITRE, licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). This repository includes derived normalization rules and aggregate analysis. Use the four-file extract linked in the official brief to reproduce the figures.

## Vercel demo

Vercel uses the root FastAPI entry point in app.py. It serves a read-only snapshot of the official synthetic build, with five released examples and one suppression case. The sample picker replaces free-form queries. Privacy tests here check the allowlist and the saved response. Use the local app for live calculations and pipeline tests.

Regenerate the snapshot with `python export_demo.py` after building the official synthetic dataset. Review clara/demo.json before publication. Never run this export on private data. For a minimal deployment, include app.py, clara/web/, clara/demo.json and a requirements.txt with FastAPI. Use the FastAPI framework preset and default build settings.
