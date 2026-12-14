"""GET /api/auth/config hands the web app the Google client ID from the server environment.

Run: python -m unittest discover -s tests
"""
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from app.main_api import app
from app.services import auth_service


class AuthConfigTest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_returns_client_id_without_sign_in(self):
        with mock.patch.object(auth_service, "GOOGLE_CLIENT_ID", "123-abc.apps.googleusercontent.com"):
            res = self.client.get("/api/auth/config")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"google_client_id": "123-abc.apps.googleusercontent.com"})

    def test_null_when_not_configured(self):
        with mock.patch.object(auth_service, "GOOGLE_CLIENT_ID", ""):
            res = self.client.get("/api/auth/config")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json(), {"google_client_id": None})


if __name__ == "__main__":
    unittest.main()
