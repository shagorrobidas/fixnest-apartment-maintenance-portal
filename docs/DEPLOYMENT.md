# Deployment and operational verification

Use PostgreSQL with a dedicated application database/role. Create a restricted OS service user and a writable private media directory outside the public document root. Set environment variables using the deployment platform's secret store or a protected systemd EnvironmentFile. Never include .env, a real DB, uploads, or real credentials in GitHub. Never seed demo users in production.

1. Install requirements into a Python 3.12 virtual environment.
2. Generate SECRET_KEY (Django `get_random_secret_key()`). Set APP_ENV=production, ALLOWED_HOSTS, PostgreSQL fields, EMAIL settings and PRIVATE_MEDIA_ROOT. For a remote database, use the host provider's verified TLS settings rather than the local sample.
3. Run `python manage.py migrate`, `python manage.py collectstatic --noinput`, and `python manage.py check --deploy --fail-level WARNING` using production environment variables. HSTS is intentionally initially short; review the warning, verify HTTPS, and set a longer value when appropriate for your host. Opt into HSTS subdomains/preload only if you control all affected hosts and understand the consequences; those Django advisories may be intentionally accepted for a single lab hostname.
4. Run Gunicorn behind your HTTPS proxy. Read the sample proxy config and systemd service. Bind Gunicorn to loopback; set TRUST_HTTPS_PROXY=1 only if the proxy overwrites X-Forwarded-Proto and clients cannot connect directly. Use the proxy to set an upload body limit and throttle authentication endpoints; adapt the sample to your actual hosting stack.
5. Create the initial Super Admin, then a scoped Manager. Check physical building data and SMTP sender before inviting anyone. Keep one offsite copy of the DB and private assets, with access restricted.
6. Test a complete ticket cycle in staging using synthetic data, including credential email delivery, mandatory first-sign-in password change, notice audience scoping, upload/download, backup/restore, role authorization and status transitions. Confirm HTTPS and cookie behavior behind the actual proxy. Do not share a live URL until these pass.

## Presentation fallback
Keep the source archive, a local virtual environment or cached dependencies, and an empty seeded demo database. Keep production out of the demo. If internet is down, run the README locally.

## Backups
Use encrypted/offsite PostgreSQL backups and a matching protected private-media snapshot. Test restore in a separate environment and restrict operator access. Your institutional data retention policy and monitoring are not supplied; agree on them before collecting real resident information.
