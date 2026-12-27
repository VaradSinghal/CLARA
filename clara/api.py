"""Local research interface. Run on loopback, never expose the private database."""
from pathlib import Path
import os
import duckdb
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from .research import CohortQuery, OFFICIAL_QUERY, release, report_from, DRUG_NAMES
from .pipeline import CATALOG
from .activity import annual_activity

WEB=Path(__file__).parent/"web"

def create_app(db: Path | str | None = None):
    database=Path(db or os.environ.get("CLARA_DB","output/clara.duckdb"))
    app=FastAPI(title="CLARA · Clinical Layer for Anonymized Research Access",version="0.2.0",docs_url="/docs",redoc_url=None)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, _exc: RequestValidationError):
        # Pydantic's default error can echo untrusted input. Never do that.
        return JSONResponse(status_code=422,content={"detail":"Invalid clinical query. Only documented aggregate filters are accepted."})

    def check_db():
        if not database.is_file():
            raise HTTPException(503,"Build the clinical dataset before querying.")

    @app.get("/api/status")
    def status():
        return {"ready":database.is_file(),"mode":"local aggregate research"}

    @app.get("/api/quality")
    def quality():
        check_db()
        try:
            with duckdb.connect(str(database),read_only=True) as con:
                return report_from(con)
        except duckdb.Error:
            raise HTTPException(503,"Clinical database unavailable.") from None

    @app.get("/api/activity")
    def activity():
        check_db()
        with duckdb.connect(str(database), read_only=True) as con:
            return annual_activity(con)

    @app.get("/api/catalog")
    def catalog():
        return {"drugs":DRUG_NAMES,
                "numeric_labs":[{"code":c,"unit":v["unit"]} for c,v in CATALOG["numeric_units"].items()],
                "official_query":OFFICIAL_QUERY.model_dump(exclude_none=True)}

    @app.post("/api/cohort")
    def query(criteria: CohortQuery):
        check_db()
        try:
            return release(database,criteria)
        except duckdb.Error:
            raise HTTPException(503,"Clinical query unavailable.") from None

    @app.get("/api/official")
    def official():
        return query(OFFICIAL_QUERY)

    if WEB.is_dir():
        app.mount("/static",StaticFiles(directory=WEB),name="static")
        @app.get("/",include_in_schema=False)
        def homepage():
            return FileResponse(WEB/"index.html")
    return app

app=create_app()
