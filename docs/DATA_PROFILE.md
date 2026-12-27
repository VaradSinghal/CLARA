# Official data exploration (aggregate results only)

Source: the exact download link embedded in the Dumroo Problem 3 PDF. ZIP download was 44,870,871 bytes; extracted CSVs total 340,933,852 bytes. All source data is synthetic; the original files and derived patient-level database stay local.

## Verified source inventory

| File | Input rows | Exact duplicate rows | Unknown patients |
|---|---:|---:|---:|
| patients | 3,539 | 0 | n/a |
| conditions | 35,874 | 0 | 0 |
| medications | 371,210 | 0 | 0 |
| observations | 1,480,409 | 1,249 | 0 |
| Total | 1,891,032 | 1,249 | 0 |

Patients: no missing IDs/birthdates and no conflicting IDs. Deathdate blanks: 2,000. SSN/driver/passport fields and names/addresses are identifying, including in synthetic data; they must not leave the operator store.

Conditions: date-only START, 22,007 blank STOP values. Medications: timestamp START, 11,819 blank STOP values, 70 reversed stop dates. Medications have 161 RxNorm codes with 164 code/description pairs (capitalization variants). Observations: timestamp DATE, 69,531 missing encounter IDs; 1,372,101 numeric and 108,308 text observations.

Numeric unit conflicts:
- 10834-0: g/L vs g/dL, safely convert by 0.1.
- 1742-6, 1920-8, 6768-6: U/L vs [iU]/L; normalize notation.
- 33914-3: 17,164 indexed and 14,640 unindexed eGFR measurements; do not guess a conversion. Reject unindexed records and record reason.

Mandatory question: SNOMED 44054006 = Diabetes; RxNorm 860975 = Metformin hydrochloride extended release; 28,065 metformin records; LOINC 4548-4 = HbA1c, 31,234 rows, all numeric in %. Independent raw query and normalized query each produce **66 distinct qualifying patients**.

## First clean run
| Table | Accepted | Rejected | Removed duplicates |
|---|---:|---:|---:|
| Patients | 3,539 | 0 | 0 |
| Conditions | 35,874 | 0 | 0 |
| Medications | 371,210 | 0 | 0 |
| Observations | 1,464,520 | 14,640 | 1,249 |
| Total | 1,875,143 | 14,640 | 1,249 |

70 reversed medication optional STOP dates cleared (valid START retained). 12,803 observation units normalized. 69,531 missing encounters logged and retained because patient references are present. All tables reconcile exactly; all clinical event patient references resolve to clean patients. The first build completed in 51.61 seconds in the development environment (not a guaranteed benchmark).

`python profile_data.py --data-dir ...` regenerates the source aggregate profile and independent reference calculation; `python pipeline.py --data-dir ...` regenerates the clean store. The source data itself is intentionally excluded from this project.
