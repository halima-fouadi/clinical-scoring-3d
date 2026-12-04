"""Ten-criterion clinical scores, independent of the classification study."""
from __future__ import annotations

import csv
import io
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

CRITERIA = (
    ("anatomical_accuracy", "Anatomical Accuracy"),
    ("pulmonary_structure_realism", "Pulmonary Structure Realism"),
    ("vascular_structure_realism", "Vascular Structure Realism"),
    ("lesion_shape_accuracy", "Lesion Shape Accuracy"),
    ("lesion_size_and_proportions", "Lesion Size and Proportions"),
    ("lesion_location_accuracy", "Lesion Location Accuracy"),
    ("ct_intensity_and_texture_realism", "CT Intensity and Texture Realism"),
    ("inter_slice_and_3d_consistency", "Inter-slice and 3D Consistency"),
    ("pathological_consistency", "Pathological Consistency"),
    ("overall_clinical_realism", "Overall Clinical Realism"),
)
SCORE_KEYS = tuple(key for key, _ in CRITERIA)
FIELDS = ("reviewer_id", "case_id", *SCORE_KEYS, "total_score", "comment", "saved_at_utc")
RESULTS_FILENAME = "synthetic_clinical_scores.csv"


def validated_scores(scores: dict) -> dict[str, int]:
    if set(scores) != set(SCORE_KEYS):
        raise ValueError("All ten criteria are required.")
    result = {}
    for key in SCORE_KEYS:
        value = scores[key]
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 5:
            raise ValueError("Each criterion must have an integer score from 0 to 5.")
        result[key] = value
    return result


def make_assessment(reviewer: str, case: str, scores: dict, comment: str) -> dict:
    if not reviewer.strip() or not case.strip():
        raise ValueError("Reviewer ID and case ID are required.")
    scores = validated_scores(scores)
    return dict(reviewer_id=reviewer.strip(), case_id=case.strip(), **scores,
                total_score=sum(scores.values()), comment=comment.strip(),
                saved_at_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"))


def validate_record(row: dict) -> dict:
    if set(row) != set(FIELDS) or any(row[key] is None for key in FIELDS):
        raise ValueError("Invalid scoring row.")
    if not str(row["reviewer_id"]).strip() or not str(row["case_id"]).strip():
        raise ValueError("Missing reviewer or case ID.")
    result = dict(row)
    for key in (*SCORE_KEYS, "total_score"):
        value = row[key]
        if isinstance(value, bool) or not (isinstance(value, int) or
                                         isinstance(value, str) and value.isdigit()):
            raise ValueError("Invalid numeric score.")
        result[key] = int(value)
    scores = validated_scores({key: result[key] for key in SCORE_KEYS})
    if result["total_score"] != sum(scores.values()):
        raise ValueError("The total does not match the ten scores.")
    return result


def encode_rows(rows: list[dict]) -> bytes:
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=FIELDS)
    writer.writeheader()
    writer.writerows(validate_record(row) for row in rows)
    return output.getvalue().encode("utf-8")


def decode_rows(data: bytes) -> list[dict]:
    reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    if reader.fieldnames != list(FIELDS):
        raise ValueError("Use the supplied synthetic_clinical_scores.csv header.")
    rows = [validate_record(row) for row in reader]
    identities = [(row["reviewer_id"], row["case_id"]) for row in rows]
    if len(identities) != len(set(identities)):
        raise ValueError("Duplicate reviewer/case entries in synthetic_clinical_scores.csv.")
    return rows


class LocalScores:
    def __init__(self, path: Path):
        self.path = path

    def connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=30)
        score_columns = ", ".join(f"{key} INTEGER NOT NULL CHECK({key} BETWEEN 0 AND 5)" for key in SCORE_KEYS)
        score_sum = " + ".join(SCORE_KEYS)
        db.execute(f"""CREATE TABLE IF NOT EXISTS clinical_scores (
            reviewer_id TEXT NOT NULL, case_id TEXT NOT NULL, {score_columns},
            total_score INTEGER NOT NULL CHECK(total_score = {score_sum}),
            comment TEXT NOT NULL, saved_at_utc TEXT NOT NULL,
            PRIMARY KEY (reviewer_id, case_id))""")
        db.commit()
        db.row_factory = sqlite3.Row
        return db

    def reviewer_rows(self, reviewer: str) -> list[dict]:
        with closing(self.connection()) as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM clinical_scores WHERE reviewer_id=? ORDER BY case_id", (reviewer,))]

    def save(self, row: dict) -> None:
        row = validate_record(row)
        columns = ",".join(FIELDS)
        placeholders = ",".join("?" for _ in FIELDS)
        updates = ",".join(f"{field}=excluded.{field}" for field in FIELDS[2:])
        with closing(self.connection()) as db:
            db.execute(f"INSERT INTO clinical_scores ({columns}) VALUES ({placeholders}) "
                       f"ON CONFLICT(reviewer_id,case_id) DO UPDATE SET {updates}",
                       tuple(row[field] for field in FIELDS))
            db.commit()
