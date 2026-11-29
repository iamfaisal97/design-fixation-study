"""
Design Fixation Analyzer: one-page web tool.

    0. Choose the reference design (references.py): the built-in water
       bottle or any uploaded image whose features a model proposes and a
       researcher confirms.
    1. Drop a student sketch; black out identifying marks; it is saved as an
       anonymized copy (anonymize.py). Only anonymized copies are ever sent.
    2. Run the three-model evaluation (coding.py): structural / functional /
       surface fixation + overall level, and feature counts.
    3. Import the human rater's codes (human.py) and compare.
    4. Study-level agreement across all evaluated sketches (stats.py):
       between the models, models vs human rater, fixed-feature types per
       tool; export of the results.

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
from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

load_dotenv()

import anonymize  # noqa: E402
import coding  # noqa: E402
import human  # noqa: E402
import references  # noqa: E402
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


def reference_of(evaluation: dict) -> str:
    # Evaluations made before references existed used the built-in one.
    return evaluation.get("reference_id", references.BUILTIN_ID)


def latest_evaluations(reference_id: str) -> dict:
    """{sketch_id: most recent evaluation against this reference}; every
    earlier one stays in the file."""
    latest = {}
    for evaluation in load_evaluations():
        if reference_of(evaluation) == reference_id:
            latest[evaluation["sketch_id"]] = evaluation
    return latest


def active_reference() -> dict:
    try:
        return references.active()
    except ValueError as error:
        bad_request(error)


def comparable(latest: dict, reference: dict) -> list:
    """Latest evaluations coded with the reference's current feature list."""
    version = coding.features_prompt_version(reference["inventory"], reference["product"])
    return [e for e in latest.values() if e["prompt_versions"]["features"] == version]


# ------------------------------------------------------------------
# Page and images
# ------------------------------------------------------------------

@app.get("/", include_in_schema=False)
def index():
    # Always fetch the current page, so an updated tool is never hidden by
    # the browser cache; static files are versioned by modification time.
    html = (BASE_DIR / "static" / "index.html").read_text()
    for name in ("app.js", "app.css"):
        version = int((BASE_DIR / "static" / name).stat().st_mtime)
        html = html.replace(f"/static/{name}", f"/static/{name}?v={version}")
    return HTMLResponse(html, headers={"Cache-Control": "no-cache"})


@app.get("/images/reference.png")
def reference_image():
    return FileResponse(active_reference()["image_path"], headers={"Cache-Control": "no-store"})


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

def reference_summary(reference: dict) -> dict:
    return {key: reference[key] for key in
            ("id", "name", "product", "inventory", "confirmed", "builtin", "source")} | {
        "problem": references.evaluation_problem(reference),
        "detected_by": (reference.get("detection") or {}).get("model_id")}


@app.get("/api/status")
def status():
    reference = active_reference()
    keys = coding.api_keys_present()
    return {
        "models": {key: {"provider": provider, "model_id": model_id,
                         "api_key": keys[key]}
                   for key, (provider, model_id) in coding.MODELS.items()},
        "reference": reference_summary(reference),
        "references": references.list_all(),
        "categories": coding.CATEGORIES,
        "count_modified_as_fixed": coding.COUNT_MODIFIED_AS_FIXED,
    }


@app.get("/api/sketches")
def sketches():
    latest = latest_evaluations(active_reference()["id"])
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
# Reference designs
# ------------------------------------------------------------------

@app.post("/api/references")
async def add_reference(file: UploadFile = File(...), name: str = Form(""),
                        no_personal_data: str = Form("")):
    content = await file.read()
    try:
        return reference_summary(references.create(file.filename, content, name,
                                                   no_personal_data == "true"))
    except ValueError as error:
        bad_request(error)


@app.post("/api/references/{reference_id}/activate")
def activate_reference(reference_id: str):
    try:
        return reference_summary(references.set_active(reference_id))
    except ValueError as error:
        bad_request(error)


@app.post("/api/references/{reference_id}/detect")
def detect_reference_features(reference_id: str, payload: dict = Body(...)):
    model = payload.get("model", "")
    if not coding.api_keys_present().get(model):
        bad_request(f"No API key for {model or 'the chosen model'}")
    try:
        return references.detect(reference_id, model)
    except ValueError as error:
        bad_request(error)


@app.put("/api/references/{reference_id}/features")
def save_reference_features(reference_id: str, payload: dict = Body(...)):
    try:
        return reference_summary(references.save_features(
            reference_id, payload.get("product", ""), payload.get("inventory"),
            payload.get("confirmed_by", "")))
    except ValueError as error:
        bad_request(error)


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
    reference = active_reference()
    problem = references.evaluation_problem(reference)
    if problem:
        bad_request(problem)

    sketch_path = anonymize.STIMULI_DIR / f"{sketch_id}.png"
    started = datetime.now()
    result = coding.evaluate_sketch(sketch_path, reference["image_path"],
                                    reference["inventory"], reference["product"])
    evaluation = {
        "id": uuid.uuid4().hex,
        "sketch_id": sketch_id,
        "sketch_sha256": anonymize.file_sha256(sketch_path),
        "reference_id": reference["id"],
        "reference": str(reference["image_path"]),
        "reference_sha256": anonymize.file_sha256(reference["image_path"]),
        "started": started.isoformat(timespec="seconds"),
        "finished": datetime.now().isoformat(timespec="seconds"),
        **result,
    }
    append_evaluation(evaluation)
    return evaluation


@app.get("/api/evaluations")
def evaluations():
    return latest_evaluations(active_reference()["id"])


@app.get("/api/agreement")
def agreement():
    reference = active_reference()
    if not reference["inventory"]:
        return {"empty": True, "reason": "The reference has no feature list yet."}
    latest = latest_evaluations(reference["id"])
    current = comparable(latest, reference)
    inventory = reference["inventory"]
    report = stats.study_agreement(current, inventory, human.for_reference(reference),
                                   lambda record: human.counts(record, inventory))
    report["excluded_other_inventory"] = len(latest) - len(current)
    report["sketch_ids"] = sorted(e["sketch_id"] for e in current)
    report["min_sketches"] = stats.MIN_SKETCHES
    return report


# ------------------------------------------------------------------
# Human ratings
# ------------------------------------------------------------------

@app.get("/api/human/ratings")
def human_ratings():
    """{sketch_id: {rater: record}} for the active reference."""
    ratings = {}
    for record in human.for_reference(active_reference()):
        ratings.setdefault(record["sketch_id"], {})[record["rater"]] = record
    return ratings


@app.get("/api/human/template.csv")
def human_template():
    reference = active_reference()
    text = human.template_csv(reference["inventory"], sorted(anonymize.load_manifest()))
    return Response(text, media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="human_ratings_{reference["id"]}.csv"'})


@app.post("/api/human/import")
async def import_human_ratings(file: UploadFile = File(...)):
    reference = active_reference()
    try:
        text = (await file.read()).decode("utf-8-sig")
        n = human.import_csv(text, file.filename or "upload.csv", reference,
                             anonymize.load_manifest())
    except UnicodeDecodeError:
        bad_request("Save the file as CSV (UTF-8)")
    except ValueError as error:
        bad_request(error)
    return {"imported": n}


@app.post("/api/human/ratings")
def save_human_rating(payload: dict = Body(...)):
    reference = active_reference()
    try:
        record = human.parse_record(payload, reference["inventory"], "entered in the tool")
        human.save([record], reference, anonymize.load_manifest())
    except ValueError as error:
        bad_request(error)
    return record


# ------------------------------------------------------------------
# Export
# ------------------------------------------------------------------

@app.get("/api/export.json")
def export_json():
    return Response(json.dumps(load_evaluations(), indent=2), media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="evaluations.json"'})


@app.get("/api/export.csv")
def export_csv():
    """One row per sketch and model (latest evaluation of each sketch against
    the active reference), then one row per sketch and human rater."""
    reference = active_reference()
    inventory = reference["inventory"]
    keys = [e["key"] for e in inventory]
    columns = (["reference_id", "sketch_id", "model", "model_id", "evaluated_at", "dimensions_status"]
               + coding.DIMENSIONS + ["overall_level", "features_status"] + keys
               + ["other_reused_elements", "reused", "total_fixed", "strict_reused",
                  "strict_total_fixed", "features_prompt_version", "errors"])
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns)
    writer.writeheader()
    for sketch_id, evaluation in sorted(latest_evaluations(reference["id"]).items()):
        for model, answer in evaluation["models"].items():
            dims, feats = answer["dimensions"], answer["features"]
            row = {"reference_id": reference["id"], "sketch_id": sketch_id, "model": model, "model_id": answer["model_id"],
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
    for record in sorted(human.for_reference(reference), key=lambda r: (r["sketch_id"], r["rater"])):
        counts = human.counts(record, inventory)
        row = {"reference_id": reference["id"], "sketch_id": record["sketch_id"],
               "model": "human", "model_id": record["rater"], "evaluated_at": record["saved_at"],
               "features_status": "success",
               "features_prompt_version": record["features_version"],
               "other_reused_elements": "; ".join(f"{n} {c}" for c, n in record["other"].items() if n),
               "reused": counts["reused"], "total_fixed": counts["total_fixed"],
               "strict_reused": counts["strict_reused"], **record["features"]}
        dims = record["dimensions"]
        if dims:
            row["dimensions_status"] = "success"
            row.update({k: int(dims[k]) for k in coding.DIMENSIONS if k in dims})
            row["overall_level"] = dims.get("overall_fixation", "")
        writer.writerow(row)
    return Response(buffer.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="evaluations.csv"'})


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000)
