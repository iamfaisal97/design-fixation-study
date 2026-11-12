"""
Anonymization of student sketches before they are sent to any model API.
Only anonymized copies are ever sent.

1. A scan dropped into the tool is saved unchanged in private/raw/. That
   folder is gitignored, never sent anywhere, and only shown on this
   machine in the redaction editor.
2. The user blacks out names, student numbers, signatures, e-mail
   addresses and faces, confirms they checked the whole image, and saves.
   The clean copy is written to stimuli/<sketch_id>.png:
     - random sketch id (sketch_xxxxxx) unless the scan is already named
       sketch_* (keeps the ids of the pilot-study data);
     - boxes painted solid black;
     - EXIF orientation applied, then every bit of metadata dropped;
     - downscaled to at most MAX_SIDE pixels.
   private/id_map.csv maps the raw file to the sketch id.
3. stimuli/anonymization_manifest.csv records the SHA-256 of each clean
   copy. The tool refuses to send a sketch that is not in the manifest or
   whose file changed afterwards.
"""

import csv
import hashlib
import io
import re
import secrets
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError


RAW_DIR = Path("private/raw")
ID_MAP_FILE = Path("private/id_map.csv")
STIMULI_DIR = Path("stimuli")
MANIFEST_FILE = STIMULI_DIR / "anonymization_manifest.csv"

RAW_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
MAX_UPLOAD_BYTES = 40 * 1024 * 1024
MAX_SIDE = 2048
ID_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i
SKETCH_ID = re.compile(r"^sketch_[a-z0-9_]+$")

MANIFEST_COLUMNS = ["sketch_id", "sha256", "width", "height", "redactions",
                    "checked_by", "anonymized_at"]
ID_MAP_COLUMNS = ["raw_file", "sketch_id", "created_at"]


def _read_csv(path: Path, columns: list) -> list:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        missing = set(columns) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path} is missing columns: {sorted(missing)}")
        return list(reader)


def _write_csv(path: Path, columns: list, rows: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)


def load_manifest() -> dict:
    return {row["sketch_id"]: row for row in _read_csv(MANIFEST_FILE, MANIFEST_COLUMNS)}


def load_id_map() -> dict:
    """{raw file name: sketch_id}"""
    return {row["raw_file"]: row["sketch_id"]
            for row in _read_csv(ID_MAP_FILE, ID_MAP_COLUMNS)}


def file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ------------------------------------------------------------------
# Raw scans
# ------------------------------------------------------------------

def raw_path(name: str) -> Path:
    """Resolve a raw file name, refusing anything outside RAW_DIR."""
    path = RAW_DIR / name
    if name != Path(name).name or name.startswith(".") or not path.is_file():
        raise ValueError("Unknown raw file")
    return path


def save_upload(filename: str, content: bytes) -> str:
    """Store an uploaded scan in private/raw/ and return its file name."""
    suffix = Path(filename or "").suffix.lower()
    if suffix not in RAW_EXTENSIONS:
        raise ValueError("Upload a PNG, JPG or WEBP image")
    if len(content) > MAX_UPLOAD_BYTES:
        raise ValueError("Image is larger than 40 MB")
    try:
        with Image.open(io.BytesIO(content)) as image:
            image.verify()
    except (UnidentifiedImageError, OSError, SyntaxError):
        raise ValueError("The file is not a readable image")

    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", Path(filename).stem).strip("._") or "scan"
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    name, counter = f"{stem}{suffix}", 1
    while (RAW_DIR / name).exists():
        if (RAW_DIR / name).read_bytes() == content:
            return name                     # same scan uploaded again
        counter += 1
        name = f"{stem}_{counter}{suffix}"
    (RAW_DIR / name).write_bytes(content)
    return name


def raw_for_sketch(sketch_id: str) -> str:
    for raw_file, mapped in load_id_map().items():
        if mapped == sketch_id:
            raw_path(raw_file)
            return raw_file
    raise ValueError(f"No original scan found for {sketch_id}")


def raw_size(name: str) -> dict:
    with Image.open(raw_path(name)) as image:
        width, height = ImageOps.exif_transpose(image).size
    return {"width": width, "height": height}


# ------------------------------------------------------------------
# Redaction
# ------------------------------------------------------------------

def clean_image(source: Path, boxes) -> Image.Image:
    """Metadata-free RGB copy of source with the boxes (x, y, w, h in
    upright-image pixels) painted black."""
    with Image.open(source) as opened:
        rgb = ImageOps.exif_transpose(opened).convert("RGB")

    draw = ImageDraw.Draw(rgb)
    for index, box in enumerate(boxes):
        try:
            x, y, w, h = (int(round(float(box[key]))) for key in "xywh")
        except (KeyError, TypeError, ValueError):
            raise ValueError(f"Box {index} must have numeric x, y, w, h")
        left, top = max(0, x), max(0, y)
        right, bottom = min(rgb.width, x + w), min(rgb.height, y + h)
        if right <= left or bottom <= top:
            raise ValueError(f"Box {index} lies outside the image")
        draw.rectangle([left, top, right - 1, bottom - 1], fill=(0, 0, 0))

    if max(rgb.size) > MAX_SIDE:
        rgb.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
    clean = Image.new("RGB", rgb.size)      # fresh image: no EXIF/ICC/text
    clean.paste(rgb)
    return clean


def anonymize(raw_file: str, boxes, checked_by: str, confirmed: bool) -> dict:
    """
    Write the anonymized copy of a raw scan and register it. Anonymizing
    the same scan again keeps its sketch id and replaces the copy.
    """
    checked_by = (checked_by or "").strip()
    if not checked_by:
        raise ValueError("Enter your initials")
    if not confirmed:
        raise ValueError("Confirm that you checked the whole image for "
                         "names, student numbers, signatures and faces")

    source = raw_path(raw_file)
    id_map, manifest = load_id_map(), load_manifest()

    if raw_file in id_map:
        sketch_id = id_map[raw_file]
    elif SKETCH_ID.match(Path(raw_file).stem) and Path(raw_file).stem not in id_map.values():
        sketch_id = Path(raw_file).stem     # keep existing study ids
    else:
        taken = set(manifest) | set(id_map.values()) | {
            path.stem for path in STIMULI_DIR.glob("sketch_*")}
        while True:
            sketch_id = "sketch_" + "".join(secrets.choice(ID_ALPHABET) for _ in range(6))
            if sketch_id not in taken:
                break

    boxes = list(boxes or [])
    image = clean_image(source, boxes)
    STIMULI_DIR.mkdir(parents=True, exist_ok=True)
    output = STIMULI_DIR / f"{sketch_id}.png"
    image.save(output, format="PNG")

    now = datetime.now().isoformat(timespec="seconds")
    if raw_file not in id_map:
        rows = _read_csv(ID_MAP_FILE, ID_MAP_COLUMNS)
        rows.append({"raw_file": raw_file, "sketch_id": sketch_id, "created_at": now})
        _write_csv(ID_MAP_FILE, ID_MAP_COLUMNS, rows)

    manifest[sketch_id] = {
        "sketch_id": sketch_id, "sha256": file_sha256(output),
        "width": image.width, "height": image.height,
        "redactions": len(boxes), "checked_by": checked_by, "anonymized_at": now,
    }
    _write_csv(MANIFEST_FILE, MANIFEST_COLUMNS, [manifest[k] for k in sorted(manifest)])
    return manifest[sketch_id]


# ------------------------------------------------------------------
# Gate
# ------------------------------------------------------------------

def sending_problem(sketch_id: str):
    """Why this sketch must not be sent to a model, or None if it may."""
    entry = load_manifest().get(sketch_id)
    path = STIMULI_DIR / f"{sketch_id}.png"
    if entry is None:
        return f"{sketch_id} has not been anonymized"
    if not path.exists() or file_sha256(path) != entry["sha256"]:
        return f"{sketch_id} changed after it was anonymized; anonymize it again"
    return None


def unanonymized_files() -> list:
    """sketch_*.png files in stimuli/ that are not in the manifest."""
    manifest = load_manifest()
    return sorted(path.stem for path in STIMULI_DIR.glob("sketch_*.png")
                  if path.stem not in manifest)
