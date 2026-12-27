"""Read-only aggregate profiling and independent raw-data reference calculation."""
import argparse
import json
from pathlib import Path
import duckdb

def profile(folder):
    with duckdb.connect(":memory:") as c:
        report={}
        for table in ("patients","conditions","medications","observations"):
            c.execute(f"CREATE TABLE {table} AS SELECT * FROM read_csv(?, all_varchar=true,header=true)",[str(folder/(table+".csv"))])
            cols=[r[0] for r in c.execute(f"DESCRIBE {table}").fetchall()]
            escaped=['"'+name.replace('"','""')+'"' for name in cols]
            blanks=[f"count(*) FILTER (WHERE {name} IS NULL OR trim({name})='')" for name in escaped]
            counts=c.execute(f"SELECT count(*), {','.join(blanks)} FROM {table}").fetchone()
            info={"source_rows":counts[0],"blank_fields":dict(zip(cols,counts[1:])),
                  "exact_duplicate_rows":c.execute(f"SELECT count(*)-(SELECT count(*) FROM (SELECT DISTINCT * FROM {table})) FROM {table}").fetchone()[0]}
            if table!="patients":
                info["unknown_patient_rows"]=c.execute(f"SELECT count(*) FROM {table} t WHERE NOT EXISTS (SELECT 1 FROM patients p WHERE p.Id=t.PATIENT)").fetchone()[0]
                info["distinct_codes"]=c.execute(f"SELECT count(DISTINCT CODE) FROM {table}").fetchone()[0]
            if table in ("conditions","medications"):
                info["reversed_stop_date_rows"]=c.execute(f"SELECT count(*) FROM {table} WHERE substr(STOP,1,10)<substr(START,1,10)").fetchone()[0]
            info["date_shapes"]={}
            for col in ("START","STOP","DATE","BIRTHDATE","DEATHDATE"):
                if col in cols:
                    values=c.execute(f'SELECT count(*) FILTER (WHERE length("{col}")=10),count(*) FILTER (WHERE length("{col}")>10),count(*) FILTER (WHERE "{col}" IS NOT NULL AND try_cast(substr("{col}",1,10) as date) IS NULL) FROM {table}').fetchone()
                    info["date_shapes"][col]=dict(zip(("date_only","timestamp","invalid_calendar"),values))
            report[table]=info
        report["clinical_code_checks"]={
            "metformin_codes":[r[0] for r in c.execute("SELECT DISTINCT CODE FROM medications WHERE lower(DESCRIPTION) LIKE '%metformin%' ORDER BY CODE").fetchall()],
            "hba1c_rows":c.execute("SELECT count(*) FROM observations WHERE CODE='4548-4'").fetchone()[0],
            "numeric_unit_conflicts":[{"code":r[0],"source_units":r[1],"rows":r[2]}
                for r in c.execute("SELECT CODE,list(DISTINCT UNITS ORDER BY UNITS),count(*) FROM observations WHERE TYPE='numeric' GROUP BY CODE HAVING count(DISTINCT UNITS)>1 ORDER BY CODE").fetchall()]
        }
        # Independent calculation against raw data, matching the supplied
        # description rather than the normalized drug catalog.
        count=c.execute("""
         WITH first_met AS (
           SELECT PATIENT, MIN(try_cast(substr(START,1,10) AS DATE)) first_date
           FROM medications WHERE lower(DESCRIPTION) LIKE '%metformin%' GROUP BY PATIENT
         )
         SELECT count(DISTINCT m.PATIENT)
         FROM first_met m JOIN patients p ON p.Id=m.PATIENT
         WHERE try_cast(p.BIRTHDATE AS DATE)+INTERVAL 18 YEAR<=m.first_date
           AND EXISTS(SELECT 1 FROM conditions c WHERE c.PATIENT=m.PATIENT AND c.CODE='44054006')
           AND EXISTS(SELECT 1 FROM observations o WHERE o.PATIENT=m.PATIENT AND o.CODE='4548-4'
             AND o.UNITS='%' AND try_cast(o.VALUE AS DOUBLE)>5.7
             AND try_cast(substr(o.DATE,1,10) AS DATE)>m.first_date)
        """).fetchone()[0]
        report["official_reference"]={"status":"released","count":count} if count>=10 else {"status":"suppressed"}
        return report

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--data-dir",required=True,type=Path);args=p.parse_args()
    try:
        print(json.dumps(profile(args.data_dir), indent=2))
    except (duckdb.Error,OSError) as e:
        p.exit(1,f"Profile failed ({type(e).__name__}); check source schemas.\n")
