"""Phase 1 security controls: dev-login gating, secrets, CORS, RBAC, rate limits."""

import inspect
import json
import os
import shutil
import socket
import tempfile
import unittest
from unittest.mock import patch

import requests
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.db.models  # noqa: F401 — registers models
from app.db.database import Base, get_db
from app.db.models import AuthRole, AuthUser
from app.main_api import app
from app.routers.auth import router as auth_router
from app.services import auth_service
from app.services.app_config import resolve_allowed_origins
from app.services.auth_deps import get_current_user, get_current_user_modules
from app.services.modules import ALL_MODULES, MODULE_USER_MANAGEMENT
from app.services.rate_limit import RateLimiter, reset_rate_limits

ADMIN_MODULES = json.dumps(ALL_MODULES)
GUEST_MODULES = json.dumps(["report_transformer"])
UM_MODULES = json.dumps([MODULE_USER_MANAGEMENT])


class AuthSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        engine = create_engine(f"sqlite:///{cls.tmp}/test.db", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        cls.Session = sessionmaker(bind=engine, autoflush=False)

        def db():
            s = cls.Session()
            try:
                yield s
            finally:
                s.close()

        with cls.Session() as s:
            s.add_all([
                AuthRole(id=1, name="admin", modules=ADMIN_MODULES, is_system=True),
                AuthRole(id=2, name="guest", modules=GUEST_MODULES, is_system=True),
                AuthRole(id=3, name="user_admin", modules=UM_MODULES, is_system=False),
                AuthUser(id=1, email="admin@example.com", display_name="Admin", role_id=1),
                AuthUser(id=2, email="guest@example.com", display_name="Guest", role_id=2),
                AuthUser(id=3, email="manager@example.com", display_name="Manager", role_id=3),
            ])
            s.commit()

        cls.admin = AuthUser(id=1, email="admin@example.com", role_id=1)
        cls.user_admin = AuthUser(id=3, email="manager@example.com", role_id=3)
        app.dependency_overrides[get_db] = db
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        app.dependency_overrides.clear()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        reset_rate_limits()
        with self.Session() as s:
            s.query(AuthUser).filter(AuthUser.id == 2).update({"role_id": 2})
            s.commit()

    def tearDown(self):
        app.dependency_overrides.pop(get_current_user, None)
        app.dependency_overrides.pop(get_current_user_modules, None)

    def as_user(self, user, modules):
        app.dependency_overrides[get_current_user] = lambda: user
        app.dependency_overrides[get_current_user_modules] = lambda: modules

    # dev login ------------------------------------------------------------

    def test_dev_login_disabled_by_default(self):
        with patch.dict(os.environ, {"APP_ENV": "development", "ENABLE_DEV_LOGIN": ""}, clear=False):
            res = self.client.post("/api/auth/dev-login", json={})
        self.assertEqual(res.status_code, 403)

    def test_dev_login_enabled_only_in_development(self):
        env = {
            "APP_ENV": "development",
            "ENABLE_DEV_LOGIN": "1",
            "DEV_LOGIN_EMAIL": "dev@example.com",
            "DISABLE_DEV_LOGIN": "",
            "FLY_APP_NAME": "",
            "AUTH_SECRET_KEY": "test-secret-key-0123456789abcdef",
        }
        with patch.dict(os.environ, env, clear=False):
            ok = self.client.post("/api/auth/dev-login", json={"email": "dev@example.com"})
            self.assertEqual(ok.status_code, 200, ok.text)
            self.assertEqual(ok.json()["user"]["role"], "guest")
            bad = self.client.post("/api/auth/dev-login", json={"email": "other@example.com"})
            self.assertEqual(bad.status_code, 403)

    def test_dev_login_never_enabled_in_production(self):
        env = {"APP_ENV": "production", "ENABLE_DEV_LOGIN": "1", "AUTH_SECRET_KEY": "x" * 40}
        with patch.dict(os.environ, env, clear=False):
            self.assertFalse(auth_service.dev_login_enabled())
            res = self.client.post("/api/auth/dev-login", json={})
        self.assertEqual(res.status_code, 403)

    def test_dev_login_never_enabled_on_fly_even_if_app_env_dev(self):
        env = {"APP_ENV": "development", "FLY_APP_NAME": "demo", "ENABLE_DEV_LOGIN": "1"}
        with patch.dict(os.environ, env, clear=False):
            self.assertFalse(auth_service.dev_login_enabled())

    # secrets --------------------------------------------------------------

    def test_auth_secret_required_in_production(self):
        with patch.dict(os.environ, {"APP_ENV": "production", "AUTH_SECRET_KEY": ""}, clear=True):
            with self.assertRaises(auth_service.AuthConfigError):
                auth_service.auth_secret_key()

    def test_auth_secret_min_length_in_production(self):
        with patch.dict(os.environ, {"APP_ENV": "production", "AUTH_SECRET_KEY": "short"}, clear=True):
            with self.assertRaises(auth_service.AuthConfigError):
                auth_service.auth_secret_key()

    def test_auth_secret_dev_fallback_allowed(self):
        with patch.dict(os.environ, {"APP_ENV": "development", "AUTH_SECRET_KEY": ""}, clear=True):
            self.assertTrue(auth_service.auth_secret_key())

    # CORS ------------------------------------------------------------------

    def test_cors_requires_explicit_origins_in_production(self):
        with patch.dict(os.environ, {"APP_ENV": "production", "ALLOWED_ORIGINS": ""}, clear=True):
            with self.assertRaises(RuntimeError):
                resolve_allowed_origins()

    def test_cors_rejects_wildcard_in_production(self):
        with patch.dict(os.environ, {"APP_ENV": "production", "ALLOWED_ORIGINS": "*"}, clear=True):
            with self.assertRaises(RuntimeError):
                resolve_allowed_origins()

    def test_cors_explicit_origins(self):
        with patch.dict(
            os.environ,
            {"APP_ENV": "production", "ALLOWED_ORIGINS": "https://app.example.com, https://admin.example.com"},
            clear=True,
        ):
            self.assertEqual(
                resolve_allowed_origins(),
                ["https://app.example.com", "https://admin.example.com"],
            )

    def test_cors_dev_defaults_to_local_origins(self):
        with patch.dict(os.environ, {}, clear=True):
            origins = resolve_allowed_origins()
        self.assertIn("http://localhost:8080", origins)
        self.assertNotIn("*", origins)

    # open signup -------------------------------------------------------------

    def test_allowlisted_google_user_becomes_admin_on_first_sign_in(self):
        with patch(
            "app.services.auth_service.verify_google_token",
            return_value={"email": "boss@example.com", "name": "Boss", "picture": None},
        ), patch("app.services.auth_service.admin_allowlist", return_value={"boss@example.com"}):
            res = self.client.post("/api/auth/google", json={"id_token": "token"})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertIn("token", res.json())
        self.assertEqual(res.json()["user"]["role"], "admin")

    def test_any_verified_google_user_signs_up_as_guest_with_no_projects(self):
        with patch(
            "app.services.auth_service.verify_google_token",
            return_value={"email": "newcomer@example.com", "name": "New", "picture": None},
        ), patch("app.services.auth_service.admin_allowlist", return_value={"admin@example.com"}):
            res = self.client.post("/api/auth/google", json={"id_token": "token"})
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()
        self.assertIn("token", body)
        self.assertEqual(body["user"]["role"], "guest")
        self.assertEqual(body["user"]["projects"], [])
        with self.Session() as s:
            self.assertIsNotNone(s.query(AuthUser).filter(AuthUser.email == "newcomer@example.com").first())

    def test_allowlist_email_normalization(self):
        with patch("app.services.auth_service.admin_allowlist", return_value={"user@example.com"}):
            self.assertTrue(auth_service.is_allowlisted("  User@Example.COM  "))
            self.assertFalse(auth_service.is_allowlisted("other@example.com"))

    def test_admin_allowlist_reads_admin_emails_env(self):
        with patch.dict(os.environ, {"ADMIN_EMAILS": " A@Example.com, b@example.com ;c@example.com,, "}):
            self.assertEqual(
                auth_service.admin_allowlist(),
                {"a@example.com", "b@example.com", "c@example.com"},
            )
        with patch.dict(os.environ, {"ADMIN_EMAILS": ""}):
            self.assertEqual(auth_service.admin_allowlist(), set())

    # rate limiting ----------------------------------------------------------

    def test_rate_limiter_blocks_after_limit(self):
        limiter = RateLimiter()
        self.assertTrue(limiter.allow("scope:ip", 2, 60)[0])
        self.assertTrue(limiter.allow("scope:ip", 2, 60)[0])
        allowed, retry_after = limiter.allow("scope:ip", 2, 60)
        self.assertFalse(allowed)
        self.assertGreater(retry_after, 0)

    # Google token verification --------------------------------------------

    def test_google_token_requires_client_id(self):
        with patch.dict(os.environ, {"GOOGLE_CLIENT_ID": ""}, clear=False):
            with self.assertRaises(auth_service.AuthError):
                auth_service.verify_google_token("token")

    def test_google_token_maps_verification_errors_to_auth_error(self):
        with patch.dict(os.environ, {"GOOGLE_CLIENT_ID": "client-id"}, clear=False):
            with patch(
                "app.services.auth_service.google_id_token.verify_oauth2_token",
                side_effect=ValueError("bad token"),
            ):
                with self.assertRaises(auth_service.AuthError):
                    auth_service.verify_google_token("token")

    def test_google_unreachable_is_reported_as_such(self):
        with patch.dict(os.environ, {"GOOGLE_CLIENT_ID": "client-id"}, clear=False):
            with patch("requests.Session.request", side_effect=requests.ConnectTimeout("slow")) as call:
                with self.assertRaisesRegex(auth_service.AuthError, "Could not reach Google"):
                    auth_service.verify_google_token("token")
        # IPv4 first, then the default transport, both with the short timeout
        self.assertEqual(call.call_count, 2)
        for c in call.call_args_list:
            self.assertEqual(c.kwargs["timeout"], auth_service.GOOGLE_TIMEOUT_SECONDS)

    def test_google_request_skips_ipv6_addresses(self):
        tried = []

        def fake_connect(sock, address):
            tried.append(sock.family)
            raise OSError("no network in tests")

        addresses = [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("2001:db8::1", 443, 0, 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 443)),
        ]
        with requests.Session() as session, \
                patch("urllib3.util.connection.socket.getaddrinfo", return_value=addresses), \
                patch("socket.socket.connect", fake_connect):
            session.trust_env = False
            session.mount("https://", auth_service._IPv4Adapter())
            with self.assertRaises(requests.ConnectionError):
                session.get("https://example.com", timeout=1)
        self.assertEqual(tried, [socket.AF_INET])

    def test_google_sign_in_does_not_block_the_event_loop(self):
        route = next(r for r in auth_router.routes if r.path == "/api/auth/google")
        self.assertFalse(inspect.iscoroutinefunction(route.endpoint))

    def test_google_token_requires_verified_email(self):
        with patch.dict(os.environ, {"GOOGLE_CLIENT_ID": "client-id"}, clear=False):
            with patch(
                "app.services.auth_service.google_id_token.verify_oauth2_token",
                return_value={"email": "user@example.com", "email_verified": False},
            ):
                with self.assertRaises(auth_service.AuthError):
                    auth_service.verify_google_token("token")

    # RBAC ------------------------------------------------------------------

    def test_user_management_cannot_assign_admin_role(self):
        self.as_user(self.user_admin, [MODULE_USER_MANAGEMENT])
        res = self.client.put("/api/users/2/role", json={"role_id": 1})
        self.assertEqual(res.status_code, 403)

    def test_user_management_cannot_create_role(self):
        self.as_user(self.user_admin, [MODULE_USER_MANAGEMENT])
        res = self.client.post("/api/roles", json={"name": "power", "modules": ALL_MODULES})
        self.assertEqual(res.status_code, 403)

    def test_admin_can_assign_non_self_role(self):
        self.as_user(self.admin, ALL_MODULES)
        res = self.client.put("/api/users/2/role", json={"role_id": 3})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["role"], "user_admin")

    def test_admin_cannot_change_own_role(self):
        self.as_user(self.admin, ALL_MODULES)
        res = self.client.put("/api/users/1/role", json={"role_id": 2})
        self.assertEqual(res.status_code, 422)

    # ADMIN_EMAILS users always stay admin --------------------------------

    def test_admin_emails_user_role_cannot_be_changed(self):
        self.as_user(self.admin, ALL_MODULES)
        with patch.dict(os.environ, {"ADMIN_EMAILS": "guest@example.com"}):
            res = self.client.put("/api/users/2/role", json={"role_id": 3})
            self.assertEqual(res.status_code, 422, res.text)
            self.assertIn("ADMIN_EMAILS", res.json()["detail"])
            # assigning admin itself is still allowed
            ok = self.client.put("/api/users/2/role", json={"role_id": 1})
            self.assertEqual(ok.status_code, 200, ok.text)
            self.assertTrue(ok.json()["admin_locked"])

    def test_role_can_change_once_removed_from_admin_emails(self):
        self.as_user(self.admin, ALL_MODULES)
        with self.Session() as s:
            s.query(AuthUser).filter(AuthUser.id == 2).update({"role_id": 1})
            s.commit()
        with patch.dict(os.environ, {"ADMIN_EMAILS": "someone-else@example.com"}):
            res = self.client.put("/api/users/2/role", json={"role_id": 3})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["role"], "user_admin")
        self.assertFalse(res.json()["admin_locked"])

    def test_admin_emails_user_is_made_admin_again_on_sign_in(self):
        with patch(
            "app.services.auth_service.verify_google_token",
            return_value={"email": "guest@example.com", "name": "Guest", "picture": None},
        ), patch.dict(os.environ, {"ADMIN_EMAILS": "guest@example.com"}):
            res = self.client.post("/api/auth/google", json={"id_token": "token"})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()["user"]["role"], "admin")

    def test_sync_env_admins_promotes_existing_users(self):
        with patch.dict(os.environ, {"ADMIN_EMAILS": "Guest@Example.com"}), self.Session() as s:
            self.assertEqual(auth_service.sync_env_admins(s), 1)
            self.assertEqual(s.get(AuthUser, 2).role_id, 1)
            self.assertEqual(auth_service.sync_env_admins(s), 0)

    def test_ensure_env_admin_restores_admin_role(self):
        with patch.dict(os.environ, {"ADMIN_EMAILS": "guest@example.com"}), self.Session() as s:
            user = s.get(AuthUser, 2)
            self.assertTrue(auth_service.ensure_env_admin(s, user))
            self.assertEqual(user.role_id, 1)
        with patch.dict(os.environ, {"ADMIN_EMAILS": ""}), self.Session() as s:
            s.query(AuthUser).filter(AuthUser.id == 2).update({"role_id": 2})
            s.commit()
            self.assertFalse(auth_service.ensure_env_admin(s, s.get(AuthUser, 2)))


if __name__ == "__main__":
    unittest.main()
