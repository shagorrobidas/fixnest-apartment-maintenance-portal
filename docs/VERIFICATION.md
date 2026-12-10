# Baseline verification
Tested December 9, 2026 against Django 5.2.20 and Python 3.12.

- Django system checks and migration consistency.
- 11 Django request/integration tests on SQLite and PostgreSQL 16.2 in a disposable local database. Coverage includes login/logout, one-time activation, ticket state transitions, role and building scope, reassignment, occupancy transfer, private/photo validation, filters, notes and notices.
- Real Chromium 158 desktop (1440 px) and mobile viewport (390 px): all three role logins, manager vacant-unit filter and full report → assign → start → resolve → resident close flow through rendered forms. Browser smoke check used fictional local-only demo users.
- Live HTTPS host/proxy, real SMTP delivery, backup restore, concurrency/load and accessibility audit are not certified. Follow DEPLOYMENT.md before real use.
