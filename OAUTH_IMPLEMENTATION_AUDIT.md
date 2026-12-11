# OAuth / OIDC Implementation Audit

**Repository:** `D:\Global\GlobalWebApp` (Global Buildestate Operating System)  
**Audit type:** Read-only code, configuration, database, infrastructure, and test inspection. No application source, configuration, database, or external system was modified.  
**Working tree reference:** commit `972e81d` (`main`), clean status at audit time.  
**Intended audience:** technical architect planning the next authentication/OAuth phase.

---

## 1. Executive summary

The application currently implements a **Google ID-token sign-in flow plus an application-issued JWT session and module-based RBAC**. It is **not** a complete OAuth 2.0 / OpenID Connect authorization-code implementation.

What exists:

- Flutter web renders a Google Identity Services (GIS) button through `google_sign_in_web`; non-web platforms use the `google_sign_in` plugin.
- The client obtains a Google **ID token** and posts it to `POST /api/auth/google`.
- The FastAPI backend verifies the ID token with `google-auth`, requires a verified email, finds or creates an `auth_users` row by email, assigns `admin` or `guest` role, and issues a 7-day HS256 JWT.
- Protected API routes authenticate the JWT via `Authorization: Bearer ...`, load the user from the database, and enforce module/admin checks.
- A separate `POST /api/auth/dev-login` endpoint issues the same kind of JWT without Google when `DISABLE_DEV_LOGIN` is not `1`.

Critical conclusions:

1. **Dev-login is enabled by default and can create an admin session.** This is the highest-risk finding. The backend only disables it when `DISABLE_DEV_LOGIN=1`; the frontend always renders the bypass button.
2. **Real Google sign-in is not configured in the repository.** The web client ID is a placeholder in `flutter_app/web/index.html`, `GOOGLE_CLIENT_ID` is optional in backend configuration, and no mobile client IDs / `serverClientId` were found.
3. **There is no server-side logout, session table, refresh token, token revocation, or provider subject storage.** The app JWT remains valid until expiry even after client sign-out.
4. **Authorization-code flow, callback handling, PKCE, state/nonce validation, and provider access/refresh token management are not implemented in application code.** Some are delegated to Google client SDKs for the chosen ID-token flow, but the app does not implement or verify them itself.
5. **Authentication tests are essentially absent.** Backend tests cover RBAC indirectly through dependency overrides; Flutter tests do not currently compile in the local VM test environment.

Overall assessment: the **Google ID-token sign-in slice is partially implemented and conceptually workable once configured**, but the **full OAuth/OIDC feature set is far from complete** and the current defaults are unsafe for production.

---

## 2. Technology stack

| Layer | Technology | Evidence |
|---|---|---|
| Frontend | Flutter / Dart | `flutter_app/pubspec.yaml`, `flutter_app/lib/main.dart` |
| Google sign-in client | `google_sign_in: ^6.3.0`, `google_sign_in_web: ^0.12.4` | `flutter_app/pubspec.yaml:41-42` |
| Client token storage | `shared_preferences: ^2.5.0` | `flutter_app/pubspec.yaml:43`, `flutter_app/lib/services/auth_service.dart:77-84,141-142,179-180,220-226` |
| Backend | FastAPI `0.115.0`, Uvicorn | `backend/requirements.txt:1-2`, `backend/Dockerfile:51` |
| OAuth/OIDC verification | `google-auth==2.35.0` | `backend/requirements.txt:12`, `backend/app/services/auth_service.py:10-11,42-44` |
| App JWT | `PyJWT==2.9.0`, HS256 | `backend/requirements.txt:14`, `backend/app/services/auth_service.py:30,100-109` |
| Database | SQLAlchemy `2.0.36`, Alembic; PostgreSQL when `DATABASE_URL` is set, otherwise SQLite | `backend/requirements.txt:9-10`, `backend/app/db/database.py:8-16,123-143` |
| Authorization | Custom module list + role name checks | `backend/app/services/modules.py`, `backend/app/services/auth_deps.py` |
| Deployment | AWS EC2/EBS/SSM/S3/CloudFront or Caddy direct mode; Fly.io alternate | `infra/aws/README.md`, `infra/aws/stack.yaml`, `backend/fly.toml` |

---

## 3. OAuth / OIDC implementation status matrix

Status values: **Fully implemented**, **Partially implemented**, **Not implemented**, **Implemented but potentially incorrect or insecure**, **Not applicable**.

| Feature | Status | Evidence | Notes |
|---|---|---|---|
| OAuth providers integrated | Partially implemented | Google only: `flutter_app/lib/services/auth_service.dart:45`, `backend/app/services/auth_service.py:37-54` | No Microsoft/GitHub/etc. Google client configuration is incomplete. |
| Supported OAuth flows / grant types | Partially implemented | ID-token credential flow only: `flutter_app/lib/services/auth_service.dart:157-167`, `backend/app/routers/auth.py:16-22` | No authorization-code, implicit, client-credentials, or refresh-token grant flow in app code. |
| Authorization endpoint | Not applicable / Not implemented | No backend authorization endpoint; GIS button handles Google interaction: `flutter_app/lib/widgets/google_sign_in_button_web.dart:6-13` | For the chosen ID-token flow the app does not need its own authorization endpoint, but no auth-code flow exists if one is required. |
| Callback / redirect URI handling | Not applicable / Partially delegated | No app callback route; GIS/FedCM returns credential to `onCurrentUserChanged`: `flutter_app/lib/services/auth_service.dart:69-74,152-168` | Internals of `google_sign_in_web` are delegated to Google; app-side callback validation is absent. |
| Authorization code exchange | Not implemented | No code exchange endpoint or `authorization_code` handling found | Not needed for ID-token flow; required if switching to auth-code + PKCE. |
| ID token handling and validation | Fully implemented with caveats | `google-auth` `verify_oauth2_token` with audience, issuer, expiry; requires `email_verified`: `backend/app/services/auth_service.py:37-54` | Only `ValueError` is caught; other `google.auth` exceptions may escape as 500s. |
| Access token management | Not implemented | Google access token is not requested/stored/used; only ID token is sent: `flutter_app/lib/services/auth_service.dart:157-167` | App JWT is the only access credential used by API clients. |
| Refresh token management | Not implemented | No refresh endpoint, no refresh token storage, no Google refresh token use: `backend/app/routers/auth.py:16-43`, `backend/app/db/models.py:21-29` | Session renewal is effectively re-login / GIS silent sign-in. |
| Token expiration and renewal | Partially implemented | App JWT `exp` enforced by `jwt.decode`: `backend/app/services/auth_service.py:100-122` | 7-day TTL; no refresh, no revocation, no server session. |
| User identity extraction | Partially implemented | Returns `email`, `name`, `picture`: `backend/app/services/auth_service.py:47-54` | Google `sub` is ignored; no provider subject stored. |
| Account mapping / login | Partially implemented | Find-or-create by lowercased email; admin bootstrap by `ADMIN_EMAILS`: `backend/app/services/auth_service.py:71-93` | Race possible on first concurrent login; email-only mapping; no account linking. |
| User registration through OAuth | Fully implemented for current model | New users default to `guest` unless email is in `ADMIN_EMAILS`: `backend/app/services/auth_service.py:75-84`, `backend/app/db/database.py:173-190` | Depends on roles existing; guest gets `report_transformer` only. |
| Session management | Implemented but potentially incorrect or insecure | Stateless JWT only; client stores token; no server session: `backend/app/services/auth_service.py:96-122`, `flutter_app/lib/services/auth_service.dart:76-84` | No logout endpoint, no revocation, no session table. |
| Logout | Partially implemented / insecure | Client clears local token and calls Google `signOut`: `flutter_app/lib/services/auth_service.dart:207-213` | Backend is not notified; JWT remains valid until expiry. |
| State parameter validation | Not implemented in app | No app-side state parameter; GIS plugin handles its own flow | For ID-token flow this is mostly delegated; unverified internals. Required if auth-code flow is added. |
| PKCE | Not applicable now / Not implemented | No PKCE code in app | Required for auth-code flow, especially public clients. |
| CSRF protection | Partially applicable | Bearer-token API is less CSRF-prone than cookies; GIS handles its own UI | No app-level state/nonce; token replay within lifetime is possible if leaked. |
| Role/permission assignment after auth | Fully implemented | Role/modules loaded per request; `require_module`, `require_admin`: `backend/app/services/auth_deps.py:26-60` | `ADMIN_EMAILS` bootstrap can override role on every login; `user_management` can assign admin role. |
| Integration with existing auth | Fully implemented for current design | OAuth users and dev-login users share the same `AuthUser`/JWT/RBAC path | No username/password auth exists. |
| Account linking / duplicate prevention | Partially implemented | `auth_users.email` is unique: `backend/app/db/models.py:21-29` | No provider+subject identity table; email changes create a new user. |
| Mobile/native support | Not implemented / unverified | `GoogleSignIn(scopes: ...)` has no `clientId`/`serverClientId`; no platform config found: `flutter_app/lib/services/auth_service.dart:45` | Likely fails or lacks ID token on non-web without configuration. |
| Web support | Partially implemented | GIS button code exists, but client ID is placeholder: `flutter_app/web/index.html:36`, `flutter_app/lib/widgets/google_sign_in_button_web.dart:6-13` | Cannot complete real sign-in until configured. |
| Automated auth tests | Not implemented | No dedicated tests for `/api/auth/google`, `/api/auth/dev-login`, JWT issue/decode, logout, refresh | Existing tests use dependency overrides for auth. |

---

## 4. Existing authentication architecture

### 4.1 What exists today

- **No username/password authentication** was found.
- **Authentication method:** Google ID token verification → app-issued JWT.
- **Session token:** HS256 JWT containing `sub` (user id), `email`, `iat`, `exp`; TTL is `TOKEN_TTL_DAYS = 7` (`backend/app/services/auth_service.py:96-113`).
- **Token validation:** `decode_session_token` verifies signature and expiry only; it does not check issuer, audience, token type, or a session id (`backend/app/services/auth_service.py:116-122`).
- **User lookup:** `get_current_user` parses `Bearer`, decodes JWT, converts `sub` to int, loads `AuthUser` by id (`backend/app/services/auth_deps.py:11-23`).
- **Authorization:** modules are stored as JSON on `AuthRole`; `get_current_user_modules` re-reads role per request; `require_module` and `require_admin` enforce access (`backend/app/services/auth_deps.py:26-60`, `backend/app/services/modules.py:6-30`).
- **OAuth-authenticated users receive the same permissions as dev-login users** because both paths call `provision_user`/`issue_session` and produce the same JWT shape.
- **Multiple authentication methods coexist:** Google sign-in and dev-login both issue app JWTs. Dev-login is a bypass, not a separate role system.
- **Account linking:** absent. Identity is email-only.

### 4.2 End-to-end flow actually implemented

```mermaid
flowchart TD
  subgraph Flutter["Flutter app"]
    A["AuthGate / SignInScreen"] --> B["AuthService.init()"]
    B --> C{"Stored JWT?"}
    C -- yes --> D["GET /api/auth/me"]
    C -- no --> E["Show SignInScreen"]
    E --> F["GoogleSignIn / GIS button"]
    F --> G["onCurrentUserChanged"]
    G --> H["account.authentication.idToken"]
    H --> I["POST /api/auth/google {id_token}"]
    D --> J["AuthUser + modules"]
    I --> K["Store JWT in SharedPreferences"]
    K --> J
    J --> L["AppShell / module UI"]
    L --> M["API services attach Bearer token"]
    M --> N["signOut() clears local token + Google session"]
  end

  subgraph Backend["FastAPI backend"]
    I --> O["auth.py POST /api/auth/google"]
    O --> P["auth_service.login()"]
    P --> Q["verify_google_token()"]
    Q --> R["google-auth verify_oauth2_token<br/>audience=GOOGLE_CLIENT_ID"]
    R --> S["provision_user(email)"]
    S --> T["issue_session() HS256 JWT, 7 days"]
    T --> U["LoginResponse {token, user}"]
    U --> K
    D --> V["get_current_user() Bearer -> JWT -> DB user"]
    M --> V
    V --> W["require_module / require_admin"]
    W --> X["Protected routers"]
  end

  subgraph Google["Google"]
    F --> Y["Google Identity Services / FedCM"]
    Y --> G
    R --> Z["Google certs + token verification"]
  end

  N -.->|"JWT remains valid until exp; no server logout"| T
```

### 4.3 Step-by-step trace against the requested lifecycle

| Step | Status | Implementation / gap |
|---|---|---|
| 1. User initiates OAuth login | Implemented | `SignInScreen` renders `buildGoogleSignInButton()`; non-web calls `AuthService.signInWithGoogle()` (`flutter_app/lib/screens/sign_in_screen.dart:84-98`, `flutter_app/lib/widgets/google_sign_in_button_stub.dart:6-11`). |
| 2. App redirects user to IdP | Not implemented as app redirect | GIS/FedCM handles the Google interaction inside the client; there is no app-controlled authorization URL (`flutter_app/lib/widgets/google_sign_in_button_web.dart:6-13`). |
| 3. IdP authenticates user | Delegated to Google | Google Identity Services / `google_sign_in` plugin handles authentication. |
| 4. Provider redirects back to app | Not an HTTP redirect to app | Credential returns through GIS/`onCurrentUserChanged`; no app callback route exists (`flutter_app/lib/services/auth_service.dart:69-74`). |
| 5. App validates callback | Delegated / not app-side | App does not validate a callback; it validates the resulting ID token on the backend (`backend/app/services/auth_service.py:37-54`). |
| 6. Authorization code exchanged for tokens | Not implemented | No authorization code is used; ID token is sent directly (`flutter_app/lib/services/auth_service.dart:157-167`). |
| 7. Tokens/user info validated | Implemented for ID token | Backend verifies signature, issuer, audience, expiry, and `email_verified` via `google-auth` (`backend/app/services/auth_service.py:41-49`). |
| 8. User account created/retrieved | Implemented | `provision_user` finds or creates by email and assigns role (`backend/app/services/auth_service.py:71-93`). |
| 9. Authenticated session established | Implemented but insecure | App JWT issued and stored client-side; no server session (`backend/app/services/auth_service.py:96-113`, `flutter_app/lib/services/auth_service.dart:76-84`). |
| 10. User accesses protected endpoints | Implemented | All API clients send `AuthService.authHeaders`; backend `get_current_user` + module/admin guards enforce access (`flutter_app/lib/services/api_service.dart:16-21`, `backend/app/services/auth_deps.py:11-60`). |
| 11. Token expiration/refresh handled | Partially implemented | JWT expiry enforced; no refresh token; client relies on stored JWT until 401/expiry then re-login (`backend/app/services/auth_service.py:116-122`, `flutter_app/lib/services/auth_service.dart:190-218`). |
| 12. User logs out | Partially implemented / insecure | Client clears stored token and Google sign-in; backend is not notified and JWT remains valid (`flutter_app/lib/services/auth_service.dart:207-213`). |

---

## 5. File-by-file implementation analysis

### 5.1 Backend authentication files

| File | Role | Findings |
|---|---|---|
| `backend/app/routers/auth.py` | Defines `POST /api/auth/google`, `POST /api/auth/dev-login`, `GET /api/auth/me` | `google_login` maps `AuthError` to 401 (`16-22`). `dev_login` is enabled unless `DISABLE_DEV_LOGIN=1`, accepts optional email, defaults to first `ADMIN_EMAILS` or `dev@local`, and provisions a real session (`25-37`). `me` returns current user (`40-43`). No logout/refresh/session endpoints. |
| `backend/app/services/auth_service.py` | Google verification, provisioning, JWT issue/decode, user serialization | `GOOGLE_CLIENT_ID` required at runtime (`16`, `39-40`). `AUTH_SECRET_KEY` falls back to random `secrets.token_hex(32)` with warning (`17-23`). `ADMIN_EMAILS` defaults to a hard-coded Gmail address (`24-28`). `verify_google_token` catches only `ValueError` (`41-46`). `provision_user` is email-only and can race on first insert (`71-93`). `issue_session` creates 7-day HS256 JWT (`96-113`). `decode_session_token` verifies signature/expiry only (`116-122`). |
| `backend/app/services/auth_deps.py` | FastAPI auth/RBAC dependencies | `get_current_user` requires `Bearer`, decodes JWT, loads user by `int(claims["sub"])` (`11-23`). `get_current_user_modules` re-reads role per request (`26-32`). `require_module` returns 403 when module missing (`35-47`). `require_admin` requires role name `admin` (`50-60`). |
| `backend/app/models/schemas.py` | Auth request/response models | `GoogleLoginRequest.id_token`, `AuthUserOut`, `LoginResponse` defined (`38-54`). No OAuth code/state/nonce fields. |
| `backend/app/db/models.py` | Auth tables | `AuthRole` has `name`, `modules` JSON text, `is_system` (`12-18`). `AuthUser` has unique lowercase `email`, `display_name`, `picture_url`, `role_id`, `created_at`, `last_login_at` (`21-29`). No provider id, refresh token, session id, or token revocation fields. |
| `backend/app/db/database.py` | Engine/session/init/seed | `DATABASE_URL` wins; otherwise SQLite at `DB_PATH` (`8-16`). `init_db` runs Alembic then `_seed_roles` (`123-143`). `_seed_roles` creates `guest` with `report_transformer` and `admin` with `ALL_MODULES`; it also resets `admin.modules` to `ALL_MODULES` on every startup (`173-190`). |
| `backend/alembic/versions/0001_baseline_schema.py` | Baseline schema | Creates `auth_roles` (`19-26`) and `auth_users` (`82-93`) with unique email. No later auth-specific migrations were found. |
| `backend/app/services/modules.py` | Module ids | Defines 10 module ids including `user_management`, `bbs_approve`, `drawing_register_delete` (`6-30`). |
| `backend/app/routers/users.py` | User/role management API | Entire router requires `MODULE_USER_MANAGEMENT` (`19-23`). `assign_role` prevents self-removal of `user_management` but does not prevent assigning the `admin` role (`48-68`). Role create/update/delete are module-gated, not admin-gated (`71-130`). |
| `backend/app/routers/projects.py` | Project/floor API | Reads use `get_current_user`; writes use `require_admin` (`29-138`). |
| `backend/app/routers/release_notes.py` | Release notes API | `GET /api/release-notes` requires `require_admin` (`24-26`). |
| `backend/app/main_api.py` | App factory, CORS, router inclusion | CORS defaults to `ALLOWED_ORIGINS=*` with all methods/headers (`41-50`). Routers are included; reports/qs are module-gated (`57-67`). `lifespan` calls `init_db()` (`24-31`). |
| `backend/.env.example` | Configuration template | Documents `AUTH_SECRET_KEY`, `GOOGLE_CLIENT_ID`, `ADMIN_EMAILS`, `DISABLE_DEV_LOGIN`, `ALLOWED_ORIGINS` (`9-14`). Values are blank. |
| `backend/requirements.txt` | Dependencies | `google-auth==2.35.0`, `PyJWT==2.9.0`, `fastapi==0.115.0`, `httpx==0.29.0` (`1-19`). |
| `backend/Dockerfile` / `backend/fly.toml` | Runtime | Uvicorn runs `app.main_api:app` (`Dockerfile:51`). Fly mounts `/data` and sets `DB_PATH=/data/app.db` (`fly.toml:11-20`). |

### 5.2 Frontend authentication files

| File | Role | Findings |
|---|---|---|
| `flutter_app/lib/services/auth_service.dart` | Central auth state | `GoogleSignIn(scopes: ['email','profile'])` with no `clientId`/`serverClientId` (`45`). `init()` listens to `onCurrentUserChanged`, restores stored JWT via `/api/auth/me`, then attempts non-web silent sign-in (`69-105`). `_loginWithGoogleAccount` requires `idToken` and posts it to `/api/auth/google` (`152-188`). `signInAsDevUser` posts to `/api/auth/dev-login` (`120-150`). `signOut` clears local session and calls Google `signOut` only (`207-213`). `handleUnauthorized` signs out on 401 (`215-218`). Token stored in `SharedPreferences` (`43`, `77-84`, `141-142`, `179-180`, `220-226`). |
| `flutter_app/lib/widgets/google_sign_in_button_web.dart` | Web GIS button | Uses `gsi_web.renderButton`; no client ID in widget config (`6-13`). Relies on meta tag / GIS configuration. |
| `flutter_app/lib/widgets/google_sign_in_button_stub.dart` | Non-web fallback | Button calls `AuthService.instance.signInWithGoogle()` (`6-11`). |
| `flutter_app/lib/screens/sign_in_screen.dart` | Sign-in UI | Always renders Google button and `_DevLoginButton` (`84-99`). Dev button label is "Skip — Enter as Dev / Admin" (`9-28`). New users are described as guests with report transformer access (`116-121`). |
| `flutter_app/lib/main.dart` | App gate | `AuthService.instance.init()` in `main`; `_AuthGate` shows splash until initialized, `SignInScreen` when unauthenticated, `AppShell` when authenticated (`6-8`, `46-67`). |
| `flutter_app/web/index.html` | Web bootstrap | `google-signin-client_id` meta is placeholder `YOUR_GOOGLE_CLIENT_ID.apps.googleusercontent.com` (`35-36`). |
| `flutter_app/pubspec.yaml` | Dependencies | `google_sign_in: ^6.3.0`, `google_sign_in_web: ^0.12.4`, `shared_preferences: ^2.5.0` (`41-43`). |
| `flutter_app/lib/services/api_service.dart` and other `*_api.dart` | API clients | `AuthService.authHeaders` used by 10 service files; `handleUnauthorized()` called on 401 in 11 places. No refresh logic. |

### 5.3 Infrastructure / configuration files

| File | Role | Findings |
|---|---|---|
| `infra/aws/README.md` | AWS/Fly setup | Documents SSM params `/gbe/AUTH_SECRET_KEY`, `/gbe/ANTHROPIC_API_KEY`, `/gbe/ADMIN_EMAILS`, `/gbe/ALLOWED_ORIGINS`; optional `/gbe/GOOGLE_CLIENT_ID` (`85-99`). Explicitly states dev login stays enabled unless `/gbe/DISABLE_DEV_LOGIN=1` (`99`). |
| `infra/aws/stack.yaml` | AWS stack/user data | Instance role can read `/gbe/*` SSM params (`303-310`). `run.sh` builds `/opt/gbe/app.env` from `/gbe/` parameters and runs Docker with `--env-file` (`397-416`). No hard-coded secrets found. |
| `backend/.env.example` | Local config template | Auth env vars documented but blank (`9-14`). |
| `backend/fly.toml` | Fly config | Persistent `/data` mount; `DB_PATH=/data/app.db`; no auth env defaults (`11-20`). Secrets must be set via `fly secrets`. |

---

## 6. Issue and vulnerability register

Statuses: **Confirmed** = verified in code/execution path; **Potential** = plausible risk requiring configuration/runtime confirmation.

| Issue ID | Severity | Status | Component | File and location | Problem | Evidence | Impact | Suggested direction |
|---|---|---|---|---|---|---|---|---|
| AUTH-001 | Critical | Confirmed | Security / Backend / Frontend / Config | `backend/app/routers/auth.py:29-37`; `backend/app/services/auth_service.py:24-28,71-84`; `flutter_app/lib/screens/sign_in_screen.dart:9-28,98`; `infra/aws/README.md:99` | Dev-login bypass is enabled by default and can issue a JWT for an arbitrary email, including an `ADMIN_EMAILS` bootstrap admin. | Endpoint only rejects when `DISABLE_DEV_LOGIN=1`; email defaults to first `ADMIN_EMAILS` or `dev@local`; frontend always shows "Skip — Enter as Dev / Admin". | Unauthenticated remote user can obtain admin/module access if the endpoint is reachable. | Disable by default; require explicit opt-in env; remove hard-coded default admin email; gate UI behind config; never expose in production. |
| AUTH-002 | High | Confirmed | Config / Frontend / Backend | `flutter_app/web/index.html:36`; `backend/app/services/auth_service.py:16,39-40`; `flutter_app/lib/services/auth_service.dart:45`; `infra/aws/README.md:98` | Google client configuration is incomplete: web client ID is a placeholder, backend `GOOGLE_CLIENT_ID` is optional, and no mobile `clientId`/`serverClientId` exists. | Placeholder meta tag; backend returns 401 if `GOOGLE_CLIENT_ID` unset; `GoogleSignIn` has no client IDs. | Real Google sign-in cannot work until configured; mobile likely fails; backend rejects valid tokens if audience unset. | Inject web client ID at build/deploy; set backend `GOOGLE_CLIENT_ID`; configure iOS/Android credentials or restrict to web; fail fast on missing config. |
| AUTH-003 | High | Confirmed | Security / Backend | `backend/app/services/auth_service.py:96-122`; `backend/app/routers/auth.py:16-43`; `flutter_app/lib/services/auth_service.dart:207-213` | No server-side logout, session table, token revocation, or JWT denylist. | Only endpoints are google/dev-login/me; JWT is stateless HS256; `signOut` only clears client + Google. | Stolen or copied JWT remains valid until 7-day expiry even after sign-out. | Add session table/JTI denylist or short-lived access token + refresh token; implement logout endpoint. |
| AUTH-004 | Medium | Confirmed | Security / Backend | `backend/app/services/auth_service.py:16-23` | `AUTH_SECRET_KEY` falls back to a random per-process key. | Warning only; random key generated when env unset. | Sessions invalidate on restart; multi-instance deployments inconsistent; weak secret risk if misconfigured. | Require `AUTH_SECRET_KEY` in production; fail fast or refuse to issue tokens when unset. |
| AUTH-005 | Medium | Confirmed | Security / Backend | `backend/app/main_api.py:41-50` | CORS defaults to `*` with all methods/headers. | `ALLOWED_ORIGINS` default `*`; `allow_methods=["*"]`, `allow_headers=["*"]`. | Any origin can call the API if it obtains a token; increases CSRF/XSS blast radius. | Require explicit `ALLOWED_ORIGINS`; never use `*` in production; restrict methods/headers. |
| AUTH-006 | Medium | Confirmed | Backend / Database | `backend/app/services/auth_service.py:47-54,71-84`; `backend/app/db/models.py:21-29` | Account mapping is email-only; Google `sub` is ignored; no provider identity table. | `verify_google_token` returns only email/name/picture; `AuthUser` has unique email only. | Email changes create new users; cannot distinguish providers; account linking impossible. | Add `auth_identities(provider, subject, user_id)` or provider columns; map by provider+subject. |
| AUTH-007 | Medium | Confirmed | Backend | `backend/app/services/auth_service.py:73-81`; `backend/app/db/models.py:24` | First-login provisioning can race: query then insert under unique email. | `user = query...first()`; if None `db.add(user)`; unique constraint on email. | Concurrent first logins can produce `IntegrityError` → 500. | Use upsert/`INSERT ... ON CONFLICT` or catch `IntegrityError` and retry lookup. |
| AUTH-008 | Medium | Confirmed | Backend | `backend/app/services/auth_service.py:41-46` | `verify_google_token` catches only `ValueError`; `google-auth` can raise `GoogleAuthError`/transport errors. | `google.oauth2.id_token.verify_oauth2_token` uses `google_requests.Request()`; only `ValueError` mapped to `AuthError`. | Invalid/unreachable Google verification may return 500 instead of 401/503; availability/error-handling issue. | Catch `google.auth.exceptions.GoogleAuthError` and transport exceptions; map to 401/503 appropriately. |
| AUTH-009 | Medium | Confirmed | Frontend / Security | `flutter_app/lib/services/auth_service.dart:77-84,141-142,179-180,220-226` | JWT stored in `SharedPreferences` (web local storage). | Token read/written/removed via `SharedPreferences`. | XSS or malicious browser extension can steal long-lived token. | Use secure storage where available, shorten TTL, add refresh rotation, or move to httpOnly cookie/BFF. |
| AUTH-010 | Medium | Confirmed | Backend / RBAC | `backend/app/routers/users.py:19-23,48-68` | `user_management` module can assign the `admin` role, including to self. | Router requires `MODULE_USER_MANAGEMENT`; `assign_role` only prevents self-removal of `user_management`; no admin-only check for granting admin. | A custom role granted `user_management` can self-promote to `admin` and pass `require_admin`. | Require `require_admin` for role assignment/admin grants or prevent granting roles/modules the actor lacks. |
| AUTH-011 | Low | Confirmed | Backend | `backend/app/services/auth_service.py:100-122` | App JWT lacks `iss`, `aud`, `jti`, token type, and session id; decode does not verify issuer/audience. | Payload has only `sub`, `email`, `iat`, `exp`. | Harder revocation/audience binding; weaker token hygiene. | Add `iss`, `aud`, `jti`, `typ`; verify on decode; tie `jti` to session store if added. |
| AUTH-012 | Low | Confirmed | Frontend | `flutter_app/lib/screens/sign_in_screen.dart:9-28,98`; `flutter_app/lib/services/auth_service.dart:120-150` | Dev-login button is always visible even when backend disables it. | `_DevLoginButton` always rendered; `signInAsDevUser` posts unconditionally. | Confusing UX; signals bypass exists; failed attempts when disabled. | Hide behind compile-time/runtime config; show only when dev login is enabled. |
| AUTH-013 | Low | Confirmed | Backend | `backend/app/services/auth_service.py:75-84`; `backend/app/db/database.py:173-190` | `provision_user` assumes `admin`/`guest` roles exist; missing roles cause `AttributeError`/500. | `role.id` used without null check; roles seeded only in `init_db`. | Rare 500 if DB not initialized or roles deleted manually. | Handle missing roles explicitly; ensure seeding or fail with clear error. |
| AUTH-014 | Low | Confirmed | Backend | `backend/app/services/auth_service.py:82-84`; `backend/app/routers/users.py:48-68` | `ADMIN_EMAILS` bootstrap forcibly resets role to `admin` on every login. | `elif email in ADMIN_EMAILS: user.role_id = admin_role.id`. | Cannot demote a configured admin via UI; intended bootstrap but surprising. | Document behavior or restrict bootstrap to first login / separate bootstrap list. |
| AUTH-015 | Medium | Confirmed | Security / Backend | `backend/app/routers/auth.py:16-37`; `backend/app/services/auth_service.py:42-44` | No rate limiting on `/api/auth/google` or `/api/auth/dev-login`; Google cert fetch is synchronous inside async endpoint. | Endpoints have no throttling; `google_requests.Request()` is blocking. | DoS/cost; event-loop blocking; cert fetch per login. | Add rate limiting; cache Google certs; run verification in threadpool or async transport. |
| AUTH-016 | Low | Confirmed | Security / Backend | `backend/app/services/auth_service.py:90`; `backend/app/routers/auth.py:16-43` | No auth audit logging beyond `last_login_at`; failures not logged. | Only `last_login_at` updated on success. | Poor forensic visibility for login failures/admin actions. | Add structured auth audit log (success/failure, IP, user agent, token id). |
| AUTH-017 | Low | Confirmed | Frontend | `flutter_app/lib/services/auth_service.dart:69-105` | `init()` listens to `onCurrentUserChanged` before stored-session restore completes; `isAuthenticated` false until `_user` set, so silent sign-in can race. | Listener registered first; `/me` awaited later; non-web `signInSilently` after init. | Possible concurrent login/overwrite or duplicate token exchange. | Gate silent sign-in until session restore completes; serialize auth operations. |
| AUTH-018 | Medium | Potential | OAuth / OIDC | `flutter_app/lib/services/auth_service.dart:45,69-74,152-168`; `flutter_app/lib/widgets/google_sign_in_button_web.dart:6-13` | No app-side `state`, `nonce`, or PKCE; delegated to Google client SDK internals (unverified). | No state/nonce fields in request; only `id_token` posted. | If auth-code flow added later, missing state/PKCE/nonce would be critical; current ID-token replay risk within lifetime remains. | Document threat model; if switching to auth-code, implement state/nonce/PKCE and validate callback. |
| AUTH-019 | Low | Potential | Backend | `backend/app/services/auth_service.py:47-54` | `verify_google_token` does not validate `hd` hosted domain or `azp`; only email verified checked. | Returned claims limited to email/name/picture; no `hd`/`azp` checks. | If organization domain restriction is required, it is not enforced. | Decide whether hosted-domain restriction is needed; validate `hd`/`azp` if required. |
| AUTH-020 | Low | Confirmed | Backend / Config | `backend/app/db/database.py:183-187`; `backend/app/routers/users.py:107-111` | `_seed_roles` resets `admin.modules` to `ALL_MODULES` on every startup. | `else: admin.modules = json.dumps(ALL_MODULES)`. | Changes to admin role modules via user management are not persistent across restarts. | Decide intended behavior; avoid overwriting admin role on every boot or document as enforced. |
| AUTH-021 | Medium | Confirmed | Config | `flutter_app/lib/services/api_service.dart:11-14` | `API_URL` defaults to `http://127.0.0.1:8765`; production must pass `--dart-define API_URL=...`. | `String.fromEnvironment('API_URL', defaultValue: 'http://127.0.0.1:8765')`. | Production build without dart-define calls localhost; sign-in/API fail. | Document/build pipeline must inject `API_URL`; consider failing fast or deriving from host. |
| AUTH-022 | Low | Confirmed | Backend | `backend/app/routers/auth.py:16-17`; `backend/app/services/auth_service.py:42-44` | Google token verification performs synchronous HTTP inside async endpoint. | `async def google_login` calls `auth_service.login` → `verify_oauth2_token` with `google_requests.Request()`. | Can block event loop under load. | Offload to threadpool or use async HTTP for cert fetch. |
| AUTH-023 | Low | Confirmed | Backend / RBAC | `backend/app/services/auth_deps.py:20` | `int(claims["sub"])` can raise `ValueError`/`KeyError` for malformed but validly signed tokens. | No claim validation before int conversion. | 500 instead of 401 for crafted token with valid signature but bad `sub`. | Validate claims (`sub`, `email`, `exp`) before use; catch conversion errors → 401. |
| AUTH-024 | Low | Confirmed | Backend / Config | `backend/app/db/database.py:180-187` | `guest` role is only created if missing; its modules are not refreshed on startup. | `if not guest: add(...)`; no else update for guest. | If guest modules drift, they persist until manual fix. | Decide whether guest modules should be enforced like admin. |

---

## 7. Database and configuration assessment

### 7.1 Relevant tables / models

| Table | Model | Auth relevance | Missing for OAuth/OIDC |
|---|---|---|---|
| `auth_roles` | `AuthRole` (`backend/app/db/models.py:12-18`) | Named module sets; `is_system` flag | No provider/IdP role mapping |
| `auth_users` | `AuthUser` (`backend/app/db/models.py:21-29`) | Unique email, display name, picture, role FK, timestamps | No `provider`, `provider_subject`, `refresh_token`, `session_id`, `token_version`, `disabled` flag |

No dedicated OAuth/OIDC tables (e.g., `oauth_states`, `auth_sessions`, `auth_identities`, `refresh_tokens`) exist.

### 7.2 Token persistence strategy

- **Provider ID token:** transient; sent once from client to backend; not stored.
- **App JWT:** stateless; stored client-side in `SharedPreferences`; not stored server-side.
- **Refresh token:** none.
- **Session:** none server-side; JWT itself is the session.
- **Revocation:** none.

### 7.3 Environment variables / configuration

| Variable | Used by | Required? | Notes |
|---|---|---|---|
| `GOOGLE_CLIENT_ID` | `backend/app/services/auth_service.py:16,39-43` | Effectively required for Google login | Backend returns 401 if unset. Must match web/mobile client ID audience. |
| `AUTH_SECRET_KEY` | `backend/app/services/auth_service.py:19,107,118` | Should be required in prod | Random fallback if unset. |
| `ADMIN_EMAILS` | `backend/app/services/auth_service.py:24-28,79,82-84` | Optional but risky default | Comma-separated; default contains a hard-coded Gmail address. |
| `DISABLE_DEV_LOGIN` | `backend/app/routers/auth.py:33-34` | Should be `1` in prod | Only exact value `1` disables. |
| `ALLOWED_ORIGINS` | `backend/app/main_api.py:42-43` | Should be explicit in prod | Defaults to `*`. |
| `DATABASE_URL` / `DB_PATH` | `backend/app/db/database.py:8-16` | One required | Postgres via `DATABASE_URL`; else SQLite file. |
| `API_URL` (Flutter dart-define) | `flutter_app/lib/services/api_service.dart:11-14` | Required in prod | Defaults to localhost. |
| Google web client ID meta | `flutter_app/web/index.html:36` | Required for web GIS | Placeholder in repo. |
| Mobile client IDs / `serverClientId` | `flutter_app/lib/services/auth_service.dart:45` | Required for native | Not present. |

### 7.4 Redirect URLs / callback configuration

- No application authorization endpoint or callback URL exists.
- GIS web button uses Google Identity Services; redirect/origin configuration is expected in Google Cloud Console but is **not present in the repository** (unverified).
- No `redirect_uri`, `state`, `nonce`, or PKCE verifier is generated by app code.

### 7.5 Development vs production differences

| Concern | Dev | Prod (intended) |
|---|---|---|
| Dev login | Enabled by default | Should set `DISABLE_DEV_LOGIN=1`; currently README says it stays enabled unless set |
| Auth secret | Random fallback works | Must set `AUTH_SECRET_KEY` |
| Google client ID | Placeholder / optional | Must set backend + web (+ mobile if needed) |
| CORS | `*` default | Should set `ALLOWED_ORIGINS` |
| Database | SQLite local | PostgreSQL via `DATABASE_URL` or SQLite on `/data` volume |
| API URL | `http://127.0.0.1:8765` default | Must pass `--dart-define API_URL=...` |

### 7.6 Migrations / schema consistency

- Baseline migration `0001` creates `auth_roles` and `auth_users` (`backend/alembic/versions/0001_baseline_schema.py:19-26,82-93`).
- `init_db()` runs Alembic to head then seeds roles (`backend/app/db/database.py:123-143,173-190`).
- No later auth-specific migrations were found; no schema for OAuth states, sessions, provider identities, or refresh tokens.
- Tests confirm role seeding (`admin`, `guest`) on fresh DB (`backend/tests/test_migrations.py:45-52`).

---

## 8. Testing and verification assessment

### 8.1 Tests executed during this audit

| Suite / check | Command / method | Result | Auth relevance |
|---|---|---|---|
| Backend unit tests | `python -m unittest discover -s tests` from `backend/` | 149 tests run; 1 failure, 1 error, 4 skipped (per prior run). Failures were unrelated to auth (ODS `WinError 193`; BBS AI reader image/text + matplotlib `PermissionError`). | Indirect only: `test_release_notes.py` verifies 401 unauthenticated and 403 non-admin via `require_admin` override; `test_migrations.py` verifies role seeding. Most tests override `get_current_user`/`get_current_user_modules`, so they do not exercise real JWT/OAuth. |
| Isolated API probes | Temporary SQLite DB + FastAPI `TestClient` | Confirmed: dev-login enabled by default; expired/invalid/wrong-secret JWTs rejected 401; module guards return 401/403. | Direct auth-path verification without real Google login or app data changes. |
| Flutter tests | `flutter test` from `flutter_app/` | 24 passed, 2 failed to load (`bbs_drawing_result_test.dart`, `widget_test.dart`) due `web-1.1.1` / `dart:js_interop` compile errors in pub-cache on VM test platform. | Not an auth test failure; environment/package compatibility issue. `widget_test.dart` only checks auth gate spinner. |

### 8.2 Tests that exist but were not executed / not meaningful for OAuth

- Backend tests exist for BBS, drawing register/report, migrations, project schedule, release notes, takeoff measure.
- Auth-related coverage is limited to:
  - `test_release_notes.py`: 401 when unauthenticated, 403 when `require_admin` denied, 200 when overridden (`backend/tests/test_release_notes.py:30-43`).
  - `test_migrations.py`: role seeding (`backend/tests/test_migrations.py:45-52,72-81`).
  - Many tests override `get_current_user`/`get_current_user_modules` to bypass real JWT validation.
- Flutter `widget_test.dart` only verifies the auth gate shows a spinner before init completes (`flutter_app/test/widget_test.dart:6-11`).

### 8.3 Missing tests

- `POST /api/auth/google` with valid Google ID token (requires mocked `google-auth` or test double).
- `POST /api/auth/google` with invalid/expired/wrong-audience token → 401.
- `POST /api/auth/dev-login` enabled/disabled behavior.
- JWT issuance, expiry, wrong-secret, malformed `sub` handling.
- `GET /api/auth/me` authenticated/unauthenticated.
- Logout/session revocation (once implemented).
- Refresh token rotation (once implemented).
- Account creation vs existing account login.
- Provider failure / Google cert fetch failure handling.
- RBAC integration without dependency overrides (end-to-end JWT → module guard).
- Flutter sign-in flow, token storage, 401 handling, dev-login visibility.

---

## 9. Overall assessment

### 9.1 Completion percentage

**Overall OAuth/OIDC implementation completion: approximately 50%** of the audited scope.

This is a weighted rubric, not a guess:

| Category | Weight | Score | Rationale |
|---|---:|---:|---|
| Provider integration & client SDK wiring | 10 | 5 | Google only; web GIS wired but placeholder client ID; mobile config absent. |
| OIDC ID-token validation | 15 | 12 | `google-auth` verifies signature/iss/aud/exp/email_verified; minor error-handling gaps. |
| Login endpoint & account provisioning | 10 | 7 | Works conceptually; email-only, race, no provider subject, role assumptions. |
| Session/JWT issuance & enforcement | 15 | 8 | JWT issued, Bearer enforced, expiry checked; no refresh/revocation/session table; secret fallback. |
| Protected API coverage & RBAC | 15 | 11 | Guards consistent across routers; `user_management` can escalate to admin; tests mostly bypass. |
| Logout/session termination | 5 | 1 | Client-side only; no backend logout/revocation. |
| OAuth protocol completeness (auth endpoint, callback, code exchange, state, PKCE, refresh) | 10 | 1 | Not implemented in app; delegated to GIS for ID-token flow only. |
| Client platform & configuration readiness | 10 | 3 | Placeholder client ID, no mobile config, `API_URL` default localhost. |
| Security hardening | 5 | 2 | Dev-login default on, CORS `*`, localStorage JWT, no rate limit. |
| Test coverage | 5 | 0 | No dedicated auth/OIDC tests; Flutter suite does not compile in VM test env. |
| **Total** | **100** | **50** | |

**Interpretation:**

- If the intended scope is only "Google sign-in that issues an app JWT," the implemented path is closer to **70%** once configured, but it is not production-ready.
- If scoring strict OAuth 2.0/OIDC protocol features (authorization endpoint, callback, code exchange, state, PKCE, refresh, revocation), completion is **<20%**.
- The **50% overall** reflects a working-but-incomplete ID-token sign-in slice plus strong RBAC, dragged down by critical security defaults, missing session lifecycle, absent OAuth protocol features, and no auth tests.

### 9.2 Features working

- Google ID-token verification with `google-auth` (signature, issuer, audience, expiry, `email_verified`).
- Backend login endpoint and user provisioning by email.
- App JWT issuance and Bearer enforcement on protected routes.
- Module-based RBAC and admin checks across routers.
- Client stores token and attaches it to API calls; 401 triggers sign-out.
- Role/user management API exists (though `user_management` can escalate to admin).
- Database schema and migrations for `auth_roles`/`auth_users` exist and are tested for seeding.

### 9.3 Partially implemented

- Web Google sign-in (code present, client ID placeholder).
- Session management (JWT works, but no server session/logout/revocation/refresh).
- Account mapping (email-only, no provider subject/account linking).
- Mobile sign-in (plugin present, no platform configuration).
- Logout (client-side only).
- Error handling for Google token verification (only `ValueError` caught).

### 9.4 Missing

- Authorization-code flow, callback endpoint, token exchange.
- State/nonce/PKCE validation in app code.
- Provider access token and refresh token management.
- Server-side sessions, logout endpoint, token revocation, JTI/session store.
- OAuth provider identity storage (`provider`, `subject`).
- Username/password auth (not present; may be intentional).
- Dedicated auth/OIDC tests.
- Production-ready configuration (real client IDs, secret enforcement, CORS restriction, dev-login disabled).

### 9.5 Critical security concerns

1. **Dev-login enabled by default** can mint admin JWTs (`AUTH-001`).
2. **No server-side logout/revocation** with 7-day JWT (`AUTH-003`).
3. **`user_management` can assign admin role** → privilege escalation (`AUTH-010`).
4. **CORS `*` default** and **localStorage JWT** increase token theft/XSS impact (`AUTH-005`, `AUTH-009`).
5. **Random `AUTH_SECRET_KEY` fallback** breaks sessions on restart and is unsafe if weak env is used (`AUTH-004`).

### 9.6 Architectural concerns

- Email-only identity is fragile for multi-provider or email-change scenarios.
- Stateless JWT without session table makes revocation impossible.
- Mixing dev-login and OAuth into the same session model is convenient but dangerous when dev-login defaults on.
- RBAC is module-name + role-name based; admin bootstrap via env can override UI changes.
- No separation between authentication (who you are) and authorization (what you can do) beyond role/modules; acceptable for current scope but will need tightening for enterprise OAuth.

### 9.7 Immediate blockers

1. Disable or remove dev-login before any production exposure.
2. Configure real Google client IDs (web; mobile if needed) and backend `GOOGLE_CLIENT_ID`.
3. Decide session strategy: keep stateless JWT vs add session table/refresh tokens.
4. Fix `user_management` → admin escalation.
5. Add auth tests before further OAuth work.
6. Resolve Flutter test compilation if UI auth tests are required.

### 9.8 Dependencies / prerequisites for completing OAuth

- Google Cloud project with OAuth client IDs for each target platform (Web, iOS, Android) and authorized origins/redirect URIs.
- Decision: stay with **ID-token sign-in** (simpler, current path) vs move to **authorization-code + PKCE** (more standard OAuth/OIDC, better for confidential clients and token exchange).
- Secret management for `AUTH_SECRET_KEY`, `GOOGLE_CLIENT_ID`, `ADMIN_EMAILS`, `ALLOWED_ORIGINS`, `DISABLE_DEV_LOGIN`.
- Database migration if adding provider identities, sessions, refresh tokens, or token versioning.
- Frontend build pipeline support for injecting `API_URL` and Google client ID.
- Test strategy for auth endpoints and Flutter auth flow.

---

## 10. Prioritized recommendations (not implemented)

### Phase 1 — Critical bugs and security issues

| Task | Dependencies | Affected components | Expected outcome |
|---|---|---|---|
| Disable dev-login by default; require explicit `ENABLE_DEV_LOGIN=1` for local only; remove default admin email; hide UI button unless enabled | Env/config, frontend build flag | Backend `auth.py`, `auth_service.py`; Flutter `sign_in_screen.dart`, `auth_service.dart`; infra README/SSM | No unauthenticated admin bypass in production |
| Require `AUTH_SECRET_KEY` in production; fail fast if unset outside explicit dev mode | Env validation | Backend `auth_service.py`, startup | Consistent sessions across restarts/instances |
| Restrict CORS via required `ALLOWED_ORIGINS`; no `*` in prod | Env/config | Backend `main_api.py`, infra | Reduced cross-origin attack surface |
| Fix `user_management` → admin escalation: require `require_admin` for role assignment/admin grants or prevent granting modules actor lacks | RBAC design decision | Backend `users.py`, `auth_deps.py` | No self-promotion to admin |
| Add rate limiting to `/api/auth/google` and `/api/auth/dev-login`; offload Google cert fetch | Middleware/rate-limit choice | Backend `auth.py`, `auth_service.py` | Reduced DoS/cost/event-loop blocking |

### Phase 2 — Complete missing OAuth/OIDC functionality

| Task | Dependencies | Affected components | Expected outcome |
|---|---|---|---|
| Decide ID-token vs authorization-code+PKCE flow | Product/security decision | Frontend `auth_service.dart`, widgets; backend `auth.py`, new callback endpoint | Clear, standard-compliant OAuth path |
| If auth-code: implement authorization redirect, callback, state, nonce, PKCE, code exchange, token validation | Google Cloud redirect URIs, backend session/state store | Frontend + backend auth routers/services | Full OAuth 2.0/OIDC authorization-code flow |
| Add provider identity storage (`provider`, `subject`) and account linking | DB migration | `models.py`, Alembic, `auth_service.py` | Stable identity across email changes/providers |
| Add server-side session/token store with JTI, expiry, revocation | DB migration, session strategy | `models.py`, `auth_service.py`, `auth_deps.py`, new logout endpoint | Logout actually invalidates tokens; refresh possible |
| Implement refresh token rotation or short-lived access tokens | Session/token design | Backend auth service, frontend token handling | Better security and UX |

### Phase 3 — Integration with existing authentication and RBAC

| Task | Dependencies | Affected components | Expected outcome |
|---|---|---|---|
| Unify OAuth and dev-login behind same session model but keep dev-login isolated | Phase 1 dev-login fix | Backend `auth.py`, `auth_service.py` | Clear separation; no bypass in prod |
| Tighten RBAC: admin-only role management, prevent privilege escalation, audit role changes | Phase 1 RBAC fix | Backend `users.py`, `auth_deps.py` | Least-privilege role administration |
| Add auth claims (`iss`, `aud`, `jti`, `typ`) and verify them | Token design | Backend `auth_service.py` | Stronger token validation |
| Add auth audit logging | Logging infrastructure | Backend auth service/routers | Forensic visibility |

### Phase 4 — Testing and validation

| Task | Dependencies | Affected components | Expected outcome |
|---|---|---|---|
| Add backend auth tests: google login valid/invalid, dev-login enabled/disabled, JWT issue/expiry/wrong secret, `/me`, module guards without overrides | Test doubles/mocks for `google-auth` | `backend/tests/test_auth*.py` | Regression protection for auth |
| Add Flutter auth tests: sign-in button, token storage, 401 handling, dev-login visibility | Fix Flutter test compilation (`web`/`dart:js_interop`) | `flutter_app/test/` | UI auth flow coverage |
| Add integration tests for OAuth callback/code exchange if implemented | Phase 2 flow | Backend + frontend tests | End-to-end OAuth validation |
| Run security review of token storage, CORS, RBAC escalation | Phase 1 fixes | Whole auth stack | Reduced vulnerabilities |

### Phase 5 — Production readiness

| Task | Dependencies | Affected components | Expected outcome |
|---|---|---|---|
| Configure production secrets and client IDs via SSM/Fly secrets | Secret management | Infra README/SSM/Fly | Real Google sign-in works; secrets safe |
| Restrict CORS, disable dev-login, set `AUTH_SECRET_KEY`, `ADMIN_EMAILS`, `ALLOWED_ORIGINS` | Phase 1 | Env/config | Secure defaults |
| Choose database (Postgres recommended) and run migrations | `DATABASE_URL` | Backend DB | Consistent schema |
| Document runbooks for login/logout/role changes/token revocation | Phase 2/3 | Docs | Operable auth system |
| Load-test auth endpoints and token verification | Rate limiting/caching | Backend | Performance under load |

---

## 11. Open questions and assumptions

1. **Is the intended scope authentication only, or delegated authorization to Google APIs?** The app only uses the ID token for identity; it does not use Google access tokens for Gmail/Drive/etc.
2. **Should the app stay with ID-token sign-in or move to authorization-code + PKCE?** Current implementation is ID-token only; auth-code would be more standard for server-side token exchange and refresh.
3. **Which platforms must be supported?** Web is partially configured; mobile/native appears unconfigured.
4. **Should dev-login exist in production at all?** Current default is unsafe; recommendation is local-only explicit opt-in.
5. **Should `user_management` be admin-equivalent?** Currently it can assign admin; if not intended, restrict role assignment.
6. **Should identity be keyed by email or Google `sub`?** Email-only is fragile for email changes and multi-provider futures.
7. **What session lifetime/revocation requirements exist?** Current 7-day stateless JWT cannot be revoked; decide if acceptable or add session store/refresh.
8. **Is hosted-domain (`hd`) restriction required?** Not enforced; only relevant for Google Workspace tenants.
9. **Is SQLite acceptable in production?** AWS README indicates PostgreSQL RDS preferred when `DATABASE_URL` set; Fly uses SQLite on `/data`.
10. **Are Google Cloud Console origins/redirect URIs configured?** Not verifiable from repo; assumed external/unverified.

---

## 12. Unverified items

- Real end-to-end Google sign-in (no valid client ID/token available in repo).
- Google Cloud Console OAuth client configuration, authorized JavaScript origins, and redirect URIs.
- Production environment variable values (`AUTH_SECRET_KEY`, `GOOGLE_CLIENT_ID`, `ADMIN_EMAILS`, `DISABLE_DEV_LOGIN`, `ALLOWED_ORIGINS`, `DATABASE_URL`).
- Mobile/iOS/Android Google Sign-In behavior (no platform config found).
- Internal state/nonce/PKCE handling inside `google_sign_in` / `google_sign_in_web` packages (delegated to SDK; not app-verified).
- Actual deployed environment (AWS vs Fly) and whether dev-login is currently disabled there.

---

*End of audit report.*
