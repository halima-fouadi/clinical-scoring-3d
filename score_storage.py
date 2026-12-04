"""Private Drive score file. Never accesses the other app's response file."""
from drive_storage import API, DriveStorage
from scoring import RESULTS_FILENAME, decode_rows, encode_rows, validate_record


class DriveScores(DriveStorage):
    def read(self):
        metadata = self.find(self.results_folder, RESULTS_FILENAME)
        with self.request("GET", f"{API}/{metadata['id']}",
                          params={"alt": "media", "supportsAllDrives": "true"}) as response:
            return metadata["id"], decode_rows(response.content)

    def reviewer_rows(self, reviewer):
        with self.lock:
            _, rows = self.read()
        return sorted((row for row in rows if row["reviewer_id"] == reviewer), key=lambda row: row["case_id"])

    def save(self, row):
        row = validate_record(row)
        with self.lock:
            file_id, rows = self.read()
            rows = [old for old in rows if (old["reviewer_id"], old["case_id"]) !=
                    (row["reviewer_id"], row["case_id"])]
            rows.append(row)
            with self.request("PATCH", f"https://www.googleapis.com/upload/drive/v3/files/{file_id}",
                              params={"uploadType": "media", "supportsAllDrives": "true"},
                              headers={"Content-Type": "text/csv; charset=utf-8"}, data=encode_rows(rows)):
                pass
