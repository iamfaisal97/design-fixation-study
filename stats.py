"""
Study-level agreement shown at the bottom of the page (paper, Fig. 1).

Uses the latest successful evaluation of every sketch:

    dimensions  Fleiss' kappa across the three models for structural,
                functional and surface fixation and the overall level
                (nominal), with a sketch-level bootstrap CI, unanimous
                agreement and per-model prevalence (as in the paper).
    features    Fleiss' kappa and Krippendorff's alpha (ordinal) on the
                element codes, Krippendorff's alpha (interval) on the
                number of reused features per sketch, per-element kappa,
                and per model: mean features reused and the Fixation Score
                (percentage of sketches with at least one fixed feature).
    human       each model against each human rater (Cohen's kappa on the
                feature codes, on fixated yes/no and on the dimensions;
                Krippendorff's alpha on the counts) and Fleiss' kappa of all
                four (three models + rater).
    types       per tool (model or rater): fixed features by type
                (component / shape / style) and how often each feature
                was coded fixed.
"""

import math

import numpy as np

from coding import (CATEGORIES, COUNT_MODIFIED_AS_FIXED, DIMENSIONS, LEVELS, MODELS,
                    STATUSES)

BOOTSTRAP_ITERATIONS = 2000
BOOTSTRAP_SEED = 42
# Below this many sketches the page shows no study-level statistics:
# agreement over one or two sketches is not interpretable.
MIN_SKETCHES = 3


def _finite(value):
    return float(value) if value is not None and math.isfinite(value) else None


def krippendorff_alpha(ratings, level="nominal"):
    """
    Krippendorff's alpha for an items x raters array (NaN = missing).

    level: "nominal", "ordinal" or "interval". Items with fewer than two
    ratings are ignored. Returns None when alpha is undefined (e.g. every
    rating identical).
    """
    data = np.asarray(ratings, dtype=float)
    if data.ndim != 2:
        raise ValueError("ratings must be items x raters")

    values = np.unique(data[~np.isnan(data)])
    if values.size < 2:
        return None
    index = {value: i for i, value in enumerate(values)}
    n_values = values.size

    # Coincidence matrix.
    coincidence = np.zeros((n_values, n_values))
    for row in data:
        present = row[~np.isnan(row)]
        m = present.size
        if m < 2:
            continue
        counts = np.zeros(n_values)
        for value in present:
            counts[index[value]] += 1
        pairs = np.outer(counts, counts) - np.diag(counts)
        coincidence += pairs / (m - 1)

    marginals = coincidence.sum(axis=1)
    n = marginals.sum()
    if n <= 1:
        return None

    if level == "nominal":
        delta = 1.0 - np.eye(n_values)
    elif level == "interval":
        delta = (values[:, None] - values[None, :]) ** 2
    elif level == "ordinal":
        delta = np.zeros((n_values, n_values))
        for c in range(n_values):
            for k in range(n_values):
                low, high = min(c, k), max(c, k)
                between = marginals[low:high + 1].sum()
                delta[c, k] = (between - (marginals[c] + marginals[k]) / 2) ** 2
    else:
        raise ValueError(f"Unknown level {level!r}")

    observed = (coincidence * delta).sum()
    expected = (np.outer(marginals, marginals) * delta).sum()
    if expected == 0:
        return None

    return _finite(1.0 - (n - 1) * observed / expected)


def fleiss_kappa(ratings, n_categories):
    """Fleiss' kappa for an items x raters array of category indices.
    Returns None when undefined (no items, or every rating identical)."""
    ratings = np.asarray(ratings, dtype=int)
    if ratings.ndim != 2 or ratings.shape[0] == 0 or ratings.shape[1] < 2:
        return None
    n_raters = ratings.shape[1]
    counts = np.stack([(ratings == c).sum(axis=1) for c in range(n_categories)], axis=1)
    per_item = ((counts ** 2).sum(axis=1) - n_raters) / (n_raters * (n_raters - 1))
    proportions = counts.sum(axis=0) / counts.sum()
    expected = float((proportions ** 2).sum())
    if math.isclose(expected, 1.0):
        return None
    return (float(per_item.mean()) - expected) / (1 - expected)


def cohen_kappa(ratings, n_categories):
    """Cohen's kappa for an items x 2 array of category indices.
    Returns None when undefined."""
    ratings = np.asarray(ratings, dtype=int)
    if ratings.ndim != 2 or ratings.shape[0] == 0 or ratings.shape[1] != 2:
        return None
    table = np.zeros((n_categories, n_categories))
    for a, b in ratings:
        table[a, b] += 1
    total = table.sum()
    observed = np.trace(table) / total
    expected = float((table.sum(axis=1) * table.sum(axis=0)).sum()) / total ** 2
    if math.isclose(expected, 1.0):
        return None
    return float((observed - expected) / (1 - expected))


def bootstrap_ci(groups, statistic):
    """95% percentile CI resampling sketches. groups is a list with one
    rows-array per sketch; statistic takes the stacked rows."""
    if len(groups) < 3:
        return None
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    values = []
    for _ in range(BOOTSTRAP_ITERATIONS):
        picked = rng.integers(0, len(groups), len(groups))
        value = statistic(np.concatenate([groups[i] for i in picked]))
        if value is not None:
            values.append(value)
    if len(values) < BOOTSTRAP_ITERATIONS / 2:
        return None
    return [float(np.percentile(values, 2.5)), float(np.percentile(values, 97.5))]


def landis_koch(value):
    if value is None:
        return "undefined"
    for limit, label in [(0, "poor"), (0.2, "slight"), (0.4, "fair"),
                         (0.6, "moderate"), (0.8, "substantial")]:
        if value <= limit:
            return label
    return "almost perfect"


def _kappa_summary(rows, n_categories):
    """rows: one items x models array per sketch."""
    stacked = np.concatenate(rows) if rows else np.zeros((0, len(MODELS)), int)
    kappa = fleiss_kappa(stacked, n_categories)
    return {
        "kappa": kappa,
        "interpretation": landis_koch(kappa),
        "ci95": bootstrap_ci(rows, lambda data: fleiss_kappa(data, n_categories)),
        "unanimous_pct": 100.0 * float(np.mean([len(set(r)) == 1 for r in stacked]))
                         if len(stacked) else None,
    }


def dimension_agreement(evaluations):
    models = list(MODELS)
    complete = [e for e in evaluations
                if all(e["models"][m]["dimensions"]["status"] == "success" for m in models)]

    def code(evaluation, model, key):
        data = evaluation["models"][model]["dimensions"]["data"]
        if key == "overall_fixation":
            return LEVELS.index(data[key]["level"])
        return int(data[key]["present"])

    result = {"n_sketches": len(complete), "items": {}}
    for key in DIMENSIONS + ["overall_fixation"]:
        rows = [np.array([[code(e, m, key) for m in models]]) for e in complete]
        summary = _kappa_summary(rows, len(LEVELS) if key == "overall_fixation" else 2)
        if key != "overall_fixation":
            summary["prevalence_pct"] = {
                m: 100.0 * sum(code(e, m, key) for e in complete) / len(complete)
                if complete else None for m in models}
        result["items"][key] = summary
    return result


def feature_agreement(evaluations, inventory):
    models = list(MODELS)
    counted = [e["key"] for e in inventory if not e["essential"]]
    complete = [e for e in evaluations
                if all(e["models"][m]["features"]["status"] == "success" for m in models)]

    def codes(evaluation, key):
        return [STATUSES.index(evaluation["models"][m]["features"]["data"]
                               ["elements"][key]["status"]) for m in models]

    per_sketch = [np.array([codes(e, key) for key in counted]) for e in complete]
    stacked = np.concatenate(per_sketch) if per_sketch else np.zeros((0, len(models)), int)
    counts = np.array([[e["models"][m]["features"]["counts"]["reused"] for m in models]
                       for e in complete], dtype=float)

    per_model = {}
    for index, model in enumerate(models):
        summaries = [e["models"][model]["features"]["counts"] for e in complete]
        per_model[model] = {
            "mean_reused": float(np.mean([s["reused"] for s in summaries])) if summaries else None,
            "mean_total_fixed": float(np.mean([s["total_fixed"] for s in summaries])) if summaries else None,
            "fixation_score_pct": 100.0 * float(np.mean([s["total_fixed"] >= 1 for s in summaries]))
                                  if summaries else None,
        }

    return {
        "n_sketches": len(complete),
        "n_elements": len(counted),
        "elements": {
            **_kappa_summary(per_sketch, len(STATUSES)),
            "alpha_ordinal": krippendorff_alpha(stacked, "ordinal") if len(stacked) else None,
        },
        "count_alpha_interval": krippendorff_alpha(counts, "interval") if len(counts) else None,
        "per_element_kappa": {
            key: fleiss_kappa(np.array([codes(e, key) for e in complete]), len(STATUSES))
            if complete else None for key in counted},
        "per_model": per_model,
    }


def _is_fixed(status):
    return status == "copied" or (status == "modified" and COUNT_MODIFIED_AS_FIXED)


def _model_features(evaluation, model):
    answer = evaluation["models"][model]["features"]
    return answer["data"] if answer["status"] == "success" else None


def _coded(record, counted):
    """The rater gave every feature code (not only a fixation count)."""
    return all(k in record["features"] for k in counted)


def _pair_summary(rows, n_categories):
    """rows: one items x 2 array per sketch (human, model)."""
    stacked = np.concatenate(rows) if rows else np.zeros((0, 2), int)
    kappa = cohen_kappa(stacked, n_categories)
    return {"kappa": kappa, "interpretation": landis_koch(kappa),
            "ci95": bootstrap_ci(rows, lambda data: cohen_kappa(data, n_categories)),
            "agree_pct": 100.0 * float(np.mean(stacked[:, 0] == stacked[:, 1]))
                         if len(stacked) else None,
            "n": int(len(stacked))}


def human_agreement(evaluations, ratings, inventory, human_counts):
    """
    evaluations: latest comparable evaluation per sketch.
    ratings: human records for the same reference and feature list.
    human_counts(record) -> counts dict (human.counts).
    """
    by_sketch = {e["sketch_id"]: e for e in evaluations}
    counted = [e["key"] for e in inventory if not e["essential"]]
    report = {}
    for rater in sorted({r["rater"] for r in ratings}):
        records = [r for r in ratings if r["rater"] == rater and r["sketch_id"] in by_sketch]
        human_summary = [human_counts(r) for r in records]
        result = {
            "n_rated": sum(r["rater"] == rater for r in ratings),
            "n_sketches": len(records),
            "human": {
                "mean_reused": float(np.mean([c["reused"] for c in human_summary])) if records else None,
                "mean_total_fixed": float(np.mean([c["total_fixed"] for c in human_summary])) if records else None,
                "fixation_score_pct": 100.0 * float(np.mean([c["total_fixed"] >= 1 for c in human_summary]))
                                      if records else None},
            "models": {},
        }
        for model in MODELS:
            feature_rows, fixated, count_pairs, dims = [], [], [], {k: [] for k in DIMENSIONS + ["overall_fixation"]}
            for record, h_counts in zip(records, human_summary):
                evaluation = by_sketch[record["sketch_id"]]
                data = _model_features(evaluation, model)
                if data is not None:
                    if _coded(record, counted):
                        feature_rows.append(np.array([[STATUSES.index(record["features"][k]),
                                                       STATUSES.index(data["elements"][k]["status"])]
                                                      for k in counted]))
                    m_counts = evaluation["models"][model]["features"]["counts"]
                    fixated.append(np.array([[int(h_counts["total_fixed"] >= 1),
                                              int(m_counts["total_fixed"] >= 1)]]))
                    count_pairs.append([h_counts["reused"], m_counts["reused"]])
                answer = evaluation["models"][model]["dimensions"]
                if answer["status"] == "success":
                    for key in DIMENSIONS:
                        if key in record["dimensions"]:
                            dims[key].append(np.array([[int(record["dimensions"][key]),
                                                        int(answer["data"][key]["present"])]]))
                    if "overall_fixation" in record["dimensions"]:
                        dims["overall_fixation"].append(np.array([[
                            LEVELS.index(record["dimensions"]["overall_fixation"]),
                            LEVELS.index(answer["data"]["overall_fixation"]["level"])]]))
            pairs = np.array(count_pairs, dtype=float)
            result["models"][model] = {
                "n_sketches": len(feature_rows),
                "features": _pair_summary(feature_rows, len(STATUSES)),
                "fixated": _pair_summary(fixated, 2),
                "count_alpha_interval": krippendorff_alpha(pairs, "interval") if len(pairs) else None,
                "count_mean_abs_diff": float(np.mean(np.abs(pairs[:, 0] - pairs[:, 1]))) if len(pairs) else None,
                "dimensions": {key: _pair_summary(rows, len(LEVELS) if key == "overall_fixation" else 2)
                               for key, rows in dims.items() if rows},
            }
        # Fleiss' kappa of the three models and this rater together.
        complete = [(r, by_sketch[r["sketch_id"]]) for r in records if _coded(r, counted)
                    and all(_model_features(by_sketch[r["sketch_id"]], m) is not None for m in MODELS)]
        rows = [np.array([[STATUSES.index(r["features"][k])]
                          + [STATUSES.index(_model_features(e, m)["elements"][k]["status"]) for m in MODELS]
                          for k in counted]) for r, e in complete]
        result["all_four"] = {**_kappa_summary(rows, len(STATUSES)),
                              "n_sketches": len(complete)}
        report[rater] = result
    return report


def feature_types(evaluations, ratings, inventory, human_counts):
    """Fixed features by type, per tool (each model and each rater)."""
    category_of = {e["key"]: e["category"] or "unspecified" for e in inventory if not e["essential"]}
    categories = CATEGORIES + (["unspecified"] if "unspecified" in category_of.values() else [])

    def tally(fixed_keys, others):
        found = {c: 0 for c in categories}
        for key in fixed_keys:
            found[category_of[key]] += 1
        for category, n in others:
            category = category if category in found else "unspecified"
            found.setdefault(category, 0)
            found[category] += n
        return found

    sources = []
    for model in MODELS:
        sketches = []
        for evaluation in evaluations:
            data = _model_features(evaluation, model)
            if data is None:
                continue
            fixed = [k for k in category_of if _is_fixed(data["elements"][k]["status"])]
            others = [(str(o.get("category", "")).lower(), 1) for o in data["other_reused_elements"]
                      if _is_fixed(o["status"])]
            sketches.append((fixed, tally(fixed, others)))
        sources.append({"key": model, "kind": "model", "sketches": sketches})
    for rater in sorted({r["rater"] for r in ratings}):
        sketches = []
        for record in ratings:
            if record["rater"] != rater or not _coded(record, category_of):
                continue
            fixed = [k for k in category_of if _is_fixed(record["features"][k])]
            sketches.append((fixed, tally(fixed, record["other"].items())))
        sources.append({"key": rater, "kind": "human", "sketches": sketches})

    for category in [c for s in sources for _, t in s["sketches"] for c in t]:
        if category not in categories:
            categories.append(category)

    result = {"categories": categories, "sources": [], "by_type": {c: {} for c in categories},
              "by_feature": {k: {} for k in category_of}}
    for source in sources:
        sketches, n = source["sketches"], len(source["sketches"])
        result["sources"].append({"key": source["key"], "kind": source["kind"], "n_sketches": n})
        for category in categories:
            values = [t.get(category, 0) for _, t in sketches]
            result["by_type"][category][source["key"]] = {
                "total": int(sum(values)),
                "mean": float(np.mean(values)) if n else None,
                "sketches_pct": 100.0 * float(np.mean([v >= 1 for v in values])) if n else None}
        for key in category_of:
            result["by_feature"][key][source["key"]] = (
                100.0 * float(np.mean([key in fixed for fixed, _ in sketches])) if n else None)
    return result


def aggregate_agreement(evaluations, ratings, human_counts):
    """
    Average agreement on the fixation count (features reused out of the
    counted reference features), for one sketch or for all of them:
      models: share of the three model pairs that give the same count;
      human:  share of (rater, model) pairs that give the same count.
    """
    by_sketch = {e["sketch_id"]: e for e in evaluations}

    def model_counts(evaluation):
        return {m: evaluation["models"][m]["features"]["counts"]["reused"]
                for m in MODELS if _model_features(evaluation, m) is not None}

    model_pairs, model_sketches = [], 0
    for evaluation in evaluations:
        counts = list(model_counts(evaluation).values())
        if len(counts) == len(MODELS):
            model_sketches += 1
            model_pairs += [a == b for i, a in enumerate(counts) for b in counts[i + 1:]]

    human_pairs, human_sketches = [], set()
    for record in ratings:
        if record["sketch_id"] not in by_sketch:
            continue
        reused = human_counts(record)["reused"]
        for count in model_counts(by_sketch[record["sketch_id"]]).values():
            human_pairs.append(reused == count)
            human_sketches.add(record["sketch_id"])

    def pct(pairs):
        return 100.0 * float(np.mean(pairs)) if pairs else None

    return {"models": {"agree_pct": pct(model_pairs), "n_sketches": model_sketches},
            "human": {"agree_pct": pct(human_pairs), "n_sketches": len(human_sketches)}}


def study_agreement(evaluations, inventory, ratings=(), human_counts=None):
    """evaluations: the latest evaluation of each sketch."""
    evaluations, ratings = list(evaluations), list(ratings)
    return {"dimensions": dimension_agreement(evaluations),
            "features": feature_agreement(evaluations, inventory),
            "human": human_agreement(evaluations, ratings, inventory, human_counts) if ratings else {},
            "types": feature_types(evaluations, ratings, inventory, human_counts),
            "aggregate": {
                "all": aggregate_agreement(evaluations, ratings, human_counts),
                "sketches": {e["sketch_id"]: aggregate_agreement(
                    [e], [r for r in ratings if r["sketch_id"] == e["sketch_id"]], human_counts)
                    for e in evaluations},
            },
            "bootstrap": {"iterations": BOOTSTRAP_ITERATIONS, "seed": BOOTSTRAP_SEED,
                          "unit": "sketch"}}
