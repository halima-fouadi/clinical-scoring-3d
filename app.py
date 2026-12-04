"""Independent 3D chest CT clinical scoring app: ten criteria, total /50."""
from __future__ import annotations

import csv
import hashlib
import os
from pathlib import Path

import streamlit as st

from scoring import CRITERIA, SCORE_KEYS, LocalScores, encode_rows, make_assessment
from score_storage import DriveScores
from ct_viewer import render_case, move_case
from voice_ui import render_voice_comment, remember_comment

ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "cases.csv"
# Share existing scans locally without duplicating the dataset. On a standalone
# copy, place cases/ beside app.py or set CT_SCORING_DATA_ROOT explicitly.
DEFAULT_DATA = ROOT if (ROOT / "cases").is_dir() else ROOT.parent
DATA_ROOT = Path(os.environ.get("CT_SCORING_DATA_ROOT", str(DEFAULT_DATA)))


@st.cache_resource(show_spinner=False)
def drive_storage():
    try:
        settings = dict(st.secrets)
    except FileNotFoundError:
        return None
    # Explicit opt-in prevents inadvertently reusing another app's configuration.
    if settings.get("clinical_scoring", {}).get("storage") != "drive":
        return None
    config = settings["gdrive"]
    return DriveScores(dict(settings["google"]), str(config["cases_folder_id"]),
                       str(config["results_folder_id"]), ROOT / ".drive_cache")


def repository():
    drive = drive_storage()
    return drive if drive is not None else LocalScores(ROOT / "results" / "synthetic_clinical_scores.sqlite3")


def load_manifest():
    with MANIFEST.open(newline="", encoding="utf-8-sig") as file:
        cases = list(csv.DictReader(file))
    ids = [row["case_id"] for row in cases]
    if not cases or len(ids) != len(set(ids)):
        raise ValueError("The manifest is empty or contains duplicate case IDs.")
    if len(cases) != 50 or any(row.get("source_class") != "synthetic" for row in cases):
        raise ValueError("Use the verified manifest containing only the 50 generated CT cases.")
    return cases


def remember_score(scope, criterion, widget_key):
    drafts = st.session_state.setdefault("score_drafts", {})
    drafts.setdefault(scope, {})[criterion] = st.session_state[widget_key]


def main():
    st.set_page_config(page_title="3D CT Clinical Scoring", layout="wide")
    st.title("3D CT Clinical Scoring")
    st.caption("Evaluate 50 generated CT scans using ten clinical criteria. "
               "Score each criterion from 0 to 5, for a total of 50.")
    try:
        cases = load_manifest()
        store = repository()
    except Exception:
        st.error("Could not load the app configuration. Check cases.csv and the scoring app's secrets.")
        st.stop()
    reviewer = st.sidebar.text_input("Reviewer ID", placeholder="Use a short study ID").strip()[:64]
    if not reviewer:
        st.info("Enter a reviewer ID to begin.")
        st.stop()
    try:
        allowed_cases = {row["case_id"] for row in cases}
        completed = {row["case_id"]: row for row in store.reviewer_rows(reviewer)
                     if row["case_id"] in allowed_cases}
    except Exception:
        st.error("Could not read clinical scores. In Drive mode, upload the supplied synthetic_clinical_scores.csv "
                 "to the private results folder and check access permissions.")
        st.stop()
    options = [row["case_id"] for row in cases]
    done_count = len(set(options).intersection(completed))
    progress = st.sidebar.progress(done_count / len(cases), text=f"{done_count} / {len(cases)} cases saved")
    st.session_state.setdefault("case_index", 0)
    st.session_state.case_index = min(max(st.session_state.case_index, 0), len(options) - 1)
    if st.session_state.get("case_picker") not in options:
        st.session_state.pop("case_picker", None)
    selected_id = st.sidebar.selectbox("Case", options, index=st.session_state.case_index, key="case_picker")
    index = options.index(selected_id)
    st.session_state.case_index = index
    row = cases[index]
    st.subheader(f"{selected_id} · {index + 1} of {len(cases)}")
    st.info(f"**Description:** {row['prompt']}")
    try:
        with st.spinner("Loading 3D volume..."):
            drive = drive_storage()
            ct_path, mask_path = (drive.case_paths(row) if drive is not None else
                                  (str(DATA_ROOT / row["ct"]), str(DATA_ROOT / row["mask"])))
            render_case(row, ct_path, mask_path)
    except Exception as error:
        st.error(f"Could not display this case: {error}")
        st.stop()
    st.divider()
    st.subheader("Clinical assessment")
    st.caption("0 = lowest score; 5 = highest score. All ten criteria are required. No score is preselected.")
    scope = hashlib.sha256(f"{reviewer}\0{selected_id}".encode()).hexdigest()[:24]
    previous = completed.get(selected_id)
    drafts = st.session_state.setdefault("score_drafts", {}).setdefault(scope, {})
    header = st.columns([.5, 4, 1])
    for col, title in zip(header, ("No.", "Criterion", "Score /5")):
        col.markdown(f"**{title}**")
    scores = {}
    for number, (criterion, label) in enumerate(CRITERIA, 1):
        widget_key = f"score_{scope}_{criterion}"
        if widget_key not in st.session_state:
            st.session_state[widget_key] = drafts.get(criterion, previous[criterion] if previous else None)
        columns = st.columns([.5, 4, 1])
        columns[0].write(str(number))
        columns[1].write(label)
        scores[criterion] = columns[2].selectbox(
            f"Score: {label}", list(range(6)), index=None, placeholder="Select", key=widget_key,
            label_visibility="collapsed", on_change=remember_score, args=(scope, criterion, widget_key))
    count = sum(value is not None for value in scores.values())
    total = sum(value for value in scores.values() if value is not None)
    st.metric("Total score", f"{total} / 50" if count == 10 else "— / 50")
    if count < 10:
        st.caption(f"{count} / 10 criteria scored. Current subtotal: {total}.")
    comment_key = f"comment_{scope}"
    comment_drafts = st.session_state.setdefault("comment_drafts", {})
    if comment_key not in st.session_state:
        st.session_state[comment_key] = comment_drafts.get(comment_key, previous["comment"] if previous else "")
    comment = st.text_area("Comments", key=comment_key, on_change=remember_comment, args=(comment_key,),
                           placeholder="Explain your scores or dictate a voice comment below.")
    render_voice_comment(scope, comment_key)
    if st.button("Save assessment", type="primary", key=f"save_{scope}"):
        if count != 10:
            missing = [label for key, label in CRITERIA if scores[key] is None]
            st.error("Score all ten criteria before saving. Missing: " + "; ".join(missing))
        else:
            assessment = make_assessment(reviewer, selected_id, scores, comment)
            try:
                store.save(assessment)
            except Exception:
                st.error("Saving could not be confirmed. Your scores and comment remain on screen; please retry.")
            else:
                completed[selected_id] = assessment
                done_count = len(set(options).intersection(completed))
                progress.progress(done_count / len(cases), text=f"{done_count} / {len(cases)} cases saved")
                st.success(f"Assessment saved. Total score: {total} / 50.")
    navigation = st.columns([1, 1, 2])
    navigation[0].button("Previous", disabled=index == 0, on_click=move_case, args=(options, index, -1))
    navigation[1].button("Next", disabled=index == len(cases) - 1, on_click=move_case, args=(options, index, 1))
    try:
        exported = encode_rows([saved for saved in store.reviewer_rows(reviewer)
                                if saved["case_id"] in allowed_cases])
    except Exception:
        navigation[2].warning("CSV export is temporarily unavailable. Please retry.")
    else:
        navigation[2].download_button("Download my scores (CSV)", exported,
                                      file_name="synthetic_clinical_scores_export.csv", mime="text/csv")


if __name__ == "__main__":
    main()
