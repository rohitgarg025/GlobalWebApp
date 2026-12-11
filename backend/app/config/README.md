# Admin allowlist configuration

`admin_config.py` is the backend-only source of truth for which verified Google
email addresses may enter the application.

- Copy `admin_config.example.py` to `admin_config.py`.
- Edit `ADMIN_EMAILS` to add or remove administrator email addresses.
- `admin_config.py` is git-ignored and must remain private; never commit real
  administrator addresses.
- Restart the backend after changing the file; the allowlist is loaded by the
  application process.
- Being in `ADMIN_EMAILS` grants application entry. RBAC roles/modules still
  determine what each signed-in user can do inside the app.
