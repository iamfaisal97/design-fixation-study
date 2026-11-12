# Design Fixation Analyzer

A local web tool for studying whether multimodal large language models can
code **design fixation** in student design sketches.

Design fixation is the tendency to carry features of an example design over
into new ideas. Measuring it usually takes trained human coders who compare
every sketch with the example. This tool gives the same task to three
multimodal models (GPT-4o, Claude and Grok), records their answers in a
structured form, and reports how closely the models agree.

The study material is a water-bottle redesign task: participants saw an
annotated reference bottle (`stimuli/example.png`) and then sketched their
own designs.

![Reference design](stimuli/example.png)

---

## Contents

- [What the tool does](#what-the-tool-does)
- [Quick start](#quick-start)
- [Workflow](#workflow)
- [How sketches are coded](#how-sketches-are-coded)
- [Privacy and anonymization](#privacy-and-anonymization)
- [Statistics](#statistics)
- [Results and export](#results-and-export)
- [Configuration](#configuration)
- [Project structure](#project-structure)
- [Development](#development)
- [Limitations](#limitations)
- [References](#references)

---

## What the tool does

- **Anonymizes sketches before they leave the computer.** You black out
  names and other identifying marks; only the cleaned copy can be sent to a
  model.
- **Codes each sketch with three models and two coding schemes**:
  - *fixation dimensions*: structural, functional and surface fixation
    (yes/no) and an overall level;
  - *feature counting*: each feature of the reference design marked absent,
    modified or copied, giving a **count** of reused features per sketch.
- **Shows the answers side by side**, with each model's evidence for every
  decision.
- **Measures agreement** between the models across all coded sketches.
- **Exports** the results as CSV or JSON.

Everything runs on your own machine; the server only accepts connections
from this computer.

---

## Quick start

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), and API keys
for OpenAI, Anthropic and xAI.

```bash
git clone https://github.com/iamfaisal97/design-fixation-study.git
cd design-fixation-study
uv sync
cp .env.example .env          # add your three API keys
uv run python main.py
```

Open **http://localhost:8000**.

---

## Workflow

The whole tool is a single page.

**1. Add a sketch.** Drop a scanned sketch (PNG, JPG or WEBP) onto the
*Student sketch* area, or pick an already anonymized sketch from the list.

**2. Anonymize it.** The sketch opens in an editor. Drag boxes over every
name, student number, signature, e-mail address and face. Tick *I checked the
whole image*, enter your initials and save. The tool now has a clean copy
with a random id such as `sketch_k3m9tq`.

**3. Run the evaluation.** *Run three-model evaluation* codes the selected
sketch. *Evaluate all sketches* codes every anonymized sketch in turn, with a
progress bar and a Stop button. Each sketch takes six model calls (three
models × two prompts), made in parallel.

**4. Read the results.** Each model gets a card showing:

- structural, functional and surface fixation (YES/NO) and the overall
  level;
- every reference feature as *absent*, *modified* or *copied*;
- the number of features reused (for example *4 of 6*) and whether the
  sketch counts as fixated.

Hover over a row to see the model's evidence. The *Evidence summary* below
the cards lists every justification and the raw model responses. If a call
fails or a model returns an invalid answer, the card shows the error and the
raw response is kept.

**5. Check agreement.** The *Study-level agreement* panel at the bottom
summarizes all evaluated sketches (see [Statistics](#statistics)).

**6. Export.** *Export results* downloads a CSV (one row per sketch and
model) or the full JSON.

---

## How sketches are coded

Every sketch is sent to every model together with the reference image, using
two separate prompts. Temperature is 0 and answers must follow a fixed JSON
format; answers that do not are recorded as errors, not retried.

### Fixation dimensions

The model judges three kinds of carry-over from the reference design and an
overall level:

| Dimension | Question |
|---|---|
| Structural fixation | Does the sketch replicate the physical form, shape, layout or structural arrangement? |
| Functional fixation | Does it replicate the same working mechanism or principle? |
| Surface fixation | Does it copy superficial features such as proportions, orientation or styling? |
| Overall fixation level | none / low / moderate / high |

Each answer comes with a one-sentence justification. This prompt is kept
exactly as in the pilot study so that new results stay comparable.

### Feature counting

Following the feature-based approach of Atilola et al. (2016), the model
codes each feature of the reference design separately:

| Code | Meaning |
|---|---|
| **copied** | The feature appears in essentially the same form as in the reference. |
| **modified** | The feature appears and plays the same role, but its form is noticeably changed. |
| **absent** | The feature does not appear, or its role is filled by something unrelated. |

It also lists any *other* elements of the reference that the sketch reuses,
and notes when a decision relies on handwritten annotations.

The tool then counts, for each sketch and model:

| Measure | Definition |
|---|---|
| Features reused | Reference features coded modified or copied, out of the counted features (0–6 by default) |
| Fixed features in total | Features reused plus other reused elements |
| Fixated | At least one fixed feature |
| Fixation Score | Fixated sketches ÷ all sketches × 100 (Mahmud et al., 2026) |

The model never states a count itself. Every point in a count can be traced
back to one feature code and its evidence.

**Strict and lenient counts.** By default a *modified* feature counts as
fixed (`COUNT_MODIFIED_AS_FIXED = True` in `coding.py`). The export always
includes the strict counts as well (`strict_reused`, `strict_total_fixed`),
which count *copied* features only, so either rule can be applied without
re-running the models.

### The reference features

By default the six features annotated on the reference image are counted:

| # | Feature | Definition |
|---|---|---|
| 1 | Straw | a drinking straw or spout protruding from the lid for sipping |
| 2 | Lock | a latch, clip or locking mechanism securing the lid or spout |
| 3 | Handle | a carrying handle, loop or strap attached to the bottle or lid |
| 4 | Scale | volume or intake markings on the bottle body |
| 5 | Curve | the waisted or indented grip contour of the bottle body |
| 6 | Second Cup | a flip-open cap or lid that serves as a secondary cup or cover |

To change the list, copy `stimuli/reference_inventory.example.csv` to
`stimuli/reference_inventory.csv` and edit it:

| Column | Meaning |
|---|---|
| `key` | identifier used in the JSON (lowercase, e.g. `straw`) |
| `name` | display name |
| `label` | number on the reference image, or blank |
| `definition` | what counts as this feature, one sentence |
| `essential` | `1` if every bottle has it (coded but not counted), else `0` |

The feature list is part of the prompt version recorded with every
evaluation. Sketches coded with an older list are left out of the agreement
statistics until they are re-run.

---

## Privacy and anonymization

Student sketches can contain names, student numbers and signatures. The tool
is built so that no such information is sent to a model provider.

- **Originals stay local.** A dropped scan is stored unchanged in
  `private/raw/`. It is shown only in the redaction editor and is never sent
  anywhere.
- **Clean copies.** Saving writes `stimuli/<sketch_id>.png` with the boxes
  painted solid black, all file metadata removed (EXIF, text chunks, colour
  profile), and the longer side reduced to at most 2048 px.
- **Random ids.** Each sketch gets a random id. A scan already named like
  `sketch_01.png` keeps its id, so existing study data stays linked. The
  link between original files and ids is kept only in `private/id_map.csv`.
- **Enforced check.** `stimuli/anonymization_manifest.csv` records a SHA-256
  fingerprint of every clean copy and who checked it. The server refuses to
  send a sketch that is not in the manifest, or whose file has changed since.
- **Nothing sensitive in git.** `private/`, the sketches, the manifest,
  `results/` and `.env` are all in `.gitignore`.

Sketches that were placed in `stimuli/` by hand are listed as *never
anonymized* and cannot be evaluated until their original scan is dropped in
and anonymized.

Only send sketches to external APIs when your ethics approval and
participant consent cover it.

---

## Statistics

The panel at the bottom of the page uses the latest evaluation of each
sketch and treats the three models as raters. All computations are in
`stats.py`.

**Fixation dimensions**

- Fleiss' κ for structural, functional and surface fixation and for the
  overall level (as nominal categories);
- 95% bootstrap confidence intervals (2,000 resamples of sketches, fixed
  seed; resamples where κ is undefined are skipped);
- percentage of sketches on which all three models agree;
- per model, the percentage of sketches coded *yes*.

**Feature counting**

- Fleiss' κ on the feature codes, with a bootstrap interval that resamples
  whole sketches;
- Krippendorff's α (ordinal, absent < modified < copied) on the feature
  codes;
- Krippendorff's α (interval) on the number of features reused per sketch;
- Fleiss' κ for each feature;
- per model, the mean number of features reused, the mean number of fixed
  features and the Fixation Score.

κ is shown as *undefined* when all ratings are identical. Interpretation
labels follow Landis and Koch (1977) and are descriptive only.

---

## Results and export

Every evaluation is appended to `results/evaluations.json`. Re-running a
sketch adds a new entry; the page, statistics and CSV use the latest one.
Each entry stores:

- sketch id and SHA-256 of the sketch and reference images;
- start and finish time;
- model ids, temperature, token limit and prompt versions;
- the feature list used;
- for each model and prompt: status, parsed answer, raw response, error
  message, attempts, latency and token counts;
- the computed feature counts.

**CSV export** (`/api/export.csv`): one row per sketch and model with the
dimension codes, the overall level, every feature code, other reused
elements, the lenient and strict counts, and any errors.

**JSON export** (`/api/export.json`): every evaluation, including the raw
responses.

### Pilot-study data

`results/results.json` holds the model outputs of the pilot study (14
sketches, fixation dimensions only). `analyze.py` reproduces its analysis:

```bash
uv run python analyze.py
```

This writes `results/kappa_report.json`, `results/strengthened_analysis.json`
and `results/extended_analysis.json`.

---

## Configuration

Settings are read from `.env` (see `.env.example`):

| Variable | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | | GPT-4o |
| `ANTHROPIC_API_KEY` | | Claude |
| `XAI_API_KEY` | | Grok |
| `MODEL_ID_GPT4O` | `gpt-4o` | OpenAI model snapshot |
| `MODEL_ID_CLAUDE` | `claude-sonnet-4-5-20250929` | Anthropic model snapshot |
| `MODEL_ID_GROK` | `grok-4.5` | xAI model snapshot |
| `MAX_TOKENS` | `2000` | response token limit |
| `MAX_ATTEMPTS` | `3` | attempts per call on API errors, with exponential backoff |

The page shows *APIs connected* when all three keys are set. Evaluation is
refused if any key is missing, so every sketch is always coded by all three
models.

---

## Project structure

```
main.py          web server: page, anonymization, evaluation, agreement, export
coding.py        prompts, reference features, model calls, answer checks, counts
anonymize.py     redaction, metadata removal, manifest and sending check
stats.py         Fleiss' kappa, Krippendorff's alpha, bootstrap, study summary
analyze.py       analysis of the pilot-study results
static/          index.html, app.js, app.css (plain HTML/JS, no build step)
tests/           automated tests (fake model answers, no API calls)
stimuli/         reference image and feature list; sketches (not in git)
private/         original scans and id map (not in git)
results/         evaluations and analysis outputs (not in git)
```

### API

| Method | Path | Purpose |
|---|---|---|
| GET | `/` | the page |
| GET | `/api/status` | models, API-key status, reference features |
| GET | `/api/sketches` | anonymized sketches and files not yet anonymized |
| POST | `/api/upload` | store an original scan in `private/raw/` |
| POST | `/api/anonymize` | save the anonymized copy |
| POST | `/api/evaluate/{sketch_id}` | code one sketch with all models |
| GET | `/api/evaluations` | latest evaluation per sketch |
| GET | `/api/agreement` | study-level statistics |
| GET | `/api/export.csv`, `/api/export.json` | downloads |

---

## Development

```bash
uv run pytest
```

The tests replace the model calls with fake answers, so they need no API
keys and send nothing. They cover the statistics (checked against published
values and statsmodels), answer validation, counting, anonymization and
metadata removal, the sending check, and the full upload → anonymize →
evaluate → agreement → export flow.

---

## Limitations

- **Agreement is not accuracy.** The models can agree with each other and
  still be wrong. Claims about validity need comparison with expert human
  coding.
- **Small samples give wide intervals.** With few sketches, treat the
  statistics as exploratory.
- **Models change.** Provider updates can change behaviour even under the
  same model name. The model id and date of every evaluation are recorded.
- **Temperature 0 is not fully deterministic.** Re-running a sketch can give
  a different answer.
- **Similarity is not always fixation.** Some features are common to water
  bottles in general; the feature definitions and the *essential* flag only
  partly separate fixation from category conventions.

---

## References

- Atilola, O., Tomko, M., & Linsey, J. S. (2016). The effects of
  representation on idea generation and design fixation: A study comparing
  sketches and function trees. *Design Studies*, 42, 110–136.
  https://doi.org/10.1016/j.destud.2015.10.005
- Fleiss, J. L. (1971). Measuring nominal scale agreement among many raters.
  *Psychological Bulletin*, 76(5), 378–382.
- Jansson, D. G., & Smith, S. M. (1991). Design fixation. *Design Studies*,
  12(1), 3–11. https://doi.org/10.1016/0142-694X(91)90003-F
- Krippendorff, K. (2011). Computing Krippendorff's alpha-reliability.
  Annenberg School for Communication, University of Pennsylvania.
- Landis, J. R., & Koch, G. G. (1977). The measurement of observer agreement
  for categorical data. *Biometrics*, 33(1), 159–174.
- Mahmud, N., Fernando, R., Soomro, S. A., & Georgiev, G. V. (2026).
  Generative AI in collaborative ideation: Effects on design fixation and
  divergence. *NordDesign 2026*, Tampere, Finland.
