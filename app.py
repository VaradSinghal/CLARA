"""Vercel entry point. This app has no connection to a clinical store."""
import json
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

base = Path(__file__).parent / "clara"
data = json.loads((base / 'demo.json').read_text())
app = FastAPI(title="CLARA synthetic aggregate demo")
app.mount("/static", StaticFiles(directory=base / "web"), name="assets")

@app.get("/")
def home():
    return FileResponse(base / "web" / "index.html")

@app.get("/api/status")
def status():
    return {"ready": True, "mode": "aggregate demo"}

@app.get("/api/catalog")
def catalog():
    return {**data["catalog"], "examples": [
        {"label": item["label"], "query": item["query"]} for item in data["examples"]
    ]}

@app.get("/api/quality")
def quality():
    return data["quality"]

@app.get("/api/activity")
def activity():
    return data["activity"]

@app.get("/api/official")
def official():
    return data["official"]

@app.post("/api/cohort")
def cohort(query: dict):
    for item in data["examples"]:
        if item["query"] == {"lab_after_first_drug": False, **query}:
            return item["result"]
    raise HTTPException(422, "Only the published synthetic examples are available here.")
