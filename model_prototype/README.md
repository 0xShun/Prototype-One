# Public Prototype Model

This folder contains a technical prototype only. It is not the StudentSense production model.

The current prototype uses a public synthetic student-burnout dataset because no paired StudentSense custom-input and MBI-SS dataset is available yet. It predicts the dataset's continuous `burnout_score` with LightGBM and produces global SHAP feature importance.

Run it from the repository root:

```bash
.venv/bin/python model_prototype/train_public_prototype.py
```

Run the settings experiments and generate the reports with:

```bash
.venv/bin/python model_prototype/run_prototype_experiments.py
.venv/bin/python model_prototype/generate_model_reports.py
```

The PDF reports are written to `model_prototype/reports/`.

Outputs are written under `data/public/student_burnout_analysis2026/prototype_output/` and are intentionally ignored by Git.

The first local run used 2,000 rows, held out 20% for testing, and produced:

- MAE: approximately `0.722`
- RMSE: approximately `0.937`
- R-squared: approximately `0.679`
- Top SHAP feature: `stress_level`

These metrics are not evidence of production quality. The source README identifies the data as synthetic, and the target is not an MBI-SS outcome. `stress_level` is also closely related to the synthetic burnout construction, so its high SHAP importance is a warning about target construction rather than a discovery for StudentSense.

Limitations:

- The source dataset is synthetic, not collected from StudentSense users.
- It does not contain MBI-SS item responses.
- Its columns do not exactly match the StudentSense custom intake.
- The resulting artifact must not be deployed or used to generate student results.
- The final model requires paired custom StudentSense inputs and approved MBI-SS-derived targets.

## Single-check-in scoring prototype

`train_studentsense_model.py` generates 12,000 synthetic 22-item responses,
sampled equally across the three scoring-rule labels, and trains the version-2
classifier from the four scored questionnaire blocks. Q4 is reverse-scored, and
the blocks match the current questionnaire. The version-1 artifact is kept
separately so historical submissions retain their original question mapping.

Run it from the repository root:

```bash
.venv/bin/python -m model_prototype.train_studentsense_model
```

The versioned model and metadata are written to
`intake/model_artifacts/version_2/`. Its evaluation measures how well the model
reproduces the same scoring rules used to generate its synthetic labels.
Because labels are sampled equally, probabilities are not estimates of real
world prevalence. This artifact is not validated for student wellbeing or
diagnosis, and is not a substitute for counselor-reviewed validation.

## Next-check-in support estimate

`train_multinomial_support_model.py` trains a version-specific, non-diagnostic
classifier that estimates the support level of a student's next check-in from
their previous check-ins. It creates a transition row for consecutive results
from the same questionnaire version and splits by student so the same student
cannot appear in both training and test partitions. Version 2 uses the current
questionnaire's four scored blocks, including the reverse-scored Q4 value.

Run it from the repository root to train the current questionnaire model:

```bash
python -m model_prototype.train_multinomial_support_model
```

The default is questionnaire version 2. To train for legacy version 1 instead,
pass `--survey-version 1`.

The trainer requires at least 30 same-version transitions and all three support
levels in both student-level partitions. Version 2 artifacts are written to
`model_prototype/model_artifacts/multinomial_support/version_2/`; version 1
artifacts are written to the parent `multinomial_support/` directory. Training
uses the local database's non-archived check-in history. Do not substitute
synthetic or unapproved data for real longitudinal validation.

For local pipeline testing only, create isolated synthetic version-2 QA accounts
and dated histories, then train with:

```bash
.venv/bin/python -m model_prototype.generate_next_support_qa_data
.venv/bin/python -m model_prototype.train_multinomial_support_model
```

By default this creates 10 `qa_next_v2_` users with 30 check-ins each. The
generator uses the current 22-question response structure and the app's
score-based result rules. Profiles are marked `Synthetic QA`, login is disabled,
and existing users are never modified. The command refuses to overwrite an
existing account with one of those usernames. These records are retained in the
local database for testing, but must not be used as evidence of real-world model
performance or copied to production.

The result and analytics pages show the estimate only when the student has at
least two consecutive check-ins with the same questionnaire version and the
matching trained artifact is available. The estimate concerns a possible next
check-in; it does not change the current score-based result, trigger alerts, or
serve as a diagnosis. With one check-in, the page asks the student to complete
at least one more. A missing artifact or unsupported history is reported as
unavailable rather than replaced with a fabricated prediction.

To run an isolated estimate for an existing student's results from the Django
shell:

```python
from intake.models import Result
from model_prototype.predict_multinomial_support import predict

results = Result.objects.filter(
    intake_response__student=student,
    archived_at__isnull=True,
).select_related('intake_response')
estimate = predict(results)
```

The estimate includes a predicted support level and class probabilities. It
requires at least two compatible check-ins and is explicitly non-diagnostic.

## Independent Zenodo Stress Prototype

The separate `train_zenodo_stress_prototype.py` script uses the CC BY 4.0 Zenodo dataset under `data/public/zenodo_university_stress_18706837/`. It predicts that dataset's daily `STRESS_SCORE` using aggregated wearable/sleep measurements and questionnaire anxiety. It excludes the questionnaire's direct `stress` field to avoid target leakage and splits by participant.

Run it with:

```bash
.venv/bin/python model_prototype/train_zenodo_stress_prototype.py
```

Its artifacts are separate from the burnout prototype and are not compatible with StudentSense's MBI-SS result or custom-input model.

The first run used 1,436 valid daily stress rows from 32 participants, with a participant-level held-out test split. It produced MAE approximately `6.17`, RMSE approximately `9.02`, and R-squared approximately `-0.195`. The negative R-squared means this small auxiliary model did not generalize well to unseen participants; it is a pipeline demonstration, not a useful deployed predictor.