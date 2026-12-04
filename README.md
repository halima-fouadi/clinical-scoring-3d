# 3D CT Clinical Scoring

Independent Streamlit app for the 50 generated CT cases only, with ten clinical criteria
scored from 0 to 5 and a total from 0 to 50. It contains no classification
question, answer-key loader or correctness feedback. The existing study app and
its results are unchanged.

## Run locally

From the prepared folder on this computer:

```powershell
cd H:\clinical_review_3d\clinical_scoring_3d
..\.venv\Scripts\python.exe -m streamlit run app.py --server.port=8503
```

Open http://localhost:8503 in Chrome. The app automatically uses the scans in
the parent folder, without making another dataset copy. To run independently
elsewhere, install `requirements.txt` in a Python environment and either put
`cases/` beside `app.py` or set `CT_SCORING_DATA_ROOT` to the directory containing
`cases/`. The public `cases.csv` manifest is included.

## Assessment

Enter a reviewer ID, inspect the axial/coronal/sagittal slices and optional
rotatable 3D views, then score all ten criteria. No score is preselected; a zero
is an explicit valid answer. Until all criteria have a score, the app displays a
subtotal and blocks saving. The displayed total is the sum of the ten criteria.
It does not assign an unrequested pass/fail threshold.

The form preserves draft scores and comments when switching cases or reviewer
IDs within a session. Saved assessments can be revisited and revised. One current
assessment is stored per reviewer/case, including all ten scores, total, comment
and UTC save time. These study ratings are distinct from clinical diagnosis.

The English voice-comment section uses local multilingual transcription. Record,
stop, transcribe and review the editable comment before saving. Audio is not
stored in the results. The local installation reuses the parent folder's model
cache when present; otherwise the first dictation downloads the Whisper base
model. Open the app in a normal browser with microphone permission.

## Separate results

Local assessments are stored ONLY in `results/synthetic_clinical_scores.sqlite3`, in a
`clinical_scores` table. Each reviewer can download a CSV with the ten criterion
columns and `total_score`. The supplied `synthetic_clinical_scores.csv` is an empty template
for cloud initialization, not the live local results file. Never replace a
populated cloud file with this empty template.

## Deploy as a separate Streamlit app

1. Create a NEW GitHub repository for this folder's source files, including
   `app.py`, `scoring.py`, `score_storage.py`, `drive_storage.py`, `ct_viewer.py`,
   `voice_ui.py`, `voice_comments.py`, `cases.csv`, `requirements.txt`,
   `packages.txt`, `.gitignore`, and this README.
2. Upload the empty `synthetic_clinical_scores.csv` to a private Drive results folder using
   the folder owner's Google account. Share the folder with the service account
   as Editor. The existing private results folder may be reused because this app
   reads and updates ONLY `synthetic_clinical_scores.csv`. It never uses the other study's
   response file. Run one scoring deployment per score CSV.
3. Use the existing private `cases` folder, shared with the service account as
   Viewer. Do not copy the dataset or any coordinator files to GitHub.
4. Configure the NEW app's Streamlit Secrets using `secrets.example.toml`, filling
   the `[google]` values privately. `[clinical_scoring] storage = "drive"` is
   required to enable Drive. Without that explicit setting the app uses local
   SQLite, even if unrelated Google secrets exist.
5. Deploy `app.py`, branch `main`, Python 3.12. Keep `.streamlit/secrets.toml`, JSON
   credentials, results, model files and scans out of the repository.

The cloud app downloads only the selected case, and its temporary cache can grow
as cases are visited. The local speech model and CT volumes use CPU and memory;
check the host's limits with representative use. Test save, reload and CSV export
with a dedicated test reviewer before collecting evaluations. Only the reviewer
ID, not an authenticated user identity, distinguishes responses.

## Generated-case cohort

The included manifest was selected by joining the original case list to the
coordinator answer key and retaining only truth=synthetic: exactly 50 cases.
Original case IDs and scan/mask paths are preserved. Each row is marked
source_class=synthetic. The app rejects a mixed or unverified manifest. It never
loads the original 100-case manifest at runtime. The coordinator key is not
needed or included in this separate application. Existing generated assessments
from an earlier local scoring database were preserved when present; the earlier
database remains untouched. CSV exports are restricted to the generated cohort.
