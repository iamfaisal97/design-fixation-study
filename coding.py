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

DEFAULT_INVENTORY = [
    {"key": "straw", "name": "Straw", "label": "1", "essential": False,
     "definition": "a drinking straw or spout protruding from the lid "
                   "for sipping"},
    {"key": "lock", "name": "Lock", "label": "2", "essential": False,
     "definition": "a latch, clip, or locking mechanism securing the lid "
                   "or spout"},
    {"key": "handle", "name": "Handle", "label": "3", "essential": False,
     "definition": "a carrying handle, loop, or strap attached to the "
                   "bottle or lid"},
    {"key": "scale", "name": "Scale", "label": "4", "essential": False,
     "definition": "volume or intake markings on the bottle body "
                   "(a graduated scale)"},
    {"key": "curve", "name": "Curve", "label": "5", "essential": False,
     "definition": "the waisted or indented grip contour of the reference "
                   "bottle body"},
    {"key": "second_cup", "name": "Second Cup", "label": "6",
     "essential": False,
     "definition": "a flip-open cap or lid that serves as a secondary cup "
                   "or cover"},
]
INVENTORY_COLUMNS = ["key", "name", "label", "definition", "essential"]
KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")


def load_inventory(path: Path = INVENTORY_FILE) -> list:
    """
    Read stimuli/reference_inventory.csv, or the six annotated features if
    it does not exist. "essential" elements (every bottle has them) are
    coded but never counted. Raises ValueError on malformed content.
    """
    if not path.exists():
        return [dict(element) for element in DEFAULT_INVENTORY]

    inventory, errors, seen = [], [], set()
    with path.open("r", encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        missing = set(INVENTORY_COLUMNS) - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path} is missing columns: {sorted(missing)}")
        for line, row in enumerate(reader, start=2):
            key = (row["key"] or "").strip()
            essential = (row["essential"] or "").strip()
            if not KEY_PATTERN.match(key) or key in seen:
                errors.append(f"line {line}: bad or duplicate key {key!r}")
            if not (row["name"] or "").strip() or not (row["definition"] or "").strip():
                errors.append(f"line {line}: name and definition are required")
            if essential not in ("0", "1"):
                errors.append(f"line {line}: essential must be 0 or 1")
            seen.add(key)
            inventory.append({
                "key": key,
                "name": row["name"].strip(),
                "label": (row["label"] or "").strip(),
                "definition": row["definition"].strip(),
                "essential": essential == "1",
            })

    if not any(not element["essential"] for element in inventory):
        errors.append("at least one element must be non-essential")
    if errors:
        raise ValueError(f"{path}: " + "; ".join(errors))
    return inventory


def features_prompt(inventory: list) -> str:
    lines = []
    for number, element in enumerate(inventory, start=1):
        label = f" (label {element['label']})" if element["label"] else ""
        essential = " [common to most water bottles]" if element["essential"] else ""
        lines.append(f"{number}. {element['key'].upper()}{label}{essential}: "
                     f"{element['definition']}.")
    schema = ",\n".join(
        f'    "{element["key"]}": {{"status": "absent|modified|copied", '
        f'"evidence": "sentence", "annotation_used": false}}'
        for element in inventory)

    return f"""You are an expert design researcher trained in coding design fixation from engineering sketches. You will be shown two images:

1. EXAMPLE DESIGN: the reference water bottle shown to the participant before ideation. Numbered labels on the image mark annotated features; the labels themselves are coding aids, not part of the design.
2. STUDENT IDEA: one design idea produced by the participant.

Design fixation is the reuse of elements of the example in a new idea. Your task is to code, element by element, which elements of the example the student idea reuses.

REFERENCE ELEMENTS:
{chr(10).join(lines)}

For each reference element, choose exactly one status:
- "copied": the element appears in the student idea in essentially the same form as in the example.
- "modified": the element appears and serves the same role, but its form has been noticeably changed (for example a different shape, size, position, or mechanism).
- "absent": the element does not appear, or the idea fulfils that role with something unrelated to the example's element.

Then list in "other_reused_elements" every other non-essential element of the example (a shape, component, or stylistic attribute) that the student idea reuses and that is NOT one of the reference elements above. Elements every water bottle needs (a container body, an opening, some form of closure) do not count on their own; a specific form of them that matches the example does. Use an empty list if there are none.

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


def features_prompt_version(inventory: list) -> str:
    text = json.dumps(inventory, sort_keys=True, ensure_ascii=False)
    return "features-v1+inv-" + hashlib.sha256(text.encode()).hexdigest()[:8]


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
# Model callers: (prompt, reference_b64, sketch_b64) -> CallResult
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


def _openai_style_content(prompt, reference_b64, sketch_b64):
    return [{"type": "text", "text": prompt}] + [
        {"type": "image_url",
         "image_url": {"url": f"data:image/png;base64,{b64}", "detail": "high"}}
        for b64 in (reference_b64, sketch_b64)]


def call_gpt4o(prompt, reference_b64, sketch_b64) -> CallResult:
    response = _openai().chat.completions.create(
        model=MODELS["gpt4o"][1], temperature=0, max_tokens=MAX_TOKENS,
        messages=[{"role": "user", "content": _openai_style_content(
            prompt, reference_b64, sketch_b64)}])
    usage = response.usage
    return CallResult(response.choices[0].message.content,
                      getattr(usage, "prompt_tokens", None),
                      getattr(usage, "completion_tokens", None))


def call_claude(prompt, reference_b64, sketch_b64) -> CallResult:
    response = _anthropic().messages.create(
        model=MODELS["claude"][1], temperature=0, max_tokens=MAX_TOKENS,
        messages=[{"role": "user", "content": [{"type": "text", "text": prompt}] + [
            {"type": "image", "source": {"type": "base64",
                                         "media_type": "image/png", "data": b64}}
            for b64 in (reference_b64, sketch_b64)]}])
    text = "".join(block.text for block in response.content
                   if getattr(block, "type", None) == "text")
    return CallResult(text, getattr(response.usage, "input_tokens", None),
                      getattr(response.usage, "output_tokens", None))


def call_grok(prompt, reference_b64, sketch_b64) -> CallResult:
    with httpx.Client(timeout=120) as client:
        response = client.post(
            "https://api.x.ai/v1/chat/completions",
            headers={"Authorization": f"Bearer {os.getenv('XAI_API_KEY')}"},
            json={"model": MODELS["grok"][1], "temperature": 0,
                  "max_tokens": MAX_TOKENS,
                  "messages": [{"role": "user", "content": _openai_style_content(
                      prompt, reference_b64, sketch_b64)}]})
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


def _call(model, prompt, validate, reference_b64, sketch_b64) -> dict:
    """One model, one prompt. API errors are retried; bad answers are not."""
    started = time.perf_counter()
    raw, result, attempt = None, None, 0
    try:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                result = CALLERS[model](prompt, reference_b64, sketch_b64)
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


def evaluate_sketch(sketch_path: Path, reference_path: Path = REFERENCE_IMAGE,
                    inventory: list | None = None) -> dict:
    """
    Code one (already anonymized) sketch with all three models and both
    prompts. The six calls run in parallel.
    """
    inventory = inventory if inventory is not None else load_inventory()
    count_prompt = features_prompt(inventory)
    reference_b64, sketch_b64 = encode_image(reference_path), encode_image(sketch_path)
    tasks = {}
    for model in MODELS:
        tasks[(model, "dimensions")] = (DIMENSIONS_PROMPT, validate_dimensions)
        tasks[(model, "features")] = (
            count_prompt, lambda data: validate_features(data, inventory))

    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        futures = {key: pool.submit(_call, key[0], prompt, validate,
                                    reference_b64, sketch_b64)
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
                            "features": features_prompt_version(inventory)},
        "inventory": inventory,
        "temperature": 0,
        "max_tokens": MAX_TOKENS,
        "models": models,
    }
