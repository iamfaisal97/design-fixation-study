"""
Reference designs: the example shown to participants, plus the features
of it that are counted.

    built-in    stimuli/example.png, the annotated water bottle of the
                studies, with the six annotated features (coding.py). Its
                feature list can be edited; the edit is saved in
                references/water_bottle/features.json.
    uploaded    any image. It is saved in references/<id>/image.png as a
                clean copy without metadata. One model proposes the feature
                list (coding.detect_features); a researcher edits and
                confirms it. Sketches can only be coded against a reference
                whose feature list was confirmed.

references/active.txt holds the id of the reference in use. The folder is
gitignored.
"""

import io
import json
import re
import secrets
from datetime import datetime
from pathlib import Path

from PIL import Image, UnidentifiedImageError

import anonymize
import coding

REFERENCES_DIR = Path("references")
ACTIVE_FILE = REFERENCES_DIR / "active.txt"
BUILTIN_ID = "water_bottle"
REFERENCE_ID = re.compile(r"^[a-z0-9_]{1,60}$")


def _folder(reference_id: str) -> Path:
    if not REFERENCE_ID.match(reference_id or ""):
        raise ValueError("Unknown reference")
    return REFERENCES_DIR / reference_id


def _read_meta(reference_id: str) -> dict:
    path = _folder(reference_id) / "features.json"
    return json.loads(path.read_text()) if path.exists() else {}


def _write_meta(reference_id: str, meta: dict) -> None:
    folder = _folder(reference_id)
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / "features.json.tmp"
    temporary.write_text(json.dumps(meta, indent=2, ensure_ascii=False))
    temporary.replace(folder / "features.json")


def get(reference_id: str) -> dict:
    """
    {id, name, product, image_path, inventory, confirmed, builtin, ...}.
    Raises ValueError for an unknown id or a malformed feature list.
    """
    meta = _read_meta(reference_id)
    if reference_id == BUILTIN_ID:
        return {
            "id": BUILTIN_ID,
            "name": meta.get("name") or "Water bottle (built-in)",
            "product": meta.get("product") or coding.DEFAULT_PRODUCT,
            "image_path": coding.REFERENCE_IMAGE,
            "inventory": meta["inventory"] if meta.get("inventory") else coding.load_inventory(),
            "confirmed": True,
            "builtin": True,
            "source": "edited in the tool" if meta.get("inventory") else (
                str(coding.INVENTORY_FILE) if coding.INVENTORY_FILE.exists()
                else "the six annotated features"),
            "detection": meta.get("detection"),
        }
    if not meta:
        raise ValueError("Unknown reference")
    return {
        "id": reference_id,
        "name": meta["name"],
        "product": meta.get("product") or "",
        "image_path": _folder(reference_id) / "image.png",
        "inventory": meta.get("inventory") or [],
        "confirmed": bool(meta.get("confirmed")),
        "builtin": False,
        "source": f"confirmed by {meta['confirmed_by']}" if meta.get("confirmed") else "not confirmed yet",
        "detection": meta.get("detection"),
    }


def list_all() -> list:
    ids = [BUILTIN_ID] + sorted(
        path.parent.name for path in REFERENCES_DIR.glob("*/features.json")
        if path.parent.name != BUILTIN_ID)
    summaries = []
    for reference_id in ids:
        try:
            reference = get(reference_id)
        except (ValueError, KeyError, json.JSONDecodeError):
            continue
        summaries.append({key: reference[key] for key in
                          ("id", "name", "product", "confirmed", "builtin")}
                         | {"n_counted": sum(not e["essential"] for e in reference["inventory"])})
    return summaries


def active() -> dict:
    reference_id = ACTIVE_FILE.read_text().strip() if ACTIVE_FILE.exists() else BUILTIN_ID
    try:
        return get(reference_id)
    except (ValueError, KeyError, json.JSONDecodeError):
        return get(BUILTIN_ID)


def set_active(reference_id: str) -> dict:
    reference = get(reference_id)
    REFERENCES_DIR.mkdir(parents=True, exist_ok=True)
    ACTIVE_FILE.write_text(reference_id)
    return reference


def create(filename: str, content: bytes, name: str, no_personal_data: bool) -> dict:
    """Save a new reference image (metadata stripped) and make it active."""
    name = (name or "").strip()
    if not name:
        raise ValueError("Give the reference a name")
    if not no_personal_data:
        raise ValueError("Confirm that the image shows no names, faces or other personal data")
    if Path(filename or "").suffix.lower() not in anonymize.RAW_EXTENSIONS:
        raise ValueError("Upload a PNG, JPG or WEBP image")
    if len(content) > anonymize.MAX_UPLOAD_BYTES:
        raise ValueError("Image is larger than 40 MB")
    try:
        with Image.open(io.BytesIO(content)) as image:
            image.verify()
    except (UnidentifiedImageError, OSError, SyntaxError):
        raise ValueError("The file is not a readable image")

    slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40] or "reference"
    reference_id = f"{slug}_{secrets.token_hex(2)}"
    folder = _folder(reference_id)
    folder.mkdir(parents=True, exist_ok=True)
    source = folder / "upload.tmp"
    source.write_bytes(content)
    try:
        anonymize.clean_image(source, []).save(folder / "image.png", format="PNG")
    finally:
        source.unlink(missing_ok=True)
    _write_meta(reference_id, {"name": name, "product": "", "inventory": [],
                               "confirmed": False,
                               "created_at": datetime.now().isoformat(timespec="seconds")})
    return set_active(reference_id)


def detect(reference_id: str, model: str) -> dict:
    """Ask a model for the feature list. The proposal is stored for
    provenance but only used once a researcher saves it."""
    reference = get(reference_id)
    answer = coding.detect_features(reference["image_path"], model)
    meta = _read_meta(reference_id)
    meta["detection"] = {key: answer.get(key) for key in
                         ("status", "error", "model", "model_id", "prompt_version",
                          "product", "inventory", "raw")}
    meta["detection"]["at"] = datetime.now().isoformat(timespec="seconds")
    if reference_id == BUILTIN_ID:
        meta.setdefault("inventory", [])
    _write_meta(reference_id, meta)
    if answer["status"] != "success":
        raise ValueError(f"{coding.MODELS[model][0]} could not list the features: {answer['error']}")
    return {"product": answer["product"], "inventory": answer["inventory"],
            "model": model, "model_id": answer["model_id"]}


def save_features(reference_id: str, product: str, inventory, confirmed_by: str) -> dict:
    """Store the researcher-confirmed feature list."""
    reference = get(reference_id)
    product = (product or "").strip()
    confirmed_by = (confirmed_by or "").strip()
    if not product:
        raise ValueError("Enter the product type (e.g. water bottle)")
    if not confirmed_by:
        raise ValueError("Enter your initials")
    inventory = coding.validate_inventory(inventory)
    meta = _read_meta(reference_id)
    meta.update({"name": reference["name"], "product": product, "inventory": inventory,
                 "confirmed": True, "confirmed_by": confirmed_by,
                 "confirmed_at": datetime.now().isoformat(timespec="seconds")})
    _write_meta(reference_id, meta)
    return get(reference_id)


def evaluation_problem(reference: dict):
    """Why sketches cannot be coded against this reference, or None."""
    if not reference["confirmed"] or not reference["inventory"]:
        return (f"The feature list of the reference '{reference['name']}' is not confirmed yet. "
                "Open 'Edit features', check the list and save it.")
    return None
