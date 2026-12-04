import io
import csv
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from scoring import SCORE_KEYS, FIELDS, LocalScores, decode_rows, encode_rows, make_assessment
from score_storage import DriveScores


class Response:
    def __init__(self, content=b""):
        self.content = content
    def __enter__(self):
        return self
    def __exit__(self, *_):
        pass


class MemoryScores(DriveScores):
    def __init__(self):
        super().__init__({"private_key": "dummy"}, "cases", "results", Path("unused"))
        self.data = encode_rows([])
        self.names = []
        self.fail_write = False
    def find(self, folder, name, **kwargs):
        self.names.append(name)
        return {"id": "score-file"}
    def request(self, method, url, **kwargs):
        if method == "GET":
            return Response(self.data)
        if self.fail_write:
            raise RuntimeError("Network unavailable")
        self.data = kwargs["data"]
        return Response()


class ScoreTests(unittest.TestCase):
    def test_manifest_contains_only_the_verified_generated_cohort(self):
        root = Path(__file__).resolve().parent
        with (root / "cases.csv").open(newline="", encoding="utf-8-sig") as file:
            cases = list(csv.DictReader(file))
        self.assertEqual(len(cases), 50)
        self.assertEqual(len({case["case_id"] for case in cases}), 50)
        self.assertTrue(all(case["source_class"] == "synthetic" for case in cases))
        key = root.parent / "clinical_review_3d_coordinator" / "answer_key.csv"
        if key.is_file():
            with key.open(newline="", encoding="utf-8-sig") as file:
                truth = {row["case_id"]: row["truth"] for row in csv.DictReader(file)}
            self.assertTrue(all(truth[case["case_id"]] == "synthetic" for case in cases))

    def test_explicit_zero_and_maximum_are_valid_and_total_is_exact(self):
        for value, expected in ((0, 0), (5, 50)):
            row = make_assessment("reader", "CASE-001", dict.fromkeys(SCORE_KEYS, value), "note")
            self.assertEqual(row["total_score"], expected)
            self.assertEqual(decode_rows(encode_rows([row])), [row])

    def test_missing_out_of_range_and_fractional_scores_are_rejected(self):
        for value in (None, -1, 6, 3.5, True):
            scores = dict.fromkeys(SCORE_KEYS, 3)
            scores[SCORE_KEYS[0]] = value
            with self.assertRaises(ValueError):
                make_assessment("reader", "CASE-001", scores, "")
        with self.assertRaises(ValueError):
            make_assessment("reader", "CASE-001", {}, "")

    def test_csv_refuses_unrelated_schema_and_corrupted_totals(self):
        with self.assertRaises(ValueError):
            decode_rows(b"reviewer_id,case_id,judgement,comment,saved_at_utc\n")
        row = make_assessment("reader", "CASE-001", dict.fromkeys(SCORE_KEYS, 4), "")
        row["total_score"] = 39
        with self.assertRaises(ValueError):
            encode_rows([row])

    def test_local_revision_and_reviewer_isolation(self):
        with tempfile.TemporaryDirectory() as temp:
            store = LocalScores(Path(temp) / "scores.sqlite3")
            a = make_assessment("reader-a", "CASE-001", dict.fromkeys(SCORE_KEYS, 4), 'Note, "quoted"\nsecond line')
            b = make_assessment("reader-b", "CASE-001", dict.fromkeys(SCORE_KEYS, 2), "other")
            store.save(a)
            store.save(b)
            a = make_assessment("reader-a", "CASE-001", dict.fromkeys(SCORE_KEYS, 5), "revised")
            store.save(a)
            self.assertEqual(store.reviewer_rows("reader-a"), [a])
            self.assertEqual(store.reviewer_rows("reader-b"), [b])

    def test_drive_uses_only_scoring_file_and_preserves_parallel_reviewers(self):
        store = MemoryScores()
        errors = []
        def save(index):
            try:
                store.save(make_assessment(f"reader-{index}", "CASE-001", dict.fromkeys(SCORE_KEYS, 3), ""))
            except Exception as error:
                errors.append(error)
        threads = [threading.Thread(target=save, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(decode_rows(store.data)), 8)
        self.assertEqual(set(store.names), {"synthetic_clinical_scores.csv"})

    def test_failed_drive_save_preserves_previous_data(self):
        store = MemoryScores()
        before = store.data
        store.fail_write = True
        with self.assertRaises(RuntimeError):
            store.save(make_assessment("reader", "CASE-001", dict.fromkeys(SCORE_KEYS, 5), ""))
        self.assertEqual(store.data, before)


class ScoringUiTests(unittest.TestCase):
    def test_complete_scoring_workflow_and_draft_isolation(self):
        from streamlit.testing.v1 import AppTest
        def score_widgets(app):
            return [widget for widget in app.selectbox if widget.label.startswith("Score: ")]
        original_connect = sqlite3.connect
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "scores.sqlite3"
            def connect(*args, **kwargs):
                return original_connect(path, **kwargs)
            with patch("sqlite3.connect", side_effect=connect):
                app = AppTest.from_file("app.py", default_timeout=90)
                app.secrets = {"offline_test": True}
                app.run()
                app.sidebar.text_input[0].set_value("score-test").run()
                self.assertFalse(app.exception)
                self.assertFalse(app.error)
                self.assertEqual(len(app.selectbox), 11)  # Case picker + ten scores.
                self.assertTrue(all(widget.value is None for widget in score_widgets(app)))
                self.assertEqual(len(app.radio), 1)  # Viewer display only.
                next(b for b in app.button if b.label == "Save assessment").click().run()
                self.assertTrue(app.error)
                with closing(original_connect(path)) as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM clinical_scores").fetchone()[0], 0)
                for widget in score_widgets(app):
                    widget.set_value(4)
                app.run()
                self.assertEqual(app.metric[0].value, "40 / 50")
                app.text_area[0].set_value("Clinical score comment.").run()
                next(b for b in app.button if b.label == "Save assessment").click().run()
                self.assertFalse(app.error)
                with closing(original_connect(path)) as db:
                    self.assertEqual(db.execute("SELECT total_score, comment FROM clinical_scores").fetchone(),
                                     (40, "Clinical score comment."))
                # Preserve an unsaved score draft while navigating away and back.
                score_widgets(app)[0].set_value(5).run()
                app.sidebar.selectbox[0].set_value("CASE-002").run()
                self.assertTrue(all(widget.value is None for widget in score_widgets(app)))
                app.sidebar.selectbox[0].set_value("CASE-001").run()
                self.assertEqual(score_widgets(app)[0].value, 5)
                self.assertEqual(app.metric[0].value, "41 / 50")
                app.sidebar.text_input[0].set_value("other-score-reviewer").run()
                self.assertTrue(all(widget.value is None for widget in score_widgets(app)))
                self.assertEqual(app.text_area[0].value, "")
                self.assertFalse(app.exception)


if __name__ == "__main__":
    unittest.main()
