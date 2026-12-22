"""File storage: S3 when S3_BUCKET is set (production), otherwise a local folder (development and tests).

Each module makes one Store for its area and names files by key ("jobs/<id>/fields.xlsx"):

    store = Store("contracts", lambda: settings.data_dir)
    store.put_file(key, path)       upload a finished file
    store.get_file(key, path)       download it to a local path
    store.response(key, ...)        send it to the browser

On S3 the object is <area>/<key>; on disk the file is <local folder>/<key>, so a module's existing folder can
be copied to S3 as it is. Code that needs real files (DWG tools, Excel writers) works in a
tempfile.TemporaryDirectory() and puts the results here when they are complete.

A missing file raises FileNotFoundError from both kinds of storage. These calls block: from an `async def`,
use `run_in_threadpool`.
"""
from __future__ import annotations

import os
import shutil
import uuid
from collections.abc import Callable, Iterator
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from fastapi import Response
from fastapi.responses import FileResponse, StreamingResponse

CHUNK = 1024 * 1024


@lru_cache(maxsize=1)
def _client():
    """One shared client (they are thread-safe). On the server the credentials come from its IAM role."""
    import boto3
    return boto3.client("s3", region_name=os.getenv("S3_REGION") or None)


def _missing(exc) -> bool:
    return exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound")


class _Local:
    def __init__(self, root: Path):
        self.root = root

    def put_file(self, key: str, path: Path) -> None:
        dest = self.root / key
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.parent / f".{uuid.uuid4().hex}.part"
        try:
            shutil.copyfile(path, part)
            part.replace(dest)      # only a complete file ever appears at `dest`
        finally:
            part.unlink(missing_ok=True)

    def get_file(self, key: str, path: Path) -> None:
        shutil.copyfile(self.root / key, path)

    def exists(self, key: str) -> bool:
        return (self.root / key).is_file()

    def list(self, folder: str) -> list[str]:
        return sorted(p.relative_to(self.root).as_posix() for p in (self.root / folder).rglob("*") if p.is_file())

    def delete(self, key: str) -> None:
        (self.root / key).unlink(missing_ok=True)

    def delete_folder(self, folder: str) -> None:
        if (self.root / folder).exists():
            shutil.rmtree(self.root / folder)

    def response(self, key: str, media_type: str, headers: dict | None) -> Response:
        if not self.exists(key):
            raise FileNotFoundError(key)
        return FileResponse(self.root / key, media_type=media_type, headers=headers)


class _S3:
    def __init__(self, bucket: str, area: str):
        self.bucket, self.prefix = bucket, f"{area}/"

    def put_file(self, key: str, path: Path) -> None:
        _client().upload_file(str(path), self.bucket, self.prefix + key)    # big files go up in parts

    def get_file(self, key: str, path: Path) -> None:
        from botocore.exceptions import ClientError
        try:
            _client().download_file(self.bucket, self.prefix + key, str(path))
        except ClientError as exc:
            if _missing(exc):
                raise FileNotFoundError(key) from exc
            raise

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError
        try:
            _client().head_object(Bucket=self.bucket, Key=self.prefix + key)
            return True
        except ClientError as exc:
            if _missing(exc):
                return False
            raise

    def list(self, folder: str) -> list[str]:
        pages = _client().get_paginator("list_objects_v2").paginate(
            Bucket=self.bucket, Prefix=f"{self.prefix}{folder}/")
        return sorted(o["Key"].removeprefix(self.prefix) for page in pages for o in page.get("Contents", []))

    def delete(self, key: str) -> None:
        _client().delete_object(Bucket=self.bucket, Key=self.prefix + key)

    def delete_folder(self, folder: str) -> None:
        keys = self.list(folder)
        for i in range(0, len(keys), 1000):     # S3 takes at most 1000 per request
            r = _client().delete_objects(Bucket=self.bucket, Delete={
                "Quiet": True, "Objects": [{"Key": self.prefix + k} for k in keys[i:i + 1000]]})
            if r.get("Errors"):
                raise RuntimeError(f"S3 could not delete {len(r['Errors'])} file(s) in {folder}: {r['Errors'][0]}")

    def response(self, key: str, media_type: str, headers: dict | None) -> Response:
        from botocore.exceptions import ClientError
        try:
            obj = _client().get_object(Bucket=self.bucket, Key=self.prefix + key)
        except ClientError as exc:
            if _missing(exc):
                raise FileNotFoundError(key) from exc
            raise

        def body() -> Iterator[bytes]:
            with closing(obj["Body"]) as stream:
                yield from stream.iter_chunks(CHUNK)

        return StreamingResponse(body(), media_type=media_type,
                                 headers={**(headers or {}), "Content-Length": str(obj["ContentLength"])})


class Store:
    """One module's files. Where they go is decided on each call, so tests can change the settings."""

    def __init__(self, area: str, local_root: Callable[[], Path]):
        self.area, self._local_root = area, local_root

    def _backend(self) -> _Local | _S3:
        bucket = os.getenv("S3_BUCKET")
        return _S3(bucket, self.area) if bucket else _Local(Path(self._local_root()))

    @staticmethod
    def _folder(folder: str) -> str:
        folder = folder.strip("/")
        if not folder:      # never list or delete a whole area by mistake
            raise ValueError("folder is empty")
        return folder

    def put_file(self, key: str, path: Path | str) -> None:
        """Store a copy of the local file `path`, replacing any earlier one."""
        self._backend().put_file(key, Path(path))

    def get_file(self, key: str, path: Path | str) -> Path:
        """Download to `path` (its folder must exist) and return it."""
        self._backend().get_file(key, Path(path))
        return Path(path)

    def exists(self, key: str) -> bool:
        return self._backend().exists(key)

    def list(self, folder: str) -> list[str]:
        """Keys of every file under a folder, including its subfolders."""
        return self._backend().list(self._folder(folder))

    def delete(self, key: str) -> None:
        """Delete one file; fine if it is already gone."""
        self._backend().delete(key)

    def delete_folder(self, folder: str) -> None:
        """Delete everything under a folder; fine if it is already gone."""
        self._backend().delete_folder(self._folder(folder))

    def response(self, key: str, media_type: str, headers: dict | None = None) -> Response:
        """An HTTP response that streams the file."""
        return self._backend().response(key, media_type, headers)
