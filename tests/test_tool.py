import io
import json
import shutil

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from statsmodels.stats.inter_rater import aggregate_raters, fleiss_kappa as sm_fleiss

import anonymize
import coding
import stats
from conftest import ROOT

n = np.nan


# ---------------------------------------------------------------- statistics

# Krippendorff (2011): 4 observers x 12 units; published 0.743 / 0.815 / 0.849.
RELIABILITY = np.array([
    [1, 2, 3, 3, 2, 1, 4, 1, 2, n, n, n],
    [1, 2, 3, 3, 2, 2, 4, 1, 2, 5, n, 3],
    [n, 3, 3, 3, 2, 3, 4, 2, 2, 5, 1, n],
    [1, 2, 3, 3, 2, 4, 4, 1, 2, 5, 1, n],
]).T


@pytest.mark.parametrize("level, expected", [
    ("nominal", 0.743), ("ordinal", 0.815), ("interval", 0.849)])
def test_krippendorff_matches_published_values(level, expected):
    assert stats.krippendorff_alpha(RELIABILITY, level) == pytest.approx(expected, abs=5e-4)


def test_fleiss_matches_statsmodels():
    rng = np.random.default_rng(1)
    ratings = rng.integers(0, 3, size=(20, 3))
    expected = sm_fleiss(aggregate_raters(ratings, n_cat=3)[0])
    assert stats.fleiss_kappa(ratings, 3) == pytest.approx(expected)


def test_fleiss_undefined_without_variation():
    assert stats.fleiss_kappa(np.zeros((5, 3), int), 2) is None
    assert stats.fleiss_kappa(np.zeros((0, 3), int), 2) is None


# ---------------------------------------------------------------- coding

INVENTORY = coding.DEFAULT_INVENTORY + [
    {"key": "body", "name": "Body", "label": "", "definition": "a body", "essential": True}]


def dimensions_answer(present=True, level="high"):
    return {key: {"present": present, "justification": "x"} for key in coding.DIMENSIONS} | {
        "overall_fixation": {"level": level, "justification": "x"}}


def features_answer(inventory, statuses, others=()):
    return {"elements": {e["key"]: {"status": statuses.get(e["key"], "absent"),
                                    "evidence": "x", "annotation_used": False}
                         for e in inventory},
            "other_reused_elements": [{"element": o, "category": "shape", "status": s,
                                       "evidence": "x"} for o, s in others]}


def test_feature_counts_skip_essential_and_honour_modified_rule():
    data = features_answer(INVENTORY, {"straw": "copied", "lock": "modified", "body": "copied"},
                           [("cap", "modified")])
    lenient = coding.feature_counts(data, INVENTORY, count_modified=True)
    strict = coding.feature_counts(data, INVENTORY, count_modified=False)
    assert lenient["n_counted"] == 6
    assert (lenient["reused"], lenient["total_fixed"]) == (2, 3)
    assert (strict["reused"], strict["total_fixed"]) == (1, 1)
    assert lenient["strict_total_fixed"] == 1


def test_validators_reject_malformed_answers():
    coding.validate_dimensions(dimensions_answer())
    with pytest.raises(ValueError):
        coding.validate_dimensions(dimensions_answer(level="extreme"))
    with pytest.raises(ValueError):
        coding.validate_dimensions({**dimensions_answer(), "surface_fixation": {"present": "yes"}})
    data = features_answer(INVENTORY, {})
    coding.validate_features(data, INVENTORY)
    data["elements"]["straw"]["status"] = "maybe"
    with pytest.raises(ValueError):
        coding.validate_features(data, INVENTORY)


def test_parse_json_strips_code_fences():
    assert coding.parse_json('```json\n{"a": 1}\n```') == {"a": 1}


def test_dimensions_prompt_is_the_submitted_one():
    # Comparability with the pilot-study results depends on this prompt.
    assert "Code the sketch on these four dimensions" in coding.DIMENSIONS_PROMPT
    assert coding.DIMENSIONS_PROMPT.count("(yes/no)") == 3


def test_inventory_csv_and_prompt(tmp_path):
    path = tmp_path / "inventory.csv"
    shutil.copy(ROOT / "stimuli" / "reference_inventory.example.csv", path)
    inventory = coding.load_inventory(path)
    assert [e["key"] for e in inventory][-1] == "body" and inventory[-1]["essential"]
    prompt = coding.features_prompt(inventory)
    assert '"second_cup": {"status"' in prompt and "[common to most water bottles]" in prompt
    path.write_text("key,name,label,definition,essential\nBad Key,x,,y,2\n")
    with pytest.raises(ValueError):
        coding.load_inventory(path)


# ---------------------------------------------------------------- anonymization and API

def png_bytes(color=(255, 255, 255), size=(400, 300), exif=False):
    image = Image.new("RGB", size, color)
    buffer = io.BytesIO()
    if exif:
        data = Image.Exif()
        data[0x010E] = "Student: Jane Doe"     # ImageDescription
        image.save(buffer, format="JPEG", exif=data)
    else:
        image.save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "stimuli").mkdir()
    shutil.copy(ROOT / "stimuli" / "example.png", tmp_path / "stimuli" / "example.png")
    return tmp_path


@pytest.fixture
def client(workdir, monkeypatch):
    import main
    calls = []

    def fake(model):
        def call(prompt, reference_b64, sketch_b64):
            calls.append(model)
            if "four dimensions" in prompt:
                answer = dimensions_answer(present=model != "grok", level="moderate")
            else:
                answer = features_answer(coding.DEFAULT_INVENTORY,
                                         {"straw": "copied", "lock": "modified" if model == "claude" else "absent"})
            return coding.CallResult(json.dumps(answer), 100, 50)
        return call

    monkeypatch.setattr(coding, "CALLERS", {m: fake(m) for m in coding.MODELS})
    test_client = TestClient(main.app)
    test_client.calls = calls
    return test_client


def upload_and_anonymize(client, name="scan.jpg", content=None, boxes=None):
    content = content or png_bytes(exif=name.endswith(".jpg"))
    raw = client.post("/api/upload", files={"file": (name, content)}).json()
    response = client.post("/api/anonymize", json={
        "raw_file": raw["raw_file"], "boxes": boxes or [{"x": 0, "y": 0, "w": 50, "h": 40}],
        "checked_by": "FK", "confirmed": True})
    assert response.status_code == 200, response.text
    return response.json()


def test_anonymized_copy_is_clean(client, workdir):
    entry = upload_and_anonymize(client)
    assert entry["sketch_id"].startswith("sketch_") and entry["sketch_id"] != "sketch_scan"
    clean = Image.open(workdir / "stimuli" / f"{entry['sketch_id']}.png")
    assert clean.getpixel((10, 10)) == (0, 0, 0)            # redacted
    assert clean.getpixel((200, 200)) == (255, 255, 255)    # untouched
    assert not clean.getexif() and not clean.info.get("exif")
    assert (workdir / "private" / "raw" / "scan.jpg").exists()
    assert anonymize.sending_problem(entry["sketch_id"]) is None


def test_existing_sketch_ids_are_kept(client):
    assert upload_and_anonymize(client, "sketch_01.png")["sketch_id"] == "sketch_01"


def test_anonymize_requires_confirmation_and_initials(client):
    raw = client.post("/api/upload", files={"file": ("a.png", png_bytes())}).json()
    body = {"raw_file": raw["raw_file"], "boxes": [], "checked_by": "FK", "confirmed": False}
    assert client.post("/api/anonymize", json=body).status_code == 400
    assert client.post("/api/anonymize", json=body | {"confirmed": True, "checked_by": " "}).status_code == 400


def test_upload_rejects_non_images_and_raw_paths_are_confined(client):
    assert client.post("/api/upload", files={"file": ("a.png", b"not an image")}).status_code == 400
    assert client.post("/api/upload", files={"file": ("a.pdf", png_bytes())}).status_code == 400
    assert client.get("/api/raw/..%2F..%2Fmain.py").status_code == 404
    assert client.get("/images/example.png").status_code == 404   # only manifest sketches


def test_unanonymized_or_changed_sketches_are_never_sent(client, workdir):
    Image.new("RGB", (50, 50)).save(workdir / "stimuli" / "sketch_99.png")
    response = client.post("/api/evaluate/sketch_99")
    assert response.status_code == 400 and "not been anonymized" in response.json()["detail"]
    assert client.get("/api/sketches").json()["not_anonymized"] == ["sketch_99"]

    entry = upload_and_anonymize(client)
    Image.new("RGB", (60, 60), "red").save(workdir / "stimuli" / f"{entry['sketch_id']}.png")
    assert client.post(f"/api/evaluate/{entry['sketch_id']}").status_code == 400
    assert client.calls == []


def test_missing_api_key_blocks_evaluation(client, monkeypatch):
    entry = upload_and_anonymize(client)
    monkeypatch.delenv("XAI_API_KEY")
    response = client.post(f"/api/evaluate/{entry['sketch_id']}")
    assert response.status_code == 400 and "grok" in response.json()["detail"]


def test_full_flow(client, workdir):
    assert client.get("/").status_code == 200
    status = client.get("/api/status").json()
    assert all(m["api_key"] for m in status["models"].values())

    ids = [upload_and_anonymize(client, f"s{i}.png", png_bytes((i * 40, 255, 255)))["sketch_id"]
           for i in range(4)]
    for sketch_id in ids:
        evaluation = client.post(f"/api/evaluate/{sketch_id}").json()
    assert len(client.calls) == 4 * 6

    models = evaluation["models"]
    assert models["claude"]["features"]["counts"]["reused"] == 2
    assert models["gpt4o"]["features"]["counts"]["reused"] == 1
    assert models["grok"]["dimensions"]["data"]["structural_fixation"]["present"] is False
    assert models["gpt4o"]["dimensions"]["input_tokens"] == 100

    client.post(f"/api/evaluate/{ids[0]}")                       # re-run keeps history
    assert len(json.loads((workdir / "results" / "evaluations.json").read_text())) == 5
    assert set(client.get("/api/evaluations").json()) == set(ids)
    assert client.get(f"/images/{ids[0]}.png").status_code == 200

    report = client.get("/api/agreement").json()
    dims, feats = report["dimensions"], report["features"]
    assert dims["n_sketches"] == 4 and feats["n_sketches"] == 4
    # grok always disagrees on the binary dimensions; everyone agrees on the level
    assert dims["items"]["structural_fixation"]["kappa"] < 0
    assert dims["items"]["overall_fixation"]["kappa"] is None
    assert dims["items"]["overall_fixation"]["unanimous_pct"] == 100
    assert feats["per_model"]["claude"]["mean_reused"] == 2
    assert feats["per_model"]["gpt4o"]["fixation_score_pct"] == 100

    csv_text = client.get("/api/export.csv").text
    lines = csv_text.strip().splitlines()
    assert len(lines) == 1 + 4 * 3
    assert lines[0].startswith("sketch_id,model,model_id")
    assert "copied" in lines[1]


def test_failed_model_call_is_recorded_not_fatal(client, monkeypatch):
    def broken(prompt, reference_b64, sketch_b64):
        return coding.CallResult("I cannot help with that.")
    monkeypatch.setitem(coding.CALLERS, "grok", broken)
    entry = upload_and_anonymize(client)
    evaluation = client.post(f"/api/evaluate/{entry['sketch_id']}").json()
    assert evaluation["models"]["grok"]["dimensions"]["status"] == "error"
    assert evaluation["models"]["grok"]["dimensions"]["raw"] == "I cannot help with that."
    assert evaluation["models"]["gpt4o"]["features"]["status"] == "success"
    report = client.get("/api/agreement").json()
    assert report["dimensions"]["n_sketches"] == 0
    grok_row = client.get("/api/export.csv").text.strip().splitlines()[3]
    assert grok_row.startswith(f"{entry['sketch_id']},grok,") and "dimensions:" in grok_row
