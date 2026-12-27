"""Annual event totals for fixed domains. No row-level data leaves this module."""
from .research import MIN_COHORT

def annual_activity(con):
    series = {}
    for table, field in (("observations", "event_date"), ("medications", "start_date"),
                         ("conditions", "start_date")):
        rows = con.execute(f"""
            SELECT year({field}) AS yr, count(*) AS events
            FROM {table} GROUP BY yr
            HAVING count(DISTINCT patient_id) >= ?
            ORDER BY yr DESC LIMIT 40
        """, [MIN_COHORT]).fetchall()
        series[table] = dict(reversed(rows))
    return series
