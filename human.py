"""
Human ratings: the codes of the human rater(s), compared with the models.

A rater codes each sketch the same way the models do: every feature of the
reference absent / modified / copied, how many other elements of the
example the sketch reuses (by type), and optionally the pilot-study
dimensions. A rater who only has a total can give fixation_count instead
of the feature codes (how many counted reference features the sketch
reuses); such a rating is compared on the count only. Ratings come from a CSV (template from the tool, one row per
sketch and rater) or from the entry form on the page.

Ratings are stored per reference and feature-list version in
results/human_ratings.json (gitignored). Importing a rater's codes for a
sketch again replaces the earlier ones.
"""

import csv
import io
import json
import threading
from datetime import datetime
from pathlib import Path

import coding

RATINGS_FILE = Path("results") / "human_ratings.json"
_lock = threading.Lock()

OTHER_COLUMNS = [f"other_{category}" for category in coding.CATEGORIES]
DIMENSION_COLUMNS = coding.DIMENSIONS + ["overall_fixation"]
YES, NO = ("yes", "1", "true", "y"), ("no", "0", "false", "n")


def template_columns(inventory: list) -> list:
    return (["sketch_id", "rater", "fixation_count"] + [e["key"] for e in inventory] + OTHER_COLUMNS
            + DIMENSION_COLUMNS + ["notes"])


def template_csv(inventory: list, sketch_ids: list) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(template_columns(inventory))
    for sketch_id in sketch_ids:
        writer.writerow([sketch_id] + [""] * (len(template_columns(inventory)) - 1))
    return buffer.getvalue()


def load_all() -> list:
    return json.loads(RATINGS_FILE.read_text()) if RATINGS_FILE.exists() else []


def for_reference(reference: dict) -> list:
    """Ratings made with the current feature list of this reference."""
    version = coding.features_prompt_version(reference["inventory"], reference["product"])
    return [r for r in load_all()
            if r["reference_id"] == reference["id"] and r["features_version"] == version]


def has_features(record: dict, inventory: list) -> bool:
    """True when the rater coded every counted feature (not a count-only rating)."""
    return all(e["key"] in record["features"] for e in inventory if not e["essential"])


def parse_record(row: dict, inventory: list, source: str) -> dict:
    """One rating from a CSV row or form (strings). Raises ValueError."""
    def cell(key):
        return str(row.get(key) or "").strip()

    sketch_id, rater = cell("sketch_id"), cell("rater")
    errors = []
    if not sketch_id:
        errors.append("sketch_id is empty")
    if not rater:
        errors.append("rater is empty")

    n_counted = sum(not e["essential"] for e in inventory)
    fixation_count = None
    raw_count = cell("fixation_count")
    if raw_count:
        if not raw_count.isdigit() or int(raw_count) > n_counted:
            errors.append(f"fixation_count must be a whole number from 0 to {n_counted}")
        else:
            fixation_count = int(raw_count)
    count_only = fixation_count is not None and not any(cell(e["key"]) for e in inventory)

    features = {}
    for element in inventory:
        value = cell(element["key"]).lower()
        if value in coding.STATUSES:
            features[element["key"]] = value
        elif value or not (element["essential"] or count_only):
            errors.append(f"{element['key']} must be absent, modified or copied"
                          + ("" if raw_count else " (or give only fixation_count)"))

    other = {}
    for column in OTHER_COLUMNS:
        value = cell(column) or "0"
        if not value.isdigit():
            errors.append(f"{column} must be a whole number")
        else:
            other[column.removeprefix("other_")] = int(value)

    dimensions = {}
    for column in coding.DIMENSIONS:
        value = cell(column).lower()
        if value in YES:
            dimensions[column] = True
        elif value in NO:
            dimensions[column] = False
        elif value:
            errors.append(f"{column} must be yes or no")
    level = cell("overall_fixation").lower()
    if level in coding.LEVELS:
        dimensions["overall_fixation"] = level
    elif level:
        errors.append(f"overall_fixation must be one of {coding.LEVELS}")

    if errors:
        raise ValueError(f"{sketch_id or '?'} / {rater or '?'}: " + "; ".join(errors))
    return {"sketch_id": sketch_id, "rater": rater, "fixation_count": fixation_count,
            "features": features,
            "other": other, "dimensions": dimensions, "notes": cell("notes"),
            "source": source}


def save(records: list, reference: dict, known_sketches) -> int:
    """Store validated records for the reference; returns how many."""
    unknown = sorted({r["sketch_id"] for r in records} - set(known_sketches))
    if unknown:
        raise ValueError(f"Unknown sketch id(s): {', '.join(unknown[:5])}"
                         f"{' …' if len(unknown) > 5 else ''}")
    version = coding.features_prompt_version(reference["inventory"], reference["product"])
    now = datetime.now().isoformat(timespec="seconds")
    with _lock:
        stored = load_all()
        replaced = {(reference["id"], r["rater"], r["sketch_id"]) for r in records}
        stored = [r for r in stored
                  if (r["reference_id"], r["rater"], r["sketch_id"]) not in replaced]
        stored += [{**r, "reference_id": reference["id"], "features_version": version,
                    "saved_at": now} for r in records]
        RATINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        temporary = RATINGS_FILE.with_suffix(".tmp")
        temporary.write_text(json.dumps(stored, indent=2, ensure_ascii=False))
        temporary.replace(RATINGS_FILE)
    return len(records)


def import_csv(text: str, filename: str, reference: dict, known_sketches) -> int:
    """Import every filled-in row of a ratings CSV (all or nothing)."""
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    columns = set(reader.fieldnames or [])
    feature_columns = {e["key"] for e in reference["inventory"] if not e["essential"]}
    missing = {"sketch_id", "rater"} - columns
    if "fixation_count" not in columns:
        missing |= feature_columns - columns
    if missing:
        raise ValueError(f"The CSV is missing columns: {', '.join(sorted(missing))}. "
                         "Download the template for the current reference.")
    records, errors, seen = [], [], set()
    for line, row in enumerate(reader, start=2):
        filled = [k for k, v in row.items()
                  if k not in ("sketch_id", "rater", "notes") and str(v or "").strip()]
        if not filled:
            continue                                  # template row left empty
        try:
            record = parse_record(row, reference["inventory"], filename)
        except ValueError as error:
            errors.append(f"line {line}: {error}")
            continue
        if (record["rater"], record["sketch_id"]) in seen:
            errors.append(f"line {line}: {record['sketch_id']} rated twice by {record['rater']}")
        seen.add((record["rater"], record["sketch_id"]))
        records.append(record)
    if errors:
        raise ValueError("Nothing imported. " + " | ".join(errors[:6])
                         + (f" | and {len(errors) - 6} more" if len(errors) > 6 else ""))
    if not records:
        raise ValueError("The CSV has no filled-in rows")
    return save(records, reference, known_sketches)


def counts(record: dict, inventory: list,
           count_modified: bool = coding.COUNT_MODIFIED_AS_FIXED) -> dict:
    """The same counts the models get (coding.feature_counts). A count-only
    rating has its fixation_count as the number of features reused."""
    counted = [e for e in inventory if not e["essential"]]
    other = sum(record["other"].values())
    if not has_features(record, inventory):
        reused = record["fixation_count"]
        return {"n_counted": len(counted), "copied": None, "modified": None,
                "reused": reused, "reused_pct": 100.0 * reused / len(counted),
                "other": other, "total_fixed": reused + other,
                "strict_reused": None, "count_modified": count_modified}
    statuses = [record["features"][e["key"]] for e in counted]
    copied, modified = statuses.count("copied"), statuses.count("modified")
    reused = copied + (modified if count_modified else 0)
    return {"n_counted": len(counted), "copied": copied, "modified": modified,
            "reused": reused, "reused_pct": 100.0 * reused / len(counted),
            "other": other, "total_fixed": reused + other,
            "strict_reused": copied, "count_modified": count_modified}
