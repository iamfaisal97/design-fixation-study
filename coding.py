"""
Fixation coding of one student sketch against the reference design.

Each of the three models is asked two things, with two separate prompts:

    dimensions  The scheme of the pilot study (14 sketches): structural,
                functional and surface fixation (yes/no) and an overall
                level (none/low/moderate/high). The prompt is unchanged
                from the pilot so new results stay comparable.
    features    Feature counting (after Atilola et al. 2016):
                every element of the reference inventory is coded absent /
                modified / copied, other reused elements are listed, and the
                counts are derived here, never asked of the model.

The inventory (the features that are counted) belongs to the reference
design. For a new reference image, detect_features() asks one model to
propose the list; a researcher edits and confirms it (references.py)
before any sketch is coded against it.

This module does not touch the web layer; main.py calls evaluate_sketch().
"""

import base64
import csv
import hashlib
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import httpx


STIMULI_DIR = Path("stimuli")
REFERENCE_IMAGE = STIMULI_DIR / "example.png"
INVENTORY_FILE = STIMULI_DIR / "reference_inventory.csv"

MODELS = {
    # key: (provider, model id). Ids can be overridden in .env; the defaults
    # are the models of the pilot study.
    "gpt4o": ("OpenAI", os.getenv("MODEL_ID_GPT4O", "gpt-4o")),
    "claude": ("Anthropic",
               os.getenv("MODEL_ID_CLAUDE", "claude-sonnet-4-5-20250929")),
    "grok": ("xAI", os.getenv("MODEL_ID_GROK", "grok-4.5")),
}
API_KEY_VARS = {"gpt4o": "OPENAI_API_KEY", "claude": "ANTHROPIC_API_KEY",
                "grok": "XAI_API_KEY"}

MAX_TOKENS = int(os.getenv("MAX_TOKENS", "2000"))
MAX_ATTEMPTS = int(os.getenv("MAX_ATTEMPTS", "3"))

DIMENSIONS = ["structural_fixation", "functional_fixation", "surface_fixation"]
LEVELS = ["none", "low", "moderate", "high"]
STATUSES = ["absent", "modified", "copied"]
# Types of fixed features (NordDesign 2026: "shapes, components, or
# stylistic attributes").
CATEGORIES = ["component", "shape", "style"]

# Open question for the research team: does a redesigned ("modified") element count as
# a fixed feature? Both counts are always stored; this picks the headline.
COUNT_MODIFIED_AS_FIXED = True


# ------------------------------------------------------------------
# Prompts
# ------------------------------------------------------------------

# Verbatim from the pilot study. Do not edit: changing it breaks
# comparability with results/results.json.
DIMENSIONS_PROMPT = """You are an expert design researcher trained in coding design fixation from engineering sketches. You will be shown two images:

1. EXAMPLE DESIGN — the reference design shown to the participant before they began sketching.
2. STUDENT SKETCH — the participant's own design attempt.

Your task: determine whether the student's sketch shows evidence of design fixation — meaning features carried over from the example design rather than independently generated.

Code the sketch on these four dimensions:

1. STRUCTURAL FIXATION — Does the sketch replicate the physical form, shape, layout, or structural arrangement of the example? (yes/no)
2. FUNCTIONAL FIXATION — Does the sketch replicate the same functional mechanism or working principle as the example? (yes/no)
3. SURFACE FIXATION — Does the sketch copy superficial visual features (proportions, orientation, styling) without deeper structural/functional similarity? (yes/no)
4. OVERALL FIXATION LEVEL — Based on the above, rate the overall fixation level. (none / low / moderate / high)

INSTRUCTIONS:
- Compare ONLY the student sketch against the example design.
- Base your judgment on visual evidence in the sketches, not assumptions.
- Give a one-sentence justification for each dimension.

Respond in EXACTLY this JSON format and nothing else:
{
  "structural_fixation": {"present": true, "justification": "sentence"},
  "functional_fixation": {"present": true, "justification": "sentence"},
  "surface_fixation": {"present": true, "justification": "sentence"},
  "overall_fixation": {"level": "none|low|moderate|high", "justification": "sentence"}
}"""
DIMENSIONS_PROMPT_VERSION = "dimensions-v1"


# ------------------------------------------------------------------
# Reference inventory (the features that are counted)
# ------------------------------------------------------------------

# Categories of the six annotated features are a proposal for the research
# team to confirm; they only affect the "types of fixed features" table.
DEFAULT_PRODUCT = "water bottle"
DEFAULT_INVENTORY = [
    {"key": "straw", "name": "Straw", "label": "1", "essential": False,
     "category": "component",
     "definition": "a drinking straw or spout protruding from the lid "
                   "for sipping"},
    {"key": "lock", "category": "component", "name": "Lock", "label": "2", "essential": False,
     "definition": "a latch, clip, or locking mechanism securing the lid "
                   "or spout"},
    {"key": "handle", "category": "component", "name": "Handle", "label": "3", "essential": False,
     "definition": "a carrying handle, loop, or strap attached to the "
                   "bottle or lid"},
    {"key": "scale", "category": "style", "name": "Scale", "label": "4", "essential": False,
     "definition": "volume or intake markings on the bottle body "
                   "(a graduated scale)"},
    {"key": "curve", "category": "shape", "name": "Curve", "label": "5", "essential": False,
     "definition": "the waisted or indented grip contour of the reference "
                   "bottle body"},
    {"key": "second_cup", "category": "component", "name": "Second Cup",
     "label": "6", "essential": False,
     "definition": "a flip-open cap or lid that serves as a secondary cup "
                   "or cover"},
]
INVENTORY_COLUMNS = ["key", "name", "label", "definition", "essential"]
KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
MAX_FEATURES = 30


def make_key(name: str, taken=()) -> str:
    """snake_case key for a feature name, unique among taken."""
    base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "feature"
    if not base[0].isalpha():
        base = "f_" + base
    key, number = base[:40], 2
    while key in taken:
        key, number = f"{base[:36]}_{number}", number + 1
    return key


def validate_inventory(inventory) -> list:
    """
    Normalised copy of an inventory (list of dicts with key, name, label,
    definition, essential, category). Raises ValueError listing every
    problem. "essential" elements (every product of the kind has them) are
    coded but never counted.
    """
    if not isinstance(inventory, list) or not inventory:
        raise ValueError("the feature list is empty")
    if len(inventory) > MAX_FEATURES:
        raise ValueError(f"at most {MAX_FEATURES} features")
    clean, errors, seen = [], [], set()
    for number, element in enumerate(inventory, start=1):
        if not isinstance(element, dict):
            errors.append(f"feature {number} is not an object")
            continue
        name = str(element.get("name") or "").strip()
        key = str(element.get("key") or "").strip() or make_key(name, seen)
        definition = str(element.get("definition") or "").strip()
        category = str(element.get("category") or "").strip().lower()
        essential = element.get("essential", False)
        if isinstance(essential, str):
            essential = essential.strip().lower() in ("1", "true", "yes")
        if not KEY_PATTERN.match(key) or key in seen:
            errors.append(f"feature {number}: bad or duplicate key {key!r}")
        if not name or not definition:
            errors.append(f"feature {number}: name and definition are required")
        if category and category not in CATEGORIES:
            errors.append(f"feature {number}: category must be one of {CATEGORIES}")
        seen.add(key)
        clean.append({"key": key, "name": name,
                      "label": str(element.get("label") or "").strip(),
                      "definition": definition.rstrip("."),
                      "essential": bool(essential), "category": category})
    if not errors and not any(not element["essential"] for element in clean):
        errors.append("at least one feature must be non-essential (counted)")
    if errors:
        raise ValueError("; ".join(errors))
    return clean


def load_inventory(path: Path = INVENTORY_FILE) -> list:
    """
    Inventory of the built-in reference: stimuli/reference_inventory.csv,
    or the six annotated features if it does not exist. The CSV may have
    an optional "category" column. Raises ValueError on malformed content.
    """
    if not path.exists():
        return [dict(element) for element in DEFAULT_INVENTORY]

    with path.open("r", encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        missing = set(INVENTORY_COLUMNS) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path} is missing columns: {sorted(missing)}")
        rows = list(reader)
    bad = [line for line, row in enumerate(rows, start=2)
           if (row["essential"] or "").strip() not in ("0", "1")]
    if bad:
        raise ValueError(f"{path}: essential must be 0 or 1 (lines {bad})")
    try:
        return validate_inventory([{**row, "essential": row["essential"].strip() == "1"}
                                   for row in rows])
    except ValueError as error:
        raise ValueError(f"{path}: {error}")


def features_prompt(inventory: list, product: str = DEFAULT_PRODUCT) -> str:
    lines = []
    for number, element in enumerate(inventory, start=1):
        label = f" (label {element['label']})" if element["label"] else ""
        essential = f" [essential: every {product} has this]" if element["essential"] else ""
        lines.append(f"{number}. {element['key'].upper()}{label}{essential}: "
                     f"{element['definition']}.")
    schema = ",\n".join(
        f'    "{element["key"]}": {{"status": "absent|modified|copied", '
        f'"evidence": "sentence", "annotation_used": false}}'
        for element in inventory)

    return f"""You are an expert design researcher trained in coding design fixation from engineering sketches. You will be shown two images:

1. EXAMPLE DESIGN: the reference {product} shown to the participant before ideation. Any numbered labels, arrows or captions on the image mark features; they are coding aids, not part of the design.
2. STUDENT IDEA: one design idea produced by the participant.

Design fixation is the reuse of elements of the example in a new idea. Your task is to code, element by element, which elements of the example the student idea reuses.

REFERENCE ELEMENTS:
{chr(10).join(lines)}

For each reference element, choose exactly one status:
- "copied": the element appears in the student idea in essentially the same form as in the example.
- "modified": the element appears and serves the same role, but its form has been noticeably changed (for example a different shape, size, position, or mechanism).
- "absent": the element does not appear, or the idea fulfils that role with something unrelated to the example's element.

Then list in "other_reused_elements" every other non-essential element of the example (a shape, component, or stylistic attribute) that the student idea reuses and that is NOT one of the reference elements above. Elements that every {product} needs do not count on their own; a specific form of them that matches the example does. Use an empty list if there are none.

INSTRUCTIONS:
- Compare ONLY the student idea against the example design.
- Base each decision on the visible drawing and its handwritten annotations, not on assumptions. Set "annotation_used" to true when your decision relies on handwritten notes.
- Give one sentence of evidence per element that says where in the sketch the element appears, or why it is absent.
- Do not count or score anything; only code each element.

Respond in EXACTLY this JSON format and nothing else:
{{
  "elements": {{
{schema}
  }},
  "other_reused_elements": [
    {{"element": "short name", "category": "shape|component|style", "status": "modified|copied", "evidence": "sentence"}}
  ]
}}"""


def features_prompt_version(inventory: list, product: str = DEFAULT_PRODUCT) -> str:
    """Changes whenever the coding task changes (prompt text, i.e. product,
    features, labels, definitions). Feature categories are not part of the
    prompt, so editing them keeps earlier results comparable."""
    text = features_prompt(inventory, product)
    return "features-v2+" + hashlib.sha256(text.encode()).hexdigest()[:8]


DETECT_PROMPT = """You are an expert design researcher preparing a design-fixation study. The image shows the EXAMPLE DESIGN that participants will see before they sketch their own ideas. Each participant sketch will later be checked for which features of this example it reuses.

List the features of the example that a participant could reuse:
- Every distinctive feature, of three types: "component" (a part or mechanism), "shape" (the overall form or a characteristic contour), "style" (markings, surface treatment, colour scheme, pattern).
- Also the basic elements that every product of this kind needs (for a water bottle: the container body, an opening, a closure). Mark those "essential": true; they are coded but not counted as fixation.
- If the image has numbered labels, arrows or captions marking features, include every marked feature, use its caption as the name and its number as "label", in label order, before any other features.
- Only features that are visible in the image. Do not invent features and do not list a feature twice.
- One-sentence definitions, specific enough that a coder can decide whether a sketch contains the feature.

Respond in EXACTLY this JSON format and nothing else:
{
  "product": "short name of the product type, e.g. water bottle",
  "features": [
    {"name": "Short name", "label": "number on the image, or empty", "category": "component|shape|style", "essential": false, "definition": "sentence"}
  ]
}"""
DETECT_PROMPT_VERSION = "detect-v1"


def validate_detection(data: dict) -> None:
    if not str(data.get("product") or "").strip():
        raise ValueError("response is missing 'product'")
    features = data.get("features")
    if not isinstance(features, list) or not features:
        raise ValueError("response has no 'features'")
    validate_inventory([{k: v for k, v in f.items() if k != "key"} if isinstance(f, dict) else f
                        for f in features])


# ------------------------------------------------------------------
# Parsing and validation (ValueError on a malformed answer)
# ------------------------------------------------------------------

def parse_json(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        lines = text.split("\n")[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines)
    match = re.search(r"\{.*\}", text, re.DOTALL)
    return json.loads(match.group(0) if match else text)


def validate_dimensions(data: dict) -> None:
    for key in DIMENSIONS:
        if not isinstance(data.get(key), dict) or not isinstance(
                data[key].get("present"), bool):
            raise ValueError(f"'{key}.present' must be true or false")
    overall = data.get("overall_fixation")
    if not isinstance(overall, dict) or overall.get("level") not in LEVELS:
        raise ValueError(f"'overall_fixation.level' must be one of {LEVELS}")


def validate_features(data: dict, inventory: list) -> None:
    elements = data.get("elements")
    if not isinstance(elements, dict):
        raise ValueError("response is missing the 'elements' object")
    for element in inventory:
        code = elements.get(element["key"])
        if not isinstance(code, dict) or code.get("status") not in STATUSES:
            raise ValueError(
                f"element '{element['key']}': status must be one of {STATUSES}")
    others = data.get("other_reused_elements")
    if not isinstance(others, list):
        raise ValueError("response is missing 'other_reused_elements'")
    for index, item in enumerate(others):
        if (not isinstance(item, dict) or not str(item.get("element", "")).strip()
                or item.get("status") not in ("modified", "copied")):
            raise ValueError(f"other_reused_elements[{index}] is malformed")


def feature_counts(data: dict, inventory: list,
                   count_modified: bool = COUNT_MODIFIED_AS_FIXED) -> dict:
    """
    Counts for one coded sketch (essential elements are never counted):
        reused          reference features reused, out of n_counted
        reused_pct      reused / n_counted x 100
        total_fixed     reused + other reused elements; the sketch counts
                        as fixated when this is >= 1 (Fixation Score)
        strict_*        the same with copied elements only
    """
    counted = [e for e in inventory if not e["essential"]]
    statuses = [data["elements"][e["key"]]["status"] for e in counted]
    others = [item["status"] for item in data["other_reused_elements"]]
    copied, modified = statuses.count("copied"), statuses.count("modified")
    other_copied, other_modified = others.count("copied"), others.count("modified")
    reused = copied + (modified if count_modified else 0)
    return {
        "n_counted": len(counted),
        "copied": copied,
        "modified": modified,
        "other_copied": other_copied,
        "other_modified": other_modified,
        "reused": reused,
        "reused_pct": 100.0 * reused / len(counted),
        "total_fixed": reused + other_copied
                       + (other_modified if count_modified else 0),
        "strict_reused": copied,
        "strict_total_fixed": copied + other_copied,
        "count_modified": count_modified,
    }


# ------------------------------------------------------------------
# Model callers: (prompt, images) -> CallResult; images are base64 PNGs
# ------------------------------------------------------------------

@dataclass
class CallResult:
    text: str
    input_tokens: int | None = None
    output_tokens: int | None = None


@cache
def _openai():
    from openai import OpenAI
    return OpenAI(api_key=os.getenv("OPENAI_API_KEY"))


@cache
def _anthropic():
    import anthropic
    return anthropic.Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))


def _openai_style_content(prompt, images):
    return [{"type": "text", "text": prompt}] + [
        {"type": "image_url",
         "image_url": {"url": f"data:image/png;base64,{b64}", "detail": "high"}}
        for b64 in images]


def call_gpt4o(prompt, images) -> CallResult:
    response = _openai().chat.completions.create(
        model=MODELS["gpt4o"][1], temperature=0, max_tokens=MAX_TOKENS,
        messages=[{"role": "user", "content": _openai_style_content(prompt, images)}])
    usage = response.usage
    return CallResult(response.choices[0].message.content,
                      getattr(usage, "prompt_tokens", None),
                      getattr(usage, "completion_tokens", None))


def call_claude(prompt, images) -> CallResult:
    response = _anthropic().messages.create(
        model=MODELS["claude"][1], temperature=0, max_tokens=MAX_TOKENS,
        messages=[{"role": "user", "content": [{"type": "text", "text": prompt}] + [
            {"type": "image", "source": {"type": "base64",
                                         "media_type": "image/png", "data": b64}}
            for b64 in images]}])
    text = "".join(block.text for block in response.content
                   if getattr(block, "type", None) == "text")
    return CallResult(text, getattr(response.usage, "input_tokens", None),
                      getattr(response.usage, "output_tokens", None))


def call_grok(prompt, images) -> CallResult:
    with httpx.Client(timeout=120) as client:
        response = client.post(
            "https://api.x.ai/v1/chat/completions",
            headers={"Authorization": f"Bearer {os.getenv('XAI_API_KEY')}"},
            json={"model": MODELS["grok"][1], "temperature": 0,
                  "max_tokens": MAX_TOKENS,
                  "messages": [{"role": "user", "content": _openai_style_content(
                      prompt, images)}]})
        response.raise_for_status()
        data = response.json()
    usage = data.get("usage") or {}
    return CallResult(data["choices"][0]["message"]["content"],
                      usage.get("prompt_tokens"), usage.get("completion_tokens"))


CALLERS = {"gpt4o": call_gpt4o, "claude": call_claude, "grok": call_grok}


def api_keys_present() -> dict:
    return {model: bool(os.getenv(var)) for model, var in API_KEY_VARS.items()}


# ------------------------------------------------------------------
# Evaluation of one sketch
# ------------------------------------------------------------------

def encode_image(path: Path) -> str:
    return base64.b64encode(Path(path).read_bytes()).decode()


def _call(model, prompt, validate, images) -> dict:
    """One model, one prompt. API errors are retried; bad answers are not."""
    started = time.perf_counter()
    raw, result, attempt = None, None, 0
    try:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                result = CALLERS[model](prompt, images)
                break
            except Exception:
                if attempt == MAX_ATTEMPTS:
                    raise
                time.sleep(2 ** attempt)
        raw = result.text
        data = parse_json(raw)
        validate(data)
        entry = {"status": "success", "data": data}
    except Exception as error:
        entry = {"status": "error", "error": str(error) or type(error).__name__}
    entry.update({
        "raw": raw,
        "attempts": attempt,
        "latency_s": round(time.perf_counter() - started, 3),
        "input_tokens": result.input_tokens if result else None,
        "output_tokens": result.output_tokens if result else None,
    })
    return entry


def detect_features(image_path: Path, model: str) -> dict:
    """Ask one model to propose the feature list of a reference image."""
    if model not in MODELS:
        raise ValueError(f"unknown model {model!r}")
    answer = _call(model, DETECT_PROMPT, validate_detection, [encode_image(image_path)])
    if answer["status"] == "success":
        data = answer["data"]
        answer["product"] = str(data["product"]).strip()
        answer["inventory"] = validate_inventory(
            [{k: v for k, v in f.items() if k != "key"} for f in data["features"]])
    answer.update({"model": model, "model_id": MODELS[model][1],
                   "prompt_version": DETECT_PROMPT_VERSION})
    return answer


def evaluate_sketch(sketch_path: Path, reference_path: Path = REFERENCE_IMAGE,
                    inventory: list | None = None,
                    product: str = DEFAULT_PRODUCT) -> dict:
    """
    Code one (already anonymized) sketch with all three models and both
    prompts. The six calls run in parallel.
    """
    inventory = inventory if inventory is not None else load_inventory()
    count_prompt = features_prompt(inventory, product)
    images = [encode_image(reference_path), encode_image(sketch_path)]
    tasks = {}
    for model in MODELS:
        tasks[(model, "dimensions")] = (DIMENSIONS_PROMPT, validate_dimensions)
        tasks[(model, "features")] = (
            count_prompt, lambda data: validate_features(data, inventory))

    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        futures = {key: pool.submit(_call, key[0], prompt, validate, images)
                   for key, (prompt, validate) in tasks.items()}
        answers = {key: future.result() for key, future in futures.items()}

    models = {}
    for model, (provider, model_id) in MODELS.items():
        features = answers[(model, "features")]
        if features["status"] == "success":
            features["counts"] = feature_counts(features["data"], inventory)
        models[model] = {"provider": provider, "model_id": model_id,
                         "dimensions": answers[(model, "dimensions")],
                         "features": features}

    return {
        "prompt_versions": {"dimensions": DIMENSIONS_PROMPT_VERSION,
                            "features": features_prompt_version(inventory, product)},
        "product": product,
        "inventory": inventory,
        "temperature": 0,
        "max_tokens": MAX_TOKENS,
        "models": models,
    }
