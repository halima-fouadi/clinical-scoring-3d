"""Shared private Drive file download transport for the scoring application."""
from __future__ import annotations
import hashlib
import os
import threading
import uuid
from pathlib import Path
API = 'https://www.googleapis.com/drive/v3/files'

class DriveStorage:
    def __init__(self, account: dict, cases_folder: str, results_folder: str, cache: Path):
        self.account = dict(account)
        self.account["private_key"] = self.account["private_key"].replace("\\n", "\n")
        self.cases_folder = cases_folder
        self.results_folder = results_folder
        self.cache = cache / cases_folder
        self.lock = threading.RLock()
        self.download_lock = threading.RLock()
        self.local = threading.local()
        self.folders: dict[str, str] = {}

    def session(self):
        # A separate HTTP session per thread avoids sharing requests sessions.
        if not hasattr(self.local, "session"):
            from google.oauth2.service_account import Credentials
            from google.auth.transport.requests import AuthorizedSession
            credentials = Credentials.from_service_account_info(
                self.account, scopes=["https://www.googleapis.com/auth/drive"])
            self.local.session = AuthorizedSession(credentials)
        return self.local.session

    def request(self, method: str, url: str, **kwargs):
        response = self.session().request(method, url, timeout=(20, 180), **kwargs)
        if not response.ok:
            # Do not expose credentials, downloaded content or private URLs in the UI.
            status = response.status_code
            response.close()
            raise RuntimeError(f"Google Drive HTTP {status}. Check folder sharing and Drive API access.")
        return response

    def find(self, folder: str, name: str, *, is_folder: bool = False) -> dict:
        def quote(value):
            return value.replace("\\", "\\\\").replace("'", "\\'")
        query = f"'{quote(folder)}' in parents and name='{quote(name)}' and trashed=false"
        if is_folder:
            query += " and mimeType='application/vnd.google-apps.folder'"
        items = []
        page = None
        while True:
            params = {"q": query, "fields": "nextPageToken,files(id,name,size,md5Checksum)",
                      "supportsAllDrives": "true", "includeItemsFromAllDrives": "true", "pageSize": 100}
            if page:
                params["pageToken"] = page
            with self.request("GET", API, params=params) as response:
                result = response.json()
            items.extend(result.get("files", []))
            page = result.get("nextPageToken")
            if not page:
                break
        if len(items) != 1:
            raise RuntimeError(f"Expected exactly one '{name}' in its Drive folder; found {len(items)}. "
                               "Check the folder IDs, sharing and uploaded files.")
        return items[0]

    def case_paths(self, row: dict[str, str]) -> tuple[str, str]:
        # Serialize cache population so parallel reviewers cannot read partial files.
        with self.download_lock:
            case = row["case_id"]
            if not case or Path(case).name != case or case in (".", "..") or "\\" in case:
                raise ValueError("Invalid case ID")
            paths = []
            for key in ("ct", "mask"):
                relative = Path(row[key])
                if relative.parts[:2] != ("cases", case) or len(relative.parts) != 3:
                    raise ValueError("Unexpected case path in cases.csv")
                target = self.cache / case / relative.name
                if not target.is_file():
                    if case not in self.folders:
                        self.folders[case] = self.find(self.cases_folder, case, is_folder=True)["id"]
                    metadata = self.find(self.folders[case], relative.name)
                    self.download(metadata, target)
                paths.append(str(target))
            return tuple(paths)

    def download(self, metadata: dict, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + "." + uuid.uuid4().hex + ".part")
        digest = hashlib.md5()
        size = 0
        try:
            with self.request("GET", f"{API}/{metadata['id']}",
                              params={"alt": "media", "supportsAllDrives": "true"}, stream=True) as response:
                with partial.open("wb") as output:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            output.write(chunk)
                            digest.update(chunk)
                            size += len(chunk)
            if size == 0 or ("size" in metadata and size != int(metadata["size"])):
                raise RuntimeError("Incomplete Drive download; please retry.")
            if metadata.get("md5Checksum") and digest.hexdigest() != metadata["md5Checksum"]:
                raise RuntimeError("Drive download checksum mismatch; please retry.")
            os.replace(partial, target)
        finally:
            partial.unlink(missing_ok=True)

