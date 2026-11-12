import json
import math
from itertools import combinations
from pathlib import Path

import numpy as np
from sklearn.metrics import cohen_kappa_score
from statsmodels.stats.inter_rater import aggregate_raters, fleiss_kappa


RESULTS_FILE = Path("results/results.json")
OUTPUT_DIR = Path("results")
OUTPUT_DIR.mkdir(exist_ok=True)

MODELS = ["gpt4o", "claude", "grok"]

BINARY_DIMENSIONS = [
    "structural_fixation",
    "functional_fixation",
    "surface_fixation",
]

OVERALL_OUTCOME = "overall_fixation"
OVERALL_LEVELS = ["none", "low", "moderate", "high"]
OVERALL_LEVEL_MAP = {
    "none": 0,
    "low": 1,
    "moderate": 2,
    "high": 3,
}

BOOTSTRAP_ITERATIONS = 10000
BOOTSTRAP_SEED = 20260819


# ------------------------------------------------------------------
# Loading and validation
# ------------------------------------------------------------------

def load_results():
    if not RESULTS_FILE.exists():
        raise FileNotFoundError(f"Cannot find {RESULTS_FILE}")

    with RESULTS_FILE.open("r", encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, list):
        raise ValueError("results.json must contain a list of records.")

    return data


def validate_results(results):
    """Validate the structure and values of results.json."""
    errors = []
    seen_ids = set()

    for index, entry in enumerate(results):
        sketch_id = entry.get("sketch_id")

        if not sketch_id:
            errors.append(f"Record {index}: missing sketch_id")
            continue

        if sketch_id in seen_ids:
            errors.append(f"Duplicate sketch_id: {sketch_id}")
        seen_ids.add(sketch_id)

        for model in MODELS:
            if model not in entry:
                errors.append(f"{sketch_id}: missing model {model}")
                continue

            model_record = entry[model]

            if model_record.get("status") != "success":
                errors.append(
                    f"{sketch_id}/{model}: status is not success"
                )
                continue

            model_data = model_record.get("data", {})

            for dimension in BINARY_DIMENSIONS:
                if dimension not in model_data:
                    errors.append(
                        f"{sketch_id}/{model}: missing {dimension}"
                    )
                    continue

                value = model_data[dimension].get("present")
                if not isinstance(value, bool):
                    errors.append(
                        f"{sketch_id}/{model}/{dimension}: "
                        f"present must be Boolean"
                    )

            if OVERALL_OUTCOME not in model_data:
                errors.append(
                    f"{sketch_id}/{model}: missing {OVERALL_OUTCOME}"
                )
            else:
                level = (
                    model_data[OVERALL_OUTCOME]
                    .get("level", "")
                    .lower()
                )

                if level not in OVERALL_LEVEL_MAP:
                    errors.append(
                        f"{sketch_id}/{model}: invalid overall level "
                        f"{level!r}"
                    )

    if errors:
        print("\nVALIDATION ERRORS")
        print("=" * 80)
        for error in errors:
            print(f"- {error}")
        raise ValueError(
            f"Validation failed with {len(errors)} error(s)."
        )

    print(
        f"Validation passed: {len(results)} sketches, "
        f"{len(MODELS)} models."
    )


def valid_entries(results):
    """Keep only entries successfully evaluated by every model."""
    entries = []

    for entry in results:
        if all(entry[m].get("status") == "success" for m in MODELS):
            entries.append(entry)

    return entries


# ------------------------------------------------------------------
# Rating extraction
# ------------------------------------------------------------------

def extract_binary_ratings(results, dimension):
    """
    Return an N x 3 matrix.

    Rows are sketches.
    Columns are GPT-4o, Claude, and Grok.
    Values are 0 or 1.
    """
    rows = []

    for entry in valid_entries(results):
        row = [
            int(entry[model]["data"][dimension]["present"])
            for model in MODELS
        ]
        rows.append(row)

    return np.asarray(rows, dtype=int)


def extract_overall_ratings(results):
    """
    Return an N x 3 matrix of ordinal overall ratings:

    none=0, low=1, moderate=2, high=3
    """
    rows = []

    for entry in valid_entries(results):
        row = []

        for model in MODELS:
            level = (
                entry[model]["data"][OVERALL_OUTCOME]["level"]
                .lower()
            )
            row.append(OVERALL_LEVEL_MAP[level])

        rows.append(row)

    return np.asarray(rows, dtype=int)


# ------------------------------------------------------------------
# Agreement statistics
# ------------------------------------------------------------------

def calculate_fleiss_kappa(ratings):
    """
    Calculate Fleiss' kappa from an N x R rating matrix.
    """
    if ratings.shape[0] < 2:
        return None

    category_table, _ = aggregate_raters(ratings)
    value = float(fleiss_kappa(category_table, method="fleiss"))

    if not math.isfinite(value):
        return None

    return value


def bootstrap_fleiss_ci(
    ratings,
    iterations=BOOTSTRAP_ITERATIONS,
    seed=BOOTSTRAP_SEED,
):
    """
    Item-level nonparametric bootstrap confidence interval.

    Sketches are resampled with replacement. All three ratings for a
    selected sketch remain together, preserving the rater structure.
    """
    n_items = ratings.shape[0]

    if n_items < 2:
        return {
            "lower": None,
            "upper": None,
            "valid_iterations": 0,
        }

    random_generator = np.random.default_rng(seed)
    bootstrap_values = []

    for _ in range(iterations):
        indices = random_generator.integers(
            low=0,
            high=n_items,
            size=n_items,
        )

        sample = ratings[indices]
        kappa = calculate_fleiss_kappa(sample)

        if kappa is not None and math.isfinite(kappa):
            bootstrap_values.append(kappa)

    if not bootstrap_values:
        return {
            "lower": None,
            "upper": None,
            "valid_iterations": 0,
        }

    lower, upper = np.percentile(
        bootstrap_values,
        [2.5, 97.5],
    )

    return {
        "lower": float(lower),
        "upper": float(upper),
        "valid_iterations": len(bootstrap_values),
    }


def calculate_unanimous_agreement(ratings):
    """
    Count items on which all three models chose the same category.
    """
    unanimous_mask = np.all(
        ratings == ratings[:, [0]],
        axis=1,
    )

    count = int(np.sum(unanimous_mask))
    total = int(ratings.shape[0])
    percentage = 100.0 * count / total if total else None

    return {
        "count": count,
        "total": total,
        "percentage": percentage,
    }


def calculate_pairwise_agreement(ratings, weighted=False):
    """
    Calculate pairwise observed agreement and Cohen's kappa.

    For the ordinal overall outcome, weighted=True applies quadratic
    weighting. For binary outcomes, weighted=False.
    """
    records = []

    for first_index, second_index in combinations(
        range(len(MODELS)), 2
    ):
        first_model = MODELS[first_index]
        second_model = MODELS[second_index]

        first_ratings = ratings[:, first_index]
        second_ratings = ratings[:, second_index]

        observed = float(np.mean(first_ratings == second_ratings))

        weights = "quadratic" if weighted else None

        kappa = float(
            cohen_kappa_score(
                first_ratings,
                second_ratings,
                weights=weights,
            )
        )

        if not math.isfinite(kappa):
            kappa = None

        records.append({
            "model_1": first_model,
            "model_2": second_model,
            "observed_agreement": observed,
            "cohen_kappa": kappa,
            "weights": weights or "unweighted",
        })

    return records


def build_agreement_report(results):
    report = {}

    for dimension in BINARY_DIMENSIONS:
        ratings = extract_binary_ratings(results, dimension)
        kappa = calculate_fleiss_kappa(ratings)
        confidence_interval = bootstrap_fleiss_ci(ratings)

        report[dimension] = {
            "n": int(ratings.shape[0]),
            "fleiss_kappa": kappa,
            "bootstrap_95_ci": confidence_interval,
            "unanimous_agreement":
                calculate_unanimous_agreement(ratings),
            "pairwise_unweighted_cohen_kappa":
                calculate_pairwise_agreement(
                    ratings,
                    weighted=False,
                ),
        }

    overall_ratings = extract_overall_ratings(results)
    overall_kappa = calculate_fleiss_kappa(overall_ratings)

    report[OVERALL_OUTCOME] = {
        "n": int(overall_ratings.shape[0]),
        "fleiss_kappa": overall_kappa,
        "bootstrap_95_ci":
            bootstrap_fleiss_ci(overall_ratings),
        "unanimous_agreement":
            calculate_unanimous_agreement(overall_ratings),
        "pairwise_unweighted_cohen_kappa":
            calculate_pairwise_agreement(
                overall_ratings,
                weighted=False,
            ),
        "pairwise_quadratic_weighted_cohen_kappa":
            calculate_pairwise_agreement(
                overall_ratings,
                weighted=True,
            ),
        "note": (
            "Fleiss' kappa treats the four overall levels as nominal. "
            "Quadratic-weighted Cohen's kappa is reported pairwise "
            "to account for ordinal distance."
        ),
    }

    return report


# ------------------------------------------------------------------
# Prevalence and descriptive majority agreement
# ------------------------------------------------------------------

def calculate_prevalence(results):
    entries = valid_entries(results)
    n = len(entries)
    report = {}

    for dimension in BINARY_DIMENSIONS:
        report[dimension] = {}

        for model in MODELS:
            count = sum(
                int(entry[model]["data"][dimension]["present"])
                for entry in entries
            )

            report[dimension][model] = {
                "count": count,
                "total": n,
                "percentage": 100.0 * count / n if n else None,
            }

    return report


def calculate_majority_agreement(results):
    """
    Descriptive only.

    The model being evaluated also contributes to the majority vote.
    This statistic must not be interpreted as accuracy or validation.
    """
    entries = valid_entries(results)
    report = {}

    for dimension in BINARY_DIMENSIONS:
        ratings = extract_binary_ratings(entries, dimension)
        majority = (np.sum(ratings, axis=1) >= 2).astype(int)

        report[dimension] = {}

        for model_index, model in enumerate(MODELS):
            count = int(
                np.sum(ratings[:, model_index] == majority)
            )
            total = int(ratings.shape[0])

            report[dimension][model] = {
                "count": count,
                "total": total,
                "percentage":
                    100.0 * count / total if total else None,
            }

    report["warning"] = (
        "Majority agreement is descriptive and circular because each "
        "model contributes to the majority vote. It is not accuracy "
        "and is not independent ground truth."
    )

    return report


# ------------------------------------------------------------------
# Detailed records and disagreement cases
# ------------------------------------------------------------------

def build_detailed_records(results):
    records = []

    for entry in valid_entries(results):
        sketch_id = entry["sketch_id"]

        for model in MODELS:
            data = entry[model]["data"]

            records.append({
                "sketch_id": sketch_id,
                "model": model,
                "structural_fixation": int(
                    data["structural_fixation"]["present"]
                ),
                "functional_fixation": int(
                    data["functional_fixation"]["present"]
                ),
                "surface_fixation": int(
                    data["surface_fixation"]["present"]
                ),
                "overall_fixation":
                    data["overall_fixation"]["level"].lower(),
            })

    return records


def identify_disagreement_cases(results):
    cases = {}

    for dimension in BINARY_DIMENSIONS:
        ratings = extract_binary_ratings(results, dimension)
        entries = valid_entries(results)

        dimension_cases = []

        for index, row in enumerate(ratings):
            if len(set(row.tolist())) > 1:
                dimension_cases.append({
                    "sketch_id": entries[index]["sketch_id"],
                    "ratings": {
                        model: int(row[model_index])
                        for model_index, model in enumerate(MODELS)
                    },
                })

        cases[dimension] = dimension_cases

    overall_ratings = extract_overall_ratings(results)
    entries = valid_entries(results)
    overall_cases = []

    for index, row in enumerate(overall_ratings):
        if len(set(row.tolist())) > 1:
            overall_cases.append({
                "sketch_id": entries[index]["sketch_id"],
                "ratings": {
                    model: OVERALL_LEVELS[int(row[model_index])]
                    for model_index, model in enumerate(MODELS)
                },
            })

    cases[OVERALL_OUTCOME] = overall_cases
    return cases


# ------------------------------------------------------------------
# Human ratings template
# ------------------------------------------------------------------

def create_human_rating_template(results):
    """
    Create a CSV template for two independent human experts.

    Experts should complete separate copies without seeing model
    outputs or each other's ratings.
    """
    path = OUTPUT_DIR / "human_ratings_template.csv"

    header = (
        "sketch_id,rater,structural_fixation,"
        "functional_fixation,surface_fixation,"
        "overall_fixation\n"
    )

    rows = []

    for entry in valid_entries(results):
        sketch_id = entry["sketch_id"]

        for rater in ["human_1", "human_2"]:
            rows.append(
                f"{sketch_id},{rater},,,,\n"
            )

    with path.open("w", encoding="utf-8") as file:
        file.write(header)
        file.writelines(rows)

    return path


# ------------------------------------------------------------------
# Safe JSON output
# ------------------------------------------------------------------

def sanitize_for_json(value):
    """
    Replace NaN and infinity with None, because NaN is not valid JSON.
    """
    if isinstance(value, dict):
        return {
            key: sanitize_for_json(item)
            for key, item in value.items()
        }

    if isinstance(value, list):
        return [sanitize_for_json(item) for item in value]

    if isinstance(value, float):
        if not math.isfinite(value):
            return None

    return value


# ------------------------------------------------------------------
# Console output
# ------------------------------------------------------------------

def interpret_kappa(kappa):
    if kappa is None:
        return "undefined"

    if kappa < 0:
        return "below chance"
    if kappa < 0.21:
        return "slight"
    if kappa < 0.41:
        return "fair"
    if kappa < 0.61:
        return "moderate"
    if kappa < 0.81:
        return "substantial"

    return "almost perfect"


def display_name(outcome):
    return outcome.replace("_", " ").title()


def print_main_agreement_table(report):
    print("\n" + "=" * 104)
    print("INTER-MODEL AGREEMENT")
    print("=" * 104)

    print(
        f"{'Outcome':<28}"
        f"{'Fleiss κ':>12}"
        f"{'95% bootstrap CI':>24}"
        f"{'Unanimous':>18}"
        f"{'Description':>18}"
    )

    print("-" * 104)

    order = BINARY_DIMENSIONS + [OVERALL_OUTCOME]

    for outcome in order:
        information = report[outcome]
        kappa = information["fleiss_kappa"]
        ci = information["bootstrap_95_ci"]
        unanimous = information["unanimous_agreement"]

        kappa_text = (
            f"{kappa:.4f}" if kappa is not None else "undefined"
        )

        if ci["lower"] is None or ci["upper"] is None:
            ci_text = "undefined"
        else:
            ci_text = (
                f"[{ci['lower']:.4f}, {ci['upper']:.4f}]"
            )

        unanimous_text = (
            f"{unanimous['count']}/{unanimous['total']} "
            f"({unanimous['percentage']:.1f}%)"
        )

        print(
            f"{display_name(outcome):<28}"
            f"{kappa_text:>12}"
            f"{ci_text:>24}"
            f"{unanimous_text:>18}"
            f"{interpret_kappa(kappa):>18}"
        )

    print("-" * 104)


def print_prevalence_table(prevalence):
    print("\n" + "=" * 88)
    print("FIXATION PREVALENCE BY MODEL")
    print("=" * 88)

    print(
        f"{'Dimension':<28}"
        f"{'GPT-4o':>18}"
        f"{'Claude':>18}"
        f"{'Grok':>18}"
    )

    print("-" * 88)

    for dimension in BINARY_DIMENSIONS:
        row = f"{display_name(dimension):<28}"

        for model in MODELS:
            information = prevalence[dimension][model]
            row += (
                f"{information['count']}/"
                f"{information['total']} "
                f"({information['percentage']:.1f}%)"
            ).rjust(18)

        print(row)

    print("-" * 88)


def print_pairwise_tables(report):
    for outcome in BINARY_DIMENSIONS + [OVERALL_OUTCOME]:
        print("\n" + "=" * 82)
        print(f"PAIRWISE AGREEMENT: {display_name(outcome)}")
        print("=" * 82)

        print(
            f"{'Pair':<28}"
            f"{'Observed agreement':>22}"
            f"{'Cohen κ':>16}"
            f"{'Weights':>16}"
        )

        print("-" * 82)

        records = report[outcome][
            "pairwise_unweighted_cohen_kappa"
        ]

        for record in records:
            pair = (
                f"{record['model_1']} vs "
                f"{record['model_2']}"
            )

            observed = (
                f"{100 * record['observed_agreement']:.1f}%"
            )

            kappa = record["cohen_kappa"]
            kappa_text = (
                f"{kappa:.4f}" if kappa is not None else "undefined"
            )

            print(
                f"{pair:<28}"
                f"{observed:>22}"
                f"{kappa_text:>16}"
                f"{record['weights']:>16}"
            )

        if outcome == OVERALL_OUTCOME:
            print("-" * 82)
            print("Quadratic-weighted pairwise overall agreement:")

            weighted_records = report[outcome][
                "pairwise_quadratic_weighted_cohen_kappa"
            ]

            for record in weighted_records:
                pair = (
                    f"{record['model_1']} vs "
                    f"{record['model_2']}"
                )

                observed = (
                    f"{100 * record['observed_agreement']:.1f}%"
                )

                kappa = record["cohen_kappa"]
                kappa_text = (
                    f"{kappa:.4f}"
                    if kappa is not None
                    else "undefined"
                )

                print(
                    f"{pair:<28}"
                    f"{observed:>22}"
                    f"{kappa_text:>16}"
                    f"{record['weights']:>16}"
                )

        print("-" * 82)


# ------------------------------------------------------------------
# Main
# ------------------------------------------------------------------

def main():
    results = load_results()
    validate_results(results)

    complete_results = valid_entries(results)

    print(
        f"Complete cases: {len(complete_results)} of "
        f"{len(results)} sketches."
    )

    agreement_report = build_agreement_report(complete_results)
    prevalence_report = calculate_prevalence(complete_results)
    majority_report = calculate_majority_agreement(
        complete_results
    )
    disagreement_report = identify_disagreement_cases(
        complete_results
    )
    detailed_records = build_detailed_records(complete_results)

    print_main_agreement_table(agreement_report)
    print_prevalence_table(prevalence_report)
    print_pairwise_tables(agreement_report)

    full_report = {
        "metadata": {
            "results_file": str(RESULTS_FILE),
            "models": MODELS,
            "n_total_records": len(results),
            "n_complete_records": len(complete_results),
            "bootstrap_iterations": BOOTSTRAP_ITERATIONS,
            "bootstrap_seed": BOOTSTRAP_SEED,
            "analysis_notes": [
                (
                    "Fleiss' kappa for overall fixation treats "
                    "none, low, moderate, and high as nominal "
                    "categories."
                ),
                (
                    "Quadratic-weighted Cohen's kappa is reported "
                    "pairwise for the ordinal overall outcome."
                ),
                (
                    "Majority agreement is descriptive and is not "
                    "independent ground truth."
                ),
                (
                    "No accuracy claims can be made without expert "
                    "human reference ratings."
                ),
            ],
        },
        "agreement": agreement_report,
        "prevalence": prevalence_report,
        "majority_agreement_descriptive_only": majority_report,
        "disagreement_cases": disagreement_report,
        "detailed_records": detailed_records,
    }

    output_path = OUTPUT_DIR / "strengthened_analysis.json"

    with output_path.open("w", encoding="utf-8") as file:
        json.dump(
            sanitize_for_json(full_report),
            file,
            indent=2,
            ensure_ascii=False,
            allow_nan=False,
        )

    template_path = create_human_rating_template(
        complete_results
    )

    print(f"\nSaved strengthened report to: {output_path}")
    print(f"Saved human coding template to: {template_path}")


if __name__ == "__main__":
    main()