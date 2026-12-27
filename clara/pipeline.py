"""Deterministic, local-only ETL. No raw clinical data is written to the clean DB."""
from __future__ import annotations
import argparse
import csv
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import tempfile
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Iterable
import duckdb

ROOT = Path(__file__).parent
CATALOG_PATH = ROOT / "catalog.json"
CATALOG = json.loads(CATALOG_PATH.read_text())
FILES = ("patients", "conditions", "medications", "observations")
REQUIRED = {
    "patients": ("Id", "BIRTHDATE", "DEATHDATE", "FIRST", "LAST", "ADDRESS", "SSN", "DRIVERS", "PASSPORT"),
    "conditions": ("START", "STOP", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION"),
    "medications": ("START", "STOP", "PATIENT", "PAYER", "ENCOUNTER", "CODE", "DESCRIPTION"),
    "observations": ("DATE", "PATIENT", "ENCOUNTER", "CODE", "DESCRIPTION", "VALUE", "UNITS", "TYPE"),
}
SCHEMA = {
    "patients": {"patient_id":"VARCHAR PRIMARY KEY", "birth_date":"DATE NOT NULL", "death_date":"DATE", "name_token":"VARCHAR", "address_token":"VARCHAR", "ssn_token":"VARCHAR", "driver_token":"VARCHAR", "passport_token":"VARCHAR"},
    "conditions": {"patient_id":"VARCHAR NOT NULL", "encounter_id":"VARCHAR", "start_date":"DATE NOT NULL", "stop_date":"DATE", "code":"VARCHAR NOT NULL"},
    "medications": {"patient_id":"VARCHAR NOT NULL", "encounter_id":"VARCHAR", "payer_id":"VARCHAR", "start_date":"DATE NOT NULL", "stop_date":"DATE", "code":"VARCHAR NOT NULL", "generic_name":"VARCHAR NOT NULL"},
    "observations": {"patient_id":"VARCHAR NOT NULL", "encounter_id":"VARCHAR", "event_date":"DATE NOT NULL", "code":"VARCHAR NOT NULL", "value_num":"DOUBLE", "value_token":"VARCHAR", "unit":"VARCHAR", "value_type":"VARCHAR NOT NULL"},
    "audit": {"source":"VARCHAR NOT NULL", "record_number":"BIGINT NOT NULL", "action":"VARCHAR NOT NULL", "reason":"VARCHAR NOT NULL"},
}
DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?)?$")
CODE_PATTERN = re.compile(r"^[0-9]+(?:-[0-9]+)?$")

class Reject(Exception):
    """Fixed reason code, never a source value."""

def calendar_day(value: str) -> date:
    """Validate an ISO date/timestamp; preserve its written calendar day."""
    if not DATE_PATTERN.fullmatch(value):
        raise ValueError("invalid date")
    if len(value) > 10:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
    return date.fromisoformat(value[:10])

def load_key(path: Path) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "wb") as f:
            f.write(secrets.token_bytes(32))
    key = path.read_bytes()
    if len(key) != 32:
        raise ValueError("Pseudonym key is not 32 bytes; do not replace an existing key automatically")
    return key

def file_digest(path: Path) -> str:
    out = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            out.update(block)
    return out.hexdigest()

def read_records(path: Path, table: str) -> Iterable[tuple[int, dict | None, tuple]]:
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, strict=True)
        header = next(reader, [])
        if len(set(header)) != len(header) or not set(REQUIRED[table]).issubset(header):
            raise ValueError(f"{table}.csv: missing or duplicate required columns")
        for number, values in enumerate(reader, start=2):
            if len(values) != len(header):
                yield number, None, tuple(values)
            else:
                yield number, dict(zip(header, (v.strip() for v in values))), tuple(values)

def fingerprint(values: tuple) -> bytes:
    # Length-prefixed JSON is unambiguous, including commas and empty fields.
    return hashlib.sha256(json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()).digest()

class Builder:
    def __init__(self, secret: bytes, writers: dict):
        self.writers = writers
        self.key = secret
        self.stats = {t: Counter() for t in FILES}
        self.reasons = {t: Counter() for t in FILES}
        self.patients: dict[str, str] = {}

    @lru_cache(maxsize=250_000)
    def token(self, namespace: str, raw: str) -> str:
        if not raw:
            return ""
        message = json.dumps([namespace, raw], ensure_ascii=False, separators=(",", ":")).encode()
        return namespace + "_" + hmac.new(self.key, message, hashlib.sha256).hexdigest()

    def audit(self, t, number, action, reason):
        self.reasons[t][f"{action}:{reason}"] += 1
        self.writers["audit"].writerow([t+".csv", number, action, reason])

    def repair(self, t, number, reason):
        self.audit(t, number, "repair", reason)

    def required_date(self, row, field):
        try:
            return calendar_day(row[field])
        except (ValueError, KeyError):
            raise Reject("invalid_required_date") from None

    def optional_date(self, row, field, lower, t, number):
        if not row[field]:
            return None
        try:
            value = calendar_day(row[field])
        except ValueError:
            self.repair(t, number, "invalid_optional_date_cleared")
            return None
        if value < lower:
            self.repair(t, number, "reversed_optional_date_cleared")
            return None
        return value

    def patient_ref(self, row):
        if not row["PATIENT"] or row["PATIENT"] not in self.patients:
            raise Reject("unknown_patient")
        return self.patients[row["PATIENT"]]

    def patient(self, row, number):
        if not row["Id"]:
            raise Reject("missing_patient_id")
        born = self.required_date(row, "BIRTHDATE")
        died = self.optional_date(row, "DEATHDATE", born, "patients", number)
        raw = row["Id"]
        pid = self.token("patient", raw)
        name = json.dumps([row.get(k,"") for k in ("PREFIX","FIRST","LAST","SUFFIX","MAIDEN")])
        address = json.dumps([row.get(k,"") for k in ("ADDRESS","CITY","STATE","COUNTY","ZIP","BIRTHPLACE")])
        # Per-patient names/addresses avoid revealing shared households.
        self.patients[raw] = pid
        return [pid, born, died, self.token("name", raw + ":" + name),
                self.token("address", raw + ":" + address),
                self.token("ssn", row["SSN"]), self.token("driver", row["DRIVERS"]),
                self.token("passport", row["PASSPORT"])]

    def event(self, t, row, number):
        pid = self.patient_ref(row)
        encounter = self.token("encounter", row["ENCOUNTER"])
        if not encounter:
            self.repair(t, number, "missing_encounter_retained")
        code = row["CODE"]
        if not code or (t in ("conditions", "medications") and not code.isascii()):
            raise Reject("invalid_clinical_code")
        if t in ("conditions", "medications") and not CODE_PATTERN.fullmatch(code):
            raise Reject("invalid_clinical_code")
        if t in ("conditions", "medications"):
            start = self.required_date(row, "START")
            stop = self.optional_date(row, "STOP", start, t, number)
            if t == "conditions":
                return [pid, encounter, start, stop, code]
            drug = CATALOG["medications"].get(code)
            if drug is None:
                # Explicitly review unseen RxNorm codes; never infer a drug from arbitrary free-text.
                raise Reject("unmapped_medication_code")
            return [pid, encounter, self.token("payer", row["PAYER"]), start, stop, code, drug]
        day = self.required_date(row, "DATE")
        kind, unit = row["TYPE"].lower(), row["UNITS"]
        if not row["VALUE"]:
            raise Reject("missing_observation_value")
        if kind == "numeric":
            rule = CATALOG["numeric_units"].get(code)
            if rule is None:
                raise Reject("unmapped_numeric_code")
            if unit not in rule["factors"]:
                raise Reject("incompatible_lab_unit")
            try:
                value = float(row["VALUE"])
                value *= rule["factors"][unit]
            except (ValueError, OverflowError):
                raise Reject("invalid_numeric_value") from None
            if not math.isfinite(value):
                raise Reject("invalid_numeric_value")
            if unit != rule["unit"]:
                self.repair(t, number, "canonical_unit_conversion")
            return [pid, encounter, day, code, value, "", rule["unit"], kind]
        if kind == "text":
            allowed = CATALOG["categorical_units"].get(code)
            if allowed is None:
                raise Reject("unmapped_categorical_code")
            if unit not in allowed:
                raise Reject("incompatible_categorical_unit")
            # Free-text may contain identifying details, even in synthetic data.
            # Keep an equality token; no research endpoint can retrieve this token.
            return [pid, encounter, day, code, None,
                    self.token("category", code + ":" + row["VALUE"]), "category", kind]
        raise Reject("unsupported_observation_type")

    def process(self, t, path):
        seen = set()
        records = read_records(path, t)
        conflicts = set()
        if t == "patients":
            records = list(records)
            identities = defaultdict(set)
            for _, row, raw in records:
                if row is not None and row["Id"]:
                    identities[row["Id"]].add(fingerprint(raw))
            conflicts = {uid for uid, variants in identities.items() if len(variants)>1}
        for number, row, raw in records:
            self.stats[t]["input"] += 1
            if row is None:
                self.stats[t]["rejected"] += 1
                self.audit(t, number, "reject", "wrong_column_count")
                continue
            sig = fingerprint(raw)
            if sig in seen:
                self.stats[t]["duplicate"] += 1
                self.audit(t, number, "remove", "exact_duplicate")
                continue
            seen.add(sig)
            try:
                if t == "patients" and row["Id"] in conflicts:
                    raise Reject("conflicting_patient_identity")
                clean = self.patient(row, number) if t == "patients" else self.event(t, row, number)
            except Reject as exc:
                self.stats[t]["rejected"] += 1
                self.audit(t, number, "reject", str(exc))
                continue
            self.writers[t].writerow(clean)
            self.stats[t]["accepted"] += 1

def verify_store(con, summary):
    """Fail before atomic publication if the stored data violates an invariant."""
    for table, stats in summary.items():
        for action, field in (("reject", "rejected"), ("remove", "duplicate")):
            n, unique_rows = con.execute(
                "SELECT count(*), count(distinct record_number) FROM audit WHERE source=? AND action=?",
                [table + ".csv", action]
            ).fetchone()
            if n != unique_rows or n != stats[field]:
                raise RuntimeError("Audit reconciliation failed")
    if con.execute("SELECT count(*) FROM patients WHERE NOT regexp_full_match(patient_id, 'patient_[0-9a-f]{64}')").fetchone()[0]:
        raise RuntimeError("Unexpected patient key format")
    units = con.execute("SELECT DISTINCT code, unit FROM observations WHERE value_type='numeric'").fetchall()
    if any(CATALOG["numeric_units"][code]["unit"] != unit for code, unit in units):
        raise RuntimeError("Noncanonical lab unit")


def build(data_dir: Path, db_path: Path, key_path: Path | None = None) -> dict:
    started = time.monotonic()
    data_dir, db_path = Path(data_dir), Path(db_path)
    for t in FILES:
        if not (data_dir / (t+".csv")).is_file():
            raise FileNotFoundError(f"Missing expected file: {t}.csv")
    db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = load_key(key_path or db_path.parent / "pseudonym.key")
    checksums = {t+".csv":file_digest(data_dir/(t+".csv")) for t in FILES}
    with tempfile.TemporaryDirectory(prefix="clara-build-", dir=db_path.parent) as temp:
        staging = Path(temp)
        files = {t:(staging/(t+".csv")).open("w", newline="", encoding="utf-8") for t in SCHEMA}
        try:
            writers = {t:csv.writer(f) for t,f in files.items()}
            for t,writer in writers.items():
                writer.writerow(SCHEMA[t])
            builder = Builder(key, writers)
            for table in FILES:
                builder.process(table, data_dir/(table+".csv"))
        finally:
            for f in files.values():
                f.close()
        # Do not publish a database if a source changed mid-run.
        if checksums != {t+".csv":file_digest(data_dir/(t+".csv")) for t in FILES}:
            raise RuntimeError("Input files changed during ingestion")
        target = staging/"verified.duckdb"
        con = duckdb.connect(str(target))
        try:
            for table,cols in SCHEMA.items():
                con.execute(f"CREATE TABLE {table} ("+", ".join(f"{c} {typ}" for c,typ in cols.items())+")")
                con.execute(f"COPY {table} FROM ? (HEADER, FORMAT CSV, NULL '')",[str(staging/(table+".csv"))])
            summary = {}
            for table in FILES:
                s = {k:builder.stats[table][k] for k in ("input","accepted","rejected","duplicate")}
                if s["input"] != s["accepted"] + s["rejected"] + s["duplicate"]:
                    raise RuntimeError("Row reconciliation failed")
                if con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] != s["accepted"]:
                    raise RuntimeError("Database count disagrees with ETL ledger")
                s["reasons"] = dict(sorted(builder.reasons[table].items()))
                summary[table] = s
            for table in FILES[1:]:
                if con.execute(f"SELECT COUNT(*) FROM {table} t ANTI JOIN patients p USING(patient_id)").fetchone()[0]:
                    raise RuntimeError("Referential integrity failed")
            verify_store(con, summary)
            report = {
                "product":"CLARA", "pipeline_version":"0.2.0", "catalog_version":CATALOG["version"],
                "catalog_sha256":file_digest(CATALOG_PATH),
                "dataset_sha256":hashlib.sha256(json.dumps(checksums,sort_keys=True).encode()).hexdigest(),
                "source_sha256":checksums,"generated_at":datetime.now(timezone.utc).isoformat(),
                "elapsed_seconds":round(time.monotonic()-started,2),"tables":summary,
                "checks":{"row_reconciliation":True,"referential_integrity":True,"pseudonym_format":True,"canonical_units":True,"audit_reconciliation":True},
            }
            con.execute("CREATE TABLE metadata (report JSON NOT NULL)")
            con.execute("INSERT INTO metadata VALUES (?)",[json.dumps(report)])
            con.execute("CHECKPOINT")
        finally:
            con.close()
        os.chmod(target,0o600)
        os.replace(target,db_path)
    Builder.token.cache_clear()
    return report

def main():
    parser=argparse.ArgumentParser(description="Build a private, normalized CLARA database from four CSV files")
    parser.add_argument("--data-dir",required=True,type=Path)
    parser.add_argument("--db",type=Path,default=Path("output/clara.duckdb"))
    parser.add_argument("--key",type=Path,default=None,help="Private stable pseudonym key file (never share)")
    a=parser.parse_args()
    try:
        report=build(a.data_dir,a.db,a.key)
    except (ValueError, FileNotFoundError, csv.Error, duckdb.Error, RuntimeError, OSError) as exc:
        # CSV/DB exceptions can embed raw field values; avoid printing them.
        parser.exit(1,f"Build failed ({type(exc).__name__}). Review file schemas and local configuration.\n")
    print(json.dumps(report,indent=2))

if __name__=="__main__":
    main()
