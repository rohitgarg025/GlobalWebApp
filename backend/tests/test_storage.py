"""File storage: the same behaviour on local disk and on S3 (a pretend one, from moto), and a whole contract
run with its files on S3.

Run: python -m unittest discover -s tests     (the S3 tests need requirements-dev.txt)
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.services import storage
from app.services.contracts import jobs
from tests import test_contracts_api as contracts_api      # the module: importing the class would run its tests twice

try:
    from moto import mock_aws
except ImportError:
    mock_aws = None

BUCKET = "test-files"
S3_ENV = {"S3_BUCKET": BUCKET, "S3_REGION": "ap-south-1", "AWS_ACCESS_KEY_ID": "x", "AWS_SECRET_ACCESS_KEY": "x"}


def start_s3(case):
    """Pretend S3 for one test."""
    for p in (mock_aws(), mock.patch.dict(os.environ, S3_ENV)):
        p.start()
        case.addCleanup(p.stop)
    storage._client.cache_clear()
    case.addCleanup(storage._client.cache_clear)
    storage._client().create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "ap-south-1"})


def keys():
    return sorted(o["Key"] for o in storage._client().list_objects_v2(Bucket=BUCKET).get("Contents", []))


class LocalStoreTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.store = storage.Store("area", lambda: self.tmp / "root")
        self.use_backend()

    def use_backend(self):
        p = mock.patch.dict(os.environ, {"S3_BUCKET": ""})
        p.start()
        self.addCleanup(p.stop)

    def put(self, key, data=b"data"):
        (self.tmp / "src").write_bytes(data)
        self.store.put_file(key, self.tmp / "src")

    def test_put_get_replace(self):
        self.put("jobs/1/a b – é.pdf", b"one")
        self.put("jobs/1/a b – é.pdf", b"two")
        self.assertEqual(self.store.get_file("jobs/1/a b – é.pdf", self.tmp / "out").read_bytes(), b"two")
        self.assertTrue(self.store.exists("jobs/1/a b – é.pdf"))
        self.assertFalse(self.store.exists("jobs/1"))

    def test_missing_file(self):
        self.assertFalse(self.store.exists("jobs/1/x"))
        self.assertEqual(self.store.list("jobs/1"), [])
        self.store.delete("jobs/1/x")
        self.store.delete_folder("jobs/1")
        with self.assertRaises(FileNotFoundError):
            self.store.get_file("jobs/1/x", self.tmp / "out")
        with self.assertRaises(FileNotFoundError):
            self.store.response("jobs/1/x", "text/plain")

    def test_list_and_delete_stay_in_the_folder(self):
        for k in ("jobs/1/a", "jobs/1/sub/b", "jobs/12/c"):      # 12 also starts with "1"
            self.put(k)
        self.assertEqual(self.store.list("jobs/1"), ["jobs/1/a", "jobs/1/sub/b"])
        self.store.delete("jobs/1/a")
        self.assertEqual(self.store.list("jobs/1"), ["jobs/1/sub/b"])
        self.store.delete_folder("jobs/1/")
        self.assertEqual(self.store.list("jobs"), ["jobs/12/c"])
        for bad in ("", "/"):
            with self.assertRaises(ValueError):
                self.store.delete_folder(bad)


@unittest.skipUnless(mock_aws, "needs requirements-dev.txt")
class S3StoreTests(LocalStoreTests):
    def use_backend(self):
        start_s3(self)

    def test_area_is_the_prefix_and_disk_is_unused(self):
        self.put("jobs/1/a")
        self.assertEqual(keys(), ["area/jobs/1/a"])
        self.assertFalse((self.tmp / "root").exists())

    def test_large_file_and_many_files(self):
        big = os.urandom(9 * 1024 * 1024)       # sent in parts
        self.put("jobs/1/big", big)
        self.assertEqual(self.store.get_file("jobs/1/big", self.tmp / "out").read_bytes(), big)
        for i in range(1001):                   # more than one page of a listing or a delete
            storage._client().put_object(Bucket=BUCKET, Key=f"area/jobs/2/{i}", Body=b"")
        self.assertEqual(len(self.store.list("jobs/2")), 1001)
        self.store.delete_folder("jobs/2")
        self.assertEqual(keys(), ["area/jobs/1/big"])

    def test_other_errors_are_not_reported_as_missing(self):
        from botocore.exceptions import ClientError
        denied = ClientError({"Error": {"Code": "403", "Message": "Forbidden"}}, "HeadObject")
        s3 = mock.Mock(**{f"{m}.side_effect": denied for m in ("head_object", "get_object", "download_file")})
        with mock.patch.object(storage, "_client", return_value=s3):
            for call in (lambda: self.store.exists("a"), lambda: self.store.get_file("a", self.tmp / "out"),
                         lambda: self.store.response("a", "text/plain")):
                self.assertRaises(ClientError, call)


@unittest.skipUnless(mock_aws, "needs requirements-dev.txt")
class ContractsOnS3Tests(unittest.TestCase):
    """Reuses the setup of the contracts tests, with the files on S3."""

    @classmethod
    def setUpClass(cls):
        cls.api = contracts_api.ContractsApiTests()
        contracts_api.ContractsApiTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        contracts_api.ContractsApiTests.tearDownClass()

    def setUp(self):
        start_s3(self)
        self.api.setUp()
        self.addCleanup(self.api.tearDown)

    def test_run_download_delete(self):
        job = self.api.client.get(f"/api/contracts/jobs/{self.api.start().json()['id']}").json()
        self.assertEqual(job["status"], "done", job.get("error"))
        base = f"contracts/jobs/{job['id']}"
        self.assertEqual(keys(), [f"{base}/fields.xlsx", f"{base}/input/Work order.docx", f"{base}/result.json"])

        x = self.api.client.get(job["excel"])
        self.assertEqual(x.status_code, 200)
        self.assertTrue(x.content.startswith(b"PK"))
        self.assertEqual(int(x.headers["content-length"]), len(x.content))
        self.assertIn("Work order - extracted fields.xlsx", x.headers["content-disposition"])

        jobs.store.delete(jobs.file_key(job["id"], jobs.EXCEL))
        self.assertEqual(self.api.client.get(job["excel"]).status_code, 404)

        self.assertEqual(self.api.client.delete(f"/api/contracts/jobs/{job['id']}").status_code, 204)
        self.assertEqual(keys(), [])

    def test_rejected_upload_leaves_nothing(self):
        self.assertEqual(self.api.start(data=b"").status_code, 400)
        self.assertEqual(keys(), [])


if __name__ == "__main__":
    unittest.main()
