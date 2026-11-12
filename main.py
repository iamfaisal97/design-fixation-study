"""
Design Fixation Analyzer: one-page web tool.

    1. Drop a student sketch; black out identifying marks; it is saved as an
       anonymized copy (anonymize.py). Only anonymized copies are ever sent.
    2. Run the three-model evaluation (coding.py): structural / functional /
       surface fixation + overall level, and feature counts.
    3. Study-level agreement across all evaluated sketches (stats.py) and
       export of the results.

Run:  uv run python main.py   then open http://localhost:8000
"""

import csv
import io
import json
import threading
import uuid
from datetime import datetime
from pathlib import Path

import uvicorn
from dotenv import load_dotenv
from fastapi import Body, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

load_dotenv()

import anonymize  # noqa: E402
import coding  # noqa: E402
import stats  # noqa: E402

BASE_DIR = Path(__file__).resolve().parent
RESULTS_FILE = Path("results") / "evaluations.json"
_results_lock = threading.Lock()

app = FastAPI(title="Design Fixation Analyzer")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


def bad_request(error):
    raise HTTPException(status_code=400, detail=str(error))


# ------------------------------------------------------------------
# Stored evaluations
# ------------------------------------------------------------------

def load_evaluations() -> list:
    if not RESULTS_FILE.exists():
        return []
    return json.loads(RESULTS_FILE.read_text())


def append_evaluation(evaluation: dict) -> None:
    with _results_lock:
        evaluations = load_evaluations()
        evaluations.append(evaluation)
        RESULTS_FILE.parent.mkdir(parents=True, exist_ok=True)
        temporary = RESULTS_FILE.with_suffix(".tmp")
        temporary.write_text(json.dumps(evaluations, indent=2))
        temporary.replace(RESULTS_FILE)


def latest_evaluations() -> dict:
    """{sketch_id: most recent evaluation}; every earlier one stays in the file."""
    latest = {}
    for evaluation in load_evaluations():
        latest[evaluation["sketch_id"]] = evaluation
    return latest


def current_inventory():
    try:
        return coding.load_inventory()
    except ValueError as error:
        bad_request(error)


# ------------------------------------------------------------------
# Page and images
# ------------------------------------------------------------------

@app.get("/", include_in_schema=False)
def index():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/images/reference.png")
def reference_image():
    return FileResponse(coding.REFERENCE_IMAGE)


@app.get("/images/{sketch_id}.png")
def sketch_image(sketch_id: str):
    # Only anonymized copies are served; raw scans go through /api/raw.
    if sketch_id not in anonymize.load_manifest():
        raise HTTPException(404)
    return FileResponse(anonymize.STIMULI_DIR / f"{sketch_id}.png",
                        headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------
# Status
# ------------------------------------------------------------------

@app.get("/api/status")
def status():
    inventory = current_inventory()
    keys = coding.api_keys_present()
    return {
        "models": {key: {"provider": provider, "model_id": model_id,
                         "api_key": keys[key]}
                   for key, (provider, model_id) in coding.MODELS.items()},
        "reference": coding.REFERENCE_IMAGE.name,
        "inventory": inventory,
        "inventory_source": str(coding.INVENTORY_FILE)
                            if coding.INVENTORY_FILE.exists() else "built-in default",
        "count_modified_as_fixed": coding.COUNT_MODIFIED_AS_FIXED,
    }


@app.get("/api/sketches")
def sketches():
    latest = latest_evaluations()
    manifest = anonymize.load_manifest()
    return {
        "sketches": [{
            "sketch_id": sketch_id,
            "redactions": int(entry["redactions"]),
            "checked_by": entry["checked_by"],
            "anonymized_at": entry["anonymized_at"],
            "evaluated_at": latest[sketch_id]["finished"] if sketch_id in latest else None,
            "changed_since_evaluation": sketch_id in latest
                and latest[sketch_id]["sketch_sha256"] != entry["sha256"],
        } for sketch_id, entry in sorted(manifest.items())],
        "not_anonymized": anonymize.unanonymized_files(),
    }


# ------------------------------------------------------------------
# Anonymization
# ------------------------------------------------------------------

@app.post("/api/upload")
async def upload(file: UploadFile = File(...)):
    content = await file.read()
    try:
        name = anonymize.save_upload(file.filename, content)
        return {"raw_file": name, **anonymize.raw_size(name)}
    except ValueError as error:
        bad_request(error)


@app.get("/api/raw/{name}")
def raw_scan(name: str):
    try:
        return FileResponse(anonymize.raw_path(name),
                            headers={"Cache-Control": "no-store"})
    except ValueError:
        raise HTTPException(404)


@app.get("/api/sketches/{sketch_id}/raw")
def raw_of_sketch(sketch_id: str):
    try:
        name = anonymize.raw_for_sketch(sketch_id)
        return {"raw_file": name, **anonymize.raw_size(name)}
    except ValueError as error:
        bad_request(error)


@app.post("/api/anonymize")
def save_anonymized(payload: dict = Body(...)):
    try:
        return anonymize.anonymize(payload.get("raw_file", ""), payload.get("boxes"),
                                   payload.get("checked_by", ""),
                                   payload.get("confirmed") is True)
    except ValueError as error:
        bad_request(error)


# ------------------------------------------------------------------
# Evaluation
# ------------------------------------------------------------------

@app.post("/api/evaluate/{sketch_id}")
def evaluate(sketch_id: str):
    problem = anonymize.sending_problem(sketch_id)
    if problem:
        bad_request(problem)
    missing = [key for key, present in coding.api_keys_present().items() if not present]
    if missing:
        bad_request(f"API key missing in .env for: {', '.join(missing)}")

    inventory = current_inventory()
    sketch_path = anonymize.STIMULI_DIR / f"{sketch_id}.png"
    started = datetime.now()
    result = coding.evaluate_sketch(sketch_path, coding.REFERENCE_IMAGE, inventory)
    evaluation = {
        "id": uuid.uuid4().hex,
        "sketch_id": sketch_id,
        "sketch_sha256": anonymize.file_sha256(sketch_path),
        "reference": str(coding.REFERENCE_IMAGE),
        "reference_sha256": anonymize.file_sha256(coding.REFERENCE_IMAGE),
        "started": started.isoformat(timespec="seconds"),
        "finished": datetime.now().isoformat(timespec="seconds"),
        **result,
    }
    append_evaluation(evaluation)
    return evaluation


@app.get("/api/evaluations")
def evaluations():
    return latest_evaluations()


def comparable(latest: dict, inventory: list) -> list:
    """Latest evaluations coded with the current reference inventory."""
    version = coding.features_prompt_version(inventory)
    return [e for e in latest.values() if e["prompt_versions"]["features"] == version]


@app.get("/api/agreement")
def agreement():
    inventory = current_inventory()
    latest = latest_evaluations()
    report = stats.study_agreement(comparable(latest, inventory), inventory)
    report["excluded_other_inventory"] = len(latest) - len(comparable(latest, inventory))
    return report


# ------------------------------------------------------------------
# Export
# ------------------------------------------------------------------

@app.get("/api/export.json")
def export_json():
    return Response(json.dumps(load_evaluations(), indent=2), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="evaluations.json"'})


@app.get("/api/export.csv")
def export_csv():
    """One row per sketch and model (latest evaluation of each sketch)."""
    inventory = current_inventory()
    keys = [e["key"] for e in inventory]
    columns = (["sketch_id", "model", "model_id", "evaluated_at", "dimensions_status"]
               + coding.DIMENSIONS + ["overall_level", "features_status"] + keys
               + ["other_reused_elements", "reused", "total_fixed", "strict_reused",
                  "strict_total_fixed", "features_prompt_version", "errors"])
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns)
    writer.writeheader()
    for sketch_id, evaluation in sorted(latest_evaluations().items()):
        for model, answer in evaluation["models"].items():
            dims, feats = answer["dimensions"], answer["features"]
            row = {"sketch_id": sketch_id, "model": model, "model_id": answer["model_id"],
                   "evaluated_at": evaluation["finished"],
                   "dimensions_status": dims["status"], "features_status": feats["status"],
                   "features_prompt_version": evaluation["prompt_versions"]["features"],
                   "errors": "; ".join(f"{name}: {part['error']}" for name, part in
                                       (("dimensions", dims), ("features", feats))
                                       if part["status"] != "success")}
            if dims["status"] == "success":
                row.update({key: int(dims["data"][key]["present"]) for key in coding.DIMENSIONS})
                row["overall_level"] = dims["data"]["overall_fixation"]["level"]
            if feats["status"] == "success":
                elements = feats["data"]["elements"]
                row.update({key: elements[key]["status"] for key in keys if key in elements})
                row["other_reused_elements"] = "; ".join(
                    f"{o['element']} ({o['status']})" for o in feats["data"]["other_reused_elements"])
                row.update({key: feats["counts"][key] for key in
                            ("reused", "total_fixed", "strict_reused", "strict_total_fixed")})
            writer.writerow(row)
    return Response(buffer.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="evaluations.csv"'})


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000)
