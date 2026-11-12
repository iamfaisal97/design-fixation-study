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
"""

import math

import numpy as np

from coding import DIMENSIONS, LEVELS, MODELS, STATUSES

BOOTSTRAP_ITERATIONS = 2000
BOOTSTRAP_SEED = 42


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


def study_agreement(evaluations, inventory):
    """evaluations: the latest evaluation of each sketch."""
    evaluations = list(evaluations)
    return {"dimensions": dimension_agreement(evaluations),
            "features": feature_agreement(evaluations, inventory),
            "bootstrap": {"iterations": BOOTSTRAP_ITERATIONS, "seed": BOOTSTRAP_SEED,
                          "unit": "sketch"}}
