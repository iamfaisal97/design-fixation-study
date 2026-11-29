# Design Fixation Analyzer

A local web tool that tests whether multimodal LLMs can code **design
fixation** in student sketches.

*Design fixation* is when a designer copies parts of an example they have
seen into their own design instead of coming up with something new. The tool
shows each student sketch and the reference design to **GPT-4o, Claude and
Grok**, records how much of the reference each model finds in the sketch,
and measures how well the models agree with each other and with a human
rater.

![Start page](docs/screenshots/start.png)

![Evaluation of one sketch](docs/screenshots/evaluation.png)

*The student sketch is hidden in this screenshot.*

---

## Quick start

Requirements: Python 3.12+, [uv](https://docs.astral.sh/uv/), and API keys
for OpenAI, Anthropic and xAI.

```bash
git clone https://github.com/iamfaisal97/design-fixation-study.git
cd design-fixation-study
uv sync
[ -f .env ] || cp .env.example .env   # creates .env only if it doesn't exist; add your three keys
uv run python main.py
```

Open **http://localhost:8000**. The page shows *APIs connected* when all
three keys are set.

---

## Workflow

![Workflow](docs/workflow.png)

1. **Choose the reference design.** The built-in water bottle has six
   annotated features. *+ New* uploads another image: a model proposes its
   features, and you edit and confirm the list before it is used.
2. **Add and anonymize a sketch.** Drop a scan, black out names, student
   numbers and signatures, tick the check and save. Only this clean copy,
   with a random id such as `sketch_k3m9tq`, can be sent to a model.
3. **Run the evaluation.** *Run three-model evaluation* codes the selected
   sketch; *Evaluate all sketches* codes every anonymized sketch.
4. **Read the results.** One card per model, then the human comparison, the
   average agreement and the evidence behind every answer.
5. **Export** the results as CSV or JSON (*Export results*).

---

## How a sketch is coded

Each model gets the reference image and the sketch, at temperature 0, with
two prompts:

- **Feature counting.** Each feature of the reference is coded **absent**,
  **modified** or **copied**. The *fixation count* is the number of features
  reused (0–6 for the water bottle; modified counts as reused by default), and
  a sketch is *fixated* if it reuses at least one. Other reused elements are
  listed separately.
- **Fixation dimensions** (the pilot-study prompt). Structural, functional
  and surface fixation (yes/no) and an overall level (none to high).

Built-in water-bottle features:

| Feature | Type | What it is |
|---|---|---|
| Straw | component | a straw or spout sticking out of the lid |
| Lock | component | a latch or clip that locks the lid or spout |
| Handle | component | a carrying handle, loop or strap |
| Scale | style | volume markings on the bottle |
| Curve | shape | the narrowed, curved grip shape of the body |
| Second Cup | component | a flip-open cap that doubles as a cup |

Answers must be valid JSON in a fixed format; anything else is recorded as an
error together with the raw response.

---

## Human rater

Under the model cards, *Human rater vs models* compares a human rater's codes
with each model's. Enter them per sketch (*Enter codes*) or for many sketches
at once (*Template* → fill in → *Import CSV*). A rating can be:

- **full:** a code for every feature (and optionally the dimensions), so
  features are compared one by one; or
- **count only:** just `fixation_count`, when the rater gave a total per
  sketch.

The rater should code the sketches **without seeing the model results**.

---

## Agreement

- **Average agreement** (under each sketch): the share of pairs that give the
  same fixation count, *between the three models* and *between the models
  and the human*, for the selected sketch and for all sketches.
- **Study-level agreement** (bottom of the page, from 3 evaluated sketches):
  Fleiss' κ between the models with bootstrap 95% CIs, Cohen's κ and
  Krippendorff's α between each model and the human, and the types of fixed
  features (component, shape, style) per model and rater.

Agreement between models is not accuracy: they can agree and still be wrong.

---

## Privacy

- Original scans stay in `private/` and are never sent anywhere.
- Clean copies have the boxes painted black and all file metadata removed.
- The server refuses to send any sketch that was not anonymized, or that
  changed after it was checked.
- Sketches, scans, results, human ratings and `.env` are kept out of git.

Only send sketches to external APIs when your ethics approval and
participant consent cover it.

---

## Project structure

```
main.py          web server and API
coding.py        prompts, model calls, answer checks, counts
references.py    reference designs and their feature lists
human.py         human ratings: template, import, counts
anonymize.py     redaction, metadata removal, sending check
stats.py         kappa, Krippendorff's alpha, bootstrap, agreement
analyze.py       analysis of the pilot-study results
static/          the page (plain HTML/JS/CSS)
tests/           tests with fake model answers (no API calls)
docs/            workflow diagram and screenshots
```

Settings (in `.env`, see `.env.example`): the three API keys, and optionally
`MODEL_ID_GPT4O`, `MODEL_ID_CLAUDE`, `MODEL_ID_GROK`, `MAX_TOKENS` and
`MAX_ATTEMPTS`.

Run the tests with `uv run pytest`.

---

## References

- Atilola, O., Tomko, M., & Linsey, J. S. (2016). The effects of
  representation on idea generation and design fixation. *Design Studies*,
  42, 110–136. https://doi.org/10.1016/j.destud.2015.10.005
- Jansson, D. G., & Smith, S. M. (1991). Design fixation. *Design Studies*,
  12(1), 3–11. https://doi.org/10.1016/0142-694X(91)90003-F
- Mahmud, N., Fernando, R., Soomro, S. A., & Georgiev, G. V. (2026).
  Generative AI in collaborative ideation: Effects on design fixation and
  divergence. *NordDesign 2026*, Tampere, Finland.
- Fleiss, J. L. (1971); Krippendorff, K. (2011); Landis, J. R., & Koch,
  G. G. (1977) for the agreement statistics.
