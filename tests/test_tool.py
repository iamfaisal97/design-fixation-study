import io
import json
import shutil

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from statsmodels.stats.inter_rater import aggregate_raters, cohens_kappa as sm_cohen, fleiss_kappa as sm_fleiss

import anonymize
import coding
import human
import references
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


def test_cohen_matches_statsmodels():
    rng = np.random.default_rng(2)
    ratings = rng.integers(0, 3, size=(40, 2))
    table = np.zeros((3, 3))
    for a, b in ratings:
        table[a, b] += 1
    assert stats.cohen_kappa(ratings, 3) == pytest.approx(sm_cohen(table).kappa)
    assert stats.cohen_kappa(np.zeros((5, 2), int), 2) is None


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
    assert '"second_cup": {"status"' in prompt and "[essential: every water bottle has this]" in prompt
    assert inventory[0]["category"] == ""                      # optional column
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
        def call(prompt, images):
            calls.append(model)
            if "List the features of the example" in prompt:
                assert len(images) == 1
                return coding.CallResult(json.dumps(DETECTED), 10, 5)
            assert len(images) == 2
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
    assert lines[0].startswith("reference_id,sketch_id,model,model_id")
    assert "copied" in lines[1]


def test_failed_model_call_is_recorded_not_fatal(client, monkeypatch):
    def broken(prompt, images):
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
    assert grok_row.startswith(f"water_bottle,{entry['sketch_id']},grok,") and "dimensions:" in grok_row


# ---------------------------------------------------------------- references

DETECTED = {"product": "coffee mug", "features": [
    {"name": "Handle loop", "label": "1", "category": "component", "essential": False,
     "definition": "a C-shaped handle on the side"},
    {"name": "Speckled glaze", "label": "", "category": "style", "essential": False,
     "definition": "a speckled surface finish."},
    {"name": "Cup body", "label": "", "category": "shape", "essential": True,
     "definition": "a cylindrical vessel"}]}


def test_inventory_validation_and_keys():
    clean = coding.validate_inventory([{"name": "Handle loop", "definition": "x."},
                                       {"name": "Handle loop", "definition": "y", "key": "other"}])
    assert [e["key"] for e in clean] == ["handle_loop", "other"] and clean[0]["definition"] == "x"
    for bad in ([], [{"name": "", "definition": "x"}], [{"name": "a", "definition": "x", "essential": True}],
                [{"name": "a", "definition": "x", "category": "colour"}]):
        with pytest.raises(ValueError):
            coding.validate_inventory(bad)


def test_feature_version_ignores_types_only():
    inventory = [dict(e) for e in coding.DEFAULT_INVENTORY]
    version = coding.features_prompt_version(inventory)
    inventory[0]["category"] = "shape"
    assert coding.features_prompt_version(inventory) == version
    inventory[0]["definition"] = "something else"
    assert coding.features_prompt_version(inventory) != version


def test_new_reference_needs_confirmed_features(client, workdir):
    assert client.get("/api/status").json()["reference"]["id"] == "water_bottle"
    upload = {"file": ("mug.jpg", png_bytes(exif=True))}
    assert client.post("/api/references", files=upload, data={"name": "Mug"}).status_code == 400
    ref = client.post("/api/references", files=upload,
                      data={"name": "Mug", "no_personal_data": "true"}).json()
    assert ref["id"].startswith("mug_") and not ref["confirmed"]
    image = Image.open(workdir / "references" / ref["id"] / "image.png")
    assert not image.getexif()                                   # metadata stripped

    sketch = upload_and_anonymize(client)["sketch_id"]
    response = client.post(f"/api/evaluate/{sketch}")
    assert response.status_code == 400 and "not confirmed" in response.json()["detail"]

    proposal = client.post(f"/api/references/{ref['id']}/detect", json={"model": "claude"}).json()
    assert proposal["product"] == "coffee mug" and len(proposal["inventory"]) == 3
    assert client.get("/api/status").json()["reference"]["confirmed"] is False   # proposal only

    body = {"product": "coffee mug", "inventory": proposal["inventory"], "confirmed_by": ""}
    assert client.put(f"/api/references/{ref['id']}/features", json=body).status_code == 400
    saved = client.put(f"/api/references/{ref['id']}/features", json=body | {"confirmed_by": "FK"}).json()
    assert saved["confirmed"] and saved["problem"] is None

    evaluation = client.post(f"/api/evaluate/{sketch}").json()
    assert evaluation["reference_id"] == ref["id"] and evaluation["product"] == "coffee mug"
    assert "every coffee mug has this" in coding.features_prompt(saved["inventory"], "coffee mug")
    # evaluations are kept per reference
    client.post("/api/references/water_bottle/activate")
    assert client.get("/api/evaluations").json() == {}
    client.post(f"/api/references/{ref['id']}/activate")
    assert set(client.get("/api/evaluations").json()) == {sketch}


def test_builtin_features_can_be_edited(client):
    inventory = client.get("/api/status").json()["reference"]["inventory"]
    inventory[4]["category"] = "style"
    saved = client.put("/api/references/water_bottle/features",
                       json={"product": "water bottle", "inventory": inventory, "confirmed_by": "FK"}).json()
    assert saved["inventory"][4]["category"] == "style" and saved["source"] == "edited in the tool"


# ---------------------------------------------------------------- human rater

def human_csv(rows):
    header = human.template_columns(coding.DEFAULT_INVENTORY)
    lines = [",".join(header)] + [",".join(str(row.get(c, "")) for c in header) for row in rows]
    return "\n".join(lines).encode()


def test_human_import_validates_everything(client):
    ids = [upload_and_anonymize(client, f"h{i}.png", png_bytes((i * 50, 9, 9)))["sketch_id"] for i in range(2)]
    template = client.get("/api/human/template.csv").text.splitlines()
    assert template[0].startswith("sketch_id,rater,fixation_count,straw") and len(template) == 3

    good = {"sketch_id": ids[0], "rater": "R1", "straw": "copied", "lock": "absent", "handle": "absent",
            "scale": "modified", "curve": "absent", "second_cup": "absent", "other_shape": "1",
            "structural_fixation": "yes", "overall_fixation": "low"}
    bad = good | {"sketch_id": ids[1], "lock": "maybe"}
    response = client.post("/api/human/import", files={"file": ("r.csv", human_csv([good, bad]))})
    assert response.status_code == 400 and "lock must be" in response.json()["detail"]
    assert client.get("/api/human/ratings").json() == {}                 # all or nothing

    unknown = good | {"sketch_id": "sketch_nope"}
    assert client.post("/api/human/import", files={"file": ("r.csv", human_csv([unknown]))}).status_code == 400
    blank = {"sketch_id": ids[1]}                                        # untouched template row
    assert client.post("/api/human/import", files={"file": ("r.csv", human_csv([good, blank]))}).json() == {"imported": 1}
    record = client.get("/api/human/ratings").json()[ids[0]]["R1"]
    assert record["other"] == {"component": 0, "shape": 1, "style": 0}
    assert record["dimensions"] == {"structural_fixation": True, "overall_fixation": "low"}
    assert human.counts(record, coding.DEFAULT_INVENTORY)["total_fixed"] == 3

    # entering the codes again replaces them
    form = good | {"straw": "absent"}
    assert client.post("/api/human/ratings", json=form).status_code == 200
    assert client.get("/api/human/ratings").json()[ids[0]]["R1"]["features"]["straw"] == "absent"


def test_models_vs_human_and_types(client):
    ids = [upload_and_anonymize(client, f"s{i}.png", png_bytes((i * 40, 255, 255)))["sketch_id"]
           for i in range(4)]
    for sketch_id in ids:
        client.post(f"/api/evaluate/{sketch_id}")
    # the rater codes exactly what gpt4o says (straw copied, rest absent)
    rows = [{"sketch_id": i, "rater": "R1", "straw": "copied", "lock": "absent", "handle": "absent",
             "scale": "absent", "curve": "absent", "second_cup": "absent",
             "structural_fixation": "yes"} for i in ids]
    client.post("/api/human/import", files={"file": ("r.csv", human_csv(rows))})

    report = client.get("/api/agreement").json()
    r1 = report["human"]["R1"]
    assert r1["n_sketches"] == 4
    assert r1["models"]["gpt4o"]["features"]["agree_pct"] == 100
    assert r1["models"]["claude"]["features"]["agree_pct"] == pytest.approx(100 * 20 / 24)
    assert r1["models"]["gpt4o"]["count_mean_abs_diff"] == 0
    assert r1["models"]["grok"]["dimensions"]["structural_fixation"]["agree_pct"] == 0
    assert r1["all_four"]["n_sketches"] == 4

    counts = {i: [e["models"][m]["features"]["counts"]["reused"] for m in stats.MODELS]
              for i, e in client.get("/api/evaluations").json().items()}
    aggregate = report["aggregate"]
    assert set(aggregate["sketches"]) == set(ids)
    same_pairs = [a == b for c in counts.values() for i, a in enumerate(c) for b in c[i + 1:]]
    assert aggregate["all"]["models"]["agree_pct"] == pytest.approx(100 * np.mean(same_pairs))
    assert aggregate["all"]["human"]["agree_pct"] == pytest.approx(
        100 * np.mean([n == 1 for c in counts.values() for n in c]))      # the rater counted 1
    assert aggregate["all"]["human"]["n_sketches"] == 4

    types = report["types"]
    assert [s["key"] for s in types["sources"]] == ["gpt4o", "claude", "grok", "R1"]
    assert types["by_type"]["component"]["claude"]["mean"] == 2        # straw + lock
    assert types["by_type"]["component"]["R1"]["mean"] == 1
    assert types["by_type"]["shape"]["gpt4o"]["total"] == 0
    assert types["by_feature"]["lock"]["claude"] == 100 and types["by_feature"]["lock"]["R1"] == 0

    lines = client.get("/api/export.csv").text.strip().splitlines()
    assert len(lines) == 1 + 4 * 3 + 4 and lines[-1].split(",")[2] == "human"



def test_aggregate_agreement_is_the_share_of_equal_counts():
    def evaluation(sketch_id, counts):
        return {"sketch_id": sketch_id, "models": {m: {"features": {
            "status": "success", "data": {}, "counts": {"reused": n}}}
            for m, n in zip(stats.MODELS, counts)}}

    evaluations = [evaluation("s1", [2, 2, 3]), evaluation("s2", [1, 1, 1])]
    ratings = [{"sketch_id": "s1", "rater": "R", "reused": 2},
               {"sketch_id": "s2", "rater": "R", "reused": 4}]
    result = stats.aggregate_agreement(evaluations, ratings, lambda r: {"reused": r["reused"]})
    assert result["models"]["agree_pct"] == pytest.approx(100 * (1 + 3) / 6)   # s1: 1 of 3 pairs, s2: 3 of 3
    assert result["human"]["agree_pct"] == pytest.approx(100 * 2 / 6)          # s1: 2 of 3 models, s2: none
    assert result["human"]["n_sketches"] == 2


def test_count_only_human_rating(client):
    ids = [upload_and_anonymize(client, f"c{i}.png", png_bytes((i * 60, 30, 30)))["sketch_id"]
           for i in range(3)]
    for sketch_id in ids:
        client.post(f"/api/evaluate/{sketch_id}")
    csv_text = "sketch_id,rater,fixation_count\n" + "\n".join(f"{i},S,1" for i in ids)
    response = client.post("/api/human/import", files={"file": ("s.csv", csv_text.encode())})
    assert response.status_code == 200, response.text
    record = client.get("/api/human/ratings").json()[ids[0]]["S"]
    assert record["fixation_count"] == 1 and record["features"] == {}

    bad = "sketch_id,rater,fixation_count\n" + f"{ids[0]},S,9"
    assert client.post("/api/human/import", files={"file": ("b.csv", bad.encode())}).status_code == 400

    report = client.get("/api/agreement").json()
    assert report["aggregate"]["all"]["human"]["n_sketches"] == 3
    assert report["human"]["S"]["models"]["gpt4o"]["count_mean_abs_diff"] == 0
    assert report["human"]["S"]["models"]["gpt4o"]["features"]["n"] == 0     # no feature codes
    assert all(s["key"] != "S" or s["n_sketches"] == 0 for s in report["types"]["sources"])
    lines = client.get("/api/export.csv").text.strip().splitlines()
    assert lines[-1].split(",")[2] == "human"
