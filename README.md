# FixNest · Apartment Maintenance Portal

Django monolith for an apartment maintenance lab project. Three role-specific interfaces share a single database and ticket workflow. The repository is a generated implementation baseline, not evidence of individual contribution or commercial production certification.

## Run the local demo (Ubuntu, Python 3.12)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py migrate
python manage.py seed_demo
python manage.py runserver
```

Open http://127.0.0.1:8000. The seed command prints a randomized, **local-only** password for each of five accounts (one manager, one technician and three residents). It refuses production mode and refuses to rerun on an existing seeded database. This demo contains only fictional records. To create your own dataset, run `python manage.py createsuperuser`, then use /admin/ to create buildings, categories and a Manager with assigned buildings. Managers invite residents/technicians through People and assign residents to units in Units. New accounts receive a UID and temporary password and must choose a new password on first sign-in. Local email appears in the terminal by default. To deliver it to an inbox, configure the SMTP variables in .env.example and set EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend for local development. Managers can post dashboard notices to individuals, residents, technicians, or everyone they serve. Managers do not have Django Admin permissions by default.

## Society To-Let board

Anyone can browse the To-Let homepage at `/` (the old `/to-let/` link redirects there), filter by total monthly budget (rent + service charge), bedroom count and move-in date, and request a viewing. Published listings, their media and the listed viewing contact are public. The dashboard’s **Manage listings** page lets a building manager review and confirm or decline visits. The manager contacts the visitor using the supplied number.

Managers can save an unfinished listing as a private draft, preview it, then publish. The editor supports a cover image, eight gallery images, one MP4 tour and FAQs. The apartment description and terms use locally served CKEditor 5 with server-side HTML sanitization. The editor uses its GPL configuration by default. For a licensed deployment set `CKEDITOR_LICENSE_KEY` as appropriate ([CKEditor licensing](https://ckeditor.com/docs/ckeditor5/latest/getting-started/licensing/license-key-and-activation.html)). Archiving a unit or assigning a resident withdraws the public listing.

## Presentation walkthrough

Open **Messages** in the sidebar to start or reply to a private conversation. Managers can contact people in their buildings. Residents and technicians can also contact each other when linked by an assigned ticket. The inbox shows unread messages when you open or refresh it.

For the full local dataset, run `python manage.py seed_full_demo` on a fresh database after migrations or on the five-account demo above. This adds `demo-admin` with access to `/admin/`, examples of every ticket status, notifications, and before/after attachments. The command prints passwords when creating accounts. Reruns preserve existing passwords and skip existing sample tickets.

For the university presentation dataset, run `python manage.py seed_university_demo` on a fresh, migrated local demo database or on either demo database above. A superuser can also select **Seed university demo data** on the local Django Admin homepage. The command adds fictional Mirpur and Uttara records, an overdue job, shared water-supply incidents, example identity paperwork, notices, messages, and rental listings with illustrated floor plans and sample viewing requests. It prints passwords for newly created accounts only. Use the existing `demo-manager`, `demo-tech`, and `demo-resident` accounts for the main walkthrough. Start with the Cedar Court water incident, then review the Maple Heights repair with independent resident decisions, and finish by managing the pending viewing request for A-201 on the public To-Let board.

1. Resident: report an issue for the assigned unit, optionally attach a photo.
2. Manager: filter for Submitted, set priority/deadline, assign a technician in that building. Show the Occupied/Vacant view.
3. Technician: start the assigned job and mark it resolved with the work note and optional after photo.
4. Resident: review the evidence, reopen if the problem persists, then repeat the repair cycle and close.
5. Show an invalid action and verify another user's ticket is unavailable. Use different browser profiles so sign-in sessions do not replace each other.

## Architecture

Django Templates + responsive CSS → Django Forms/Views → scoped queries and transactional services → Django ORM → SQLite for local development or PostgreSQL in production. Django sessions and password hashing are built in. Application photos are transcoded to JPEG, stored outside the static web root, and served through authorized views. No external UI CDN or JavaScript framework.

The portal package has distinct models, forms, authorization/query and workflow services, views, templates, and tests. `manage.py test` runs integration tests; GitHub CI is configured for PostgreSQL. See [SRS](docs/SRS.md), [deployment](docs/DEPLOYMENT.md), and [team plan](docs/TEAM_PLAN.md).

## Scope limits

Live hosting, DNS and SMTP are not preconfigured. Visit booking, common-area duplicate grouping, preventive maintenance, automatic SLA reminders, CSV exports, and real-time chat are not implemented. Building and category setup is intentionally reserved for the system administrator; managers manage their authorized units and people. Occupancy changes through the UI take effect today. An actual deployment requires the checks and operational safeguards in the deployment guide.
# fixnest-apartment-maintenance-portal
