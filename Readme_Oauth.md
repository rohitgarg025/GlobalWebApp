# Google OAuth Sign-In Flow

This document describes how users sign in to Global Buildestate with Google, how the backend
turns a Google identity into an app session, and how every later API request is authorized.

## Components

| Component | File | Role |
|---|---|---|
| Flutter auth state | `flutter_app/lib/services/auth_service.dart` | Runs Google Sign-In, exchanges the Google ID token for an app JWT, stores the JWT, attaches it to API calls |
| Web sign-in button | `flutter_app/lib/widgets/google_sign_in_button_web.dart` | Renders the Google Identity Services (GIS) button on web |
| Google client ID (web) | backend env `GOOGLE_CLIENT_ID`, served by `GET /api/auth/config` | OAuth client the browser signs in against. The web app fetches it at start-up, so it is not built into the app |
| Auth router | `backend/app/routers/auth.py` | `GET /api/auth/config`, `POST /api/auth/google`, `POST /api/auth/dev-login`, `GET /api/auth/me` |
| Auth service | `backend/app/services/auth_service.py` | Verifies the Google ID token, provisions the user, issues/decodes the JWT |
| Auth dependencies | `backend/app/services/auth_deps.py` | `get_current_user`, `require_module`, `require_admin` |
| Project access | `backend/app/services/project_access.py` | Per-project roles (`owner` / `admin` / `editor` / `viewer`) |
| Admin allowlist | backend env `ADMIN_EMAILS` (`backend/.env` locally) | Comma-separated emails that are always global admins (their role can't be changed while listed) |

The app uses the **OpenID Connect ID token** from Google only to prove identity. It does not call
Google APIs on the user's behalf and does not store Google access or refresh tokens. After login,
the app uses its **own JWT session token** (HS256, 7-day lifetime).

> Diagram images live in `docs/oauth/`. To regenerate them after editing a diagram's Mermaid source,
> run `npx @mermaid-js/mermaid-cli -i <file>.mmd -o docs/oauth/<name>.png -b white -s 2`.

## 1. End-to-end sign-in (sequence)

![End-to-end Google sign-in sequence](docs/oauth/1-signin-sequence.png)

<details>
<summary>Diagram source (Mermaid)</summary>

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant F as Flutter app<br/>(AuthService)
    participant G as Google<br/>(GIS / OAuth 2.0)
    participant B as Backend<br/>POST /api/auth/google
    participant DB as Database<br/>(auth_users, auth_roles)

    U->>F: Click "Sign in with Google"
    F->>G: Sign-in request (scopes: email, profile)
    G->>U: Google account chooser / consent
    U->>G: Choose account and approve
    G-->>F: GoogleSignInAccount + ID token (JWT signed by Google)
    F->>B: POST /api/auth/google { id_token }
    Note over B: Rate limit: 10 requests / 60s
    B->>G: Fetch Google public certs, verify signature,<br/>audience = GOOGLE_CLIENT_ID, expiry
    G-->>B: Claims { email, email_verified, name, picture }
    alt token invalid or email not verified
        B-->>F: 401 { detail }
        F->>F: Clear session, show error
    else valid
        B->>DB: Find user by email (lowercased)
        alt first sign-in
            B->>DB: Create user<br/>role = admin if email in ADMIN_EMAILS, else guest
        else existing user, email in ADMIN_EMAILS
            B->>DB: Set role = admin (always, even if changed earlier)
        end
        B->>DB: Update display_name, picture_url, last_login_at
        B->>B: Sign app JWT { sub: user.id, email, iat, exp: +7 days }<br/>with AUTH_SECRET_KEY (HS256)
        B->>DB: Load role modules + project memberships
        B-->>F: 200 { token, user { role, modules, projects, ... } }
        F->>F: Save token in SharedPreferences ("auth_token")
        F-->>U: Show app (modules/projects allowed by role)
    end
```

</details>

## 2. Overall flow (flowchart)

![Overall sign-in flowchart](docs/oauth/2-overall-flow.png)

<details>
<summary>Diagram source (Mermaid)</summary>

```mermaid
flowchart TD
    A([App starts]) --> B{Stored auth_token<br/>in SharedPreferences?}
    B -- Yes --> C[GET /api/auth/me<br/>Authorization: Bearer token]
    C -- 200 --> OK([Signed in: load user, role,<br/>modules, projects])
    C -- 401 / error --> D[Clear stored session]
    B -- No --> E{Google account<br/>already current?}
    D --> E
    E -- Yes --> L
    E -- No, mobile/desktop --> S[signInSilently]
    E -- No, web --> W[Show GIS 'Sign in with Google' button]
    S -- account --> L
    S -- none --> W
    W -- user signs in --> L[Get Google ID token]
    L --> P["POST /api/auth/google (id_token)"]
    P --> V{Backend verifies token<br/>signature, audience, expiry,<br/>email_verified}
    V -- invalid --> X[401 → show error,<br/>clear session]
    V -- valid --> U{User exists?}
    U -- No --> N{Email in<br/>ADMIN_EMAILS?}
    N -- Yes --> NA[Create user as admin]
    N -- No --> NG[Create user as guest<br/>no projects]
    U -- Yes --> EA{Email in<br/>ADMIN_EMAILS?}
    EA -- Yes --> FA[Force role = admin]
    EA -- No --> UP[Update profile + last_login_at]
    FA --> UP
    NA --> J
    NG --> J
    UP --> J[Issue app JWT, 7 days]
    J --> R[Return token + user profile]
    R --> SV[Store token] --> OK
    X --> W
```

</details>

## 3. Authorized API requests

Every protected endpoint runs FastAPI dependencies that decode the app JWT and re-read the user
and role from the database on each request, so role changes by an admin take effect immediately.
`get_current_user` also calls `ensure_env_admin()`: a user whose email is in `ADMIN_EMAILS` but
whose stored role is not `admin` is set back to `admin` before the request continues.

![API request authorization flowchart](docs/oauth/3-api-authorization.png)

<details>
<summary>Diagram source (Mermaid)</summary>

```mermaid
flowchart LR
    REQ[API request<br/>Authorization: Bearer JWT] --> H{Header starts<br/>with 'Bearer '?}
    H -- No --> E401[401 Not authenticated]
    H -- Yes --> DEC{Decode JWT with<br/>AUTH_SECRET_KEY}
    DEC -- expired --> E401b[401 Session expired]
    DEC -- invalid --> E401c[401 Invalid session token]
    DEC -- ok --> USR{User with id = sub<br/>exists in DB?}
    USR -- No --> E401d[401 User no longer exists]
    USR -- Yes --> EA{Email in ADMIN_EMAILS<br/>and role ≠ admin?}
    EA -- Yes --> FIX[Set role = admin] --> GU
    EA -- No --> GU[get_current_user ✔]
    GU --> M{require_module?<br/>module in role.modules}
    GU --> AD{require_admin?<br/>role == admin}
    GU --> PR{require_project_role?<br/>project role ≥ min_role}
    M -- No --> E403[403 Forbidden]
    AD -- No --> E403
    PR -- No --> E403
    M -- Yes --> HANDLER[Route handler runs]
    AD -- Yes --> HANDLER
    PR -- Yes --> HANDLER
```

</details>

On the client, any `401` from an API call triggers `AuthService.handleUnauthorized()`, which signs
the user out (clears the stored token and the Google session) and returns them to the sign-in screen.

## 4. Sign-out

![Sign-out flowchart](docs/oauth/4-sign-out.png)

<details>
<summary>Diagram source (Mermaid)</summary>

```mermaid
flowchart LR
    SO([User clicks Sign out]) --> C1[Clear token + user in memory]
    C1 --> C2[Remove auth_token from SharedPreferences]
    C2 --> C3[GoogleSignIn.signOut]
    C3 --> LS([Sign-in screen])
```

</details>

The JWT is stateless: signing out removes it from the device but does not revoke it on the server.
A copied token stays valid until it expires (7 days) or `AUTH_SECRET_KEY` is rotated.

## 5. Dev login (local development only)

`POST /api/auth/dev-login` skips Google and issues a real JWT for a fixed dev user. It is enabled
only when **all** of these hold:

- `ENABLE_DEV_LOGIN=1`
- `DISABLE_DEV_LOGIN` is not `1`
- the environment is development (`is_development()`)

The email comes from `DEV_LOGIN_EMAIL` (default `dev@local`), the user is never bootstrapped as
admin, and the endpoint is rate limited to 5 requests / 60s.

## 6. Permanent admins (`ADMIN_EMAILS`)

`ADMIN_EMAILS` is a comma-separated list (semicolons also work; case and spaces are ignored) read
**only from the backend environment**. There is no `.py` config file any more.

| Where | How to set it |
|---|---|
| Local | `ADMIN_EMAILS=a@example.com,b@example.com` in `backend/.env` (loaded by `load_dotenv()`) |
| AWS | SSM parameter `/gbe/ADMIN_EMAILS`; `run.sh` turns every `/gbe/*` parameter into a container env var |
| Fly | `fly secrets set ADMIN_EMAILS=... -a globalbuildestatewebapp-backend` |

A listed email is **always** a global admin:

1. **Backend start-up**: `sync_env_admins()` (called from the `lifespan` hook in
   `backend/app/main_api.py`) promotes every existing user in the list to `admin`.
2. **Every sign-in**: `provision_user()` creates a new listed user as `admin`, and sets an existing
   listed user back to `admin`.
3. **Every request**: `get_current_user` calls `ensure_env_admin()` (see section 3).
4. **Role changes are refused**: `PUT /api/users/{id}/role` returns `422` for any role other than
   `admin` while the email is listed. User records carry `admin_locked: true`, and the User
   Management screen disables the role dropdown with a lock icon and tooltip.

To give a listed user another role, **remove the email from `ADMIN_EMAILS` and restart the
backend** (on AWS redeploy or restart the container; on Fly `fly secrets set` restarts it). The user
stays `admin` until an admin changes their role on the User Management screen, which is then allowed.

Dev login never bootstraps admin (`bootstrap_admin=False`), but `ensure_env_admin()` still applies
on requests if the dev email is in the list.

## Configuration

| Variable / file | Where | Purpose |
|---|---|---|
| `GOOGLE_CLIENT_ID` | backend env (AWS: SSM `/gbe/GOOGLE_CLIENT_ID`; Fly: secret) | Expected `aud` of Google ID tokens, and the OAuth client the web GIS button uses: the app reads it from `GET /api/auth/config` at start-up. When unset, login fails with 401 and the sign-in screen hides the Google button |
| `AUTH_SECRET_KEY` | backend env | HS256 signing key for app JWTs. Required (≥ 32 chars) in production. In development a random key is generated if unset, so every restart signs everyone out |
| `ADMIN_EMAILS` | backend env | Comma-separated emails that are always global admins; their role can't be changed while listed (see section 6) |
| `ENABLE_DEV_LOGIN`, `DISABLE_DEV_LOGIN`, `DEV_LOGIN_EMAIL` | backend env | Dev-login switches (see above) |

## Roles and access after login

- **Global role** (`auth_roles`): `admin` or `guest` at sign-up; the role's `modules` list
  decides which app modules the user can open (`require_module`). Admins can change other users'
  roles on the User Management screen, except their own and those of `ADMIN_EMAILS` users.
- **Project role** (`project_members`): `owner` › `admin` › `editor` › `viewer`. Global admins
  are treated as `owner` of every project. New guests have no projects until an admin adds them
  (the app shows the "no projects" state: `AuthService.hasNoProjects`).

## Notes

- Sign-up is currently **open**: any Google account with a verified email gets a `guest` account
  on first sign-in. The `AccessDeniedError` / `ACCESS_NOT_GRANTED` (HTTP 403) path exists in the
  router and the Flutter client, but `auth_service.login()` does not raise it today, so the
  allowlist only decides who is admin, not who can sign in.
- See `OAUTH_IMPLEMENTATION_AUDIT.md` for the security audit of this implementation.
