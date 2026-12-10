# FixNest Software Requirements Specification
Version 1.0 · Updated to reflect full implemented system · December 2026

## Purpose and scope
FixNest is a web-based apartment maintenance, building operations, and To-Let rental portal built with Django. It supports multi-building property management from issue reporting through resident verification, alongside grouped maintenance incidents, direct messaging, official notices with read receipts, resident/staff profile and document management, and a public To-Let listing board with viewing requests. It is not an emergency dispatch, rent billing/accounting, or lease-signing platform.

## Actors
- **System administrator:** Creates building, location, and category records, manages scoped manager accounts, edits dynamic website copy (`SiteText`), and operates Django Admin (including demo seeding).
- **Manager:** Operates only within assigned buildings; manages units, occupancies, residents, technician accounts, ticket allocation, maintenance incidents, official notices, document requests, To-Let listings, and viewing/contact enquiries.
- **Resident:** Logs in, submits and tracks maintenance requests for an active unit, confirms or reopens resolved repairs, acknowledges notices, exchanges direct messages, updates their profile, and submits requested documents.
- **Technician:** Views and updates tasks assigned to them within authorized buildings, posts work updates, and submits resolution notes with optional repair evidence.
- **Public visitor (prospective tenant):** Browses published To-Let apartment listings, views building guides and FAQ details, and submits viewing requests or contact enquiries without requiring an account.

## Functional requirements and acceptance criteria
| ID | Requirement | Acceptance evidence |
| --- | --- | --- |
| FR-01 | Authenticate using Django sessions and hashed passwords; logout changes state only by POST. Rolling 24-hour session lifetime (`SESSION_COOKIE_AGE = 86400`, `SESSION_SAVE_EVERY_REQUEST = True`). | Login/logout integration test (`test_real_login_and_logout`). |
| FR-02 | Manager can invite a Resident or Technician within own building; recipient sets password once via a 24-hour activation link. Users flagged with `must_change_password` are redirected by `TemporaryPasswordMiddleware` until password change. | Invitation integration test with mail test backend. |
| FR-03 | Manage units and occupancy; occupied means one or more current records. Move-out and transfer preserve historical tickets. | Occupancy integration test. |
| FR-04 | A resident with a current unit can submit a categorized ticket, optionally attaching an image. Edit/cancel allowed before allocation. | Ticket and upload integration tests. |
| FR-05 | Manager assigns or reallocates an active technician in scope and sets priority and optional due date. | Cross-building assignment and reassignment tests. |
| FR-06 | Only assigned technician starts work and marks it resolved with a required note, optionally attaching an after-repair image. | Full workflow test. |
| FR-07 | Only reporter accepts a resolution or reopens with a reason. Reopening clears current assignee for retriage. | Full workflow test. |
| FR-08 | Role-scoped dashboards, ticket search/filter, overdue queue, workload, and summary reports. | Dashboard rendering and search/filter tests. |
| FR-09 | Record actor, event, note, and time; hide staff-only notes from residents and technicians. | Private note test. |
| FR-10 | Only authorized users can open private images/media; reject unsupported or invalid input and re-encode accepted files. | Private-media and upload validation tests. |
| FR-11 | Send in-app notifications for new request, assignment, resolution, info request, reply, and reopen to relevant users. | Notification/info test. |
| FR-12 | Disabling an account does not end occupancy; active technician jobs must be reassigned first. | Occupancy isolation and account test. |
| FR-13 | **Maintenance Incidents:** Managers can group related tickets into a `MaintenanceIncident` and post `IncidentUpdate` timeline entries visible to affected residents and technicians. | Incident test suite (`portal/test_incidents.py`). |
| FR-14 | **Direct Messaging:** Authorized users can exchange `DirectMessage` threads with inbox, compose, conversation view, and unread badge counts. | Messaging test suite (`portal/test_messaging.py`). |
| FR-15 | **Notices & Announcements:** Managers can compose `Announcement` notices using `NoticeTemplate` presets, save `NoticeDraft` revisions, preview official letter formatting, and track `requires_ack` read receipts. | Notice composition and receipt workflow. |
| FR-16 | **Profiles & Document Requests:** Users maintain `PersonProfile` details (portrait/ID images); managers can issue `DocumentRequest` items and review resident/staff submissions. | Profile and document tests (`portal/test_person_profiles.py`). |
| FR-17 | **Public To-Let Rentals & Enquiries:** Managers create, preview, publish, and withdraw `RentalListing` entries with `RentalPhoto` galleries and walkthrough videos; public visitors browse listings and submit `ViewingRequest` or `ContactEnquiry` forms. | Rental test suite (`portal/test_rentals.py`). |
| FR-18 | **Dynamic Website Copy:** Administrators can customize portal UI copy via `SiteText` and `sync_website_text` without code changes. | Site text test suite (`portal/test_site_text.py`). |

## Data model
- **Core property & access:** `Building` 1:N `Unit`; `Building` 1:1/1:N `BuildingLocation`; `User` N:M `Building` for scoped staff membership; `User` 1:1 `PersonProfile`; `User` 1:N `DocumentRequest`.
- **Occupancy:** `User` and `Unit` each 1:N `Occupancy` (start inclusive, end exclusive; open record has no end).
- **Maintenance & incidents:** `Ticket` belongs to reporter, `Unit`, and `Category`, with optional assignee (`User`), `MaintenanceIncident`, deadline, and resolution time. `Ticket` 1:N `Event`, `Attachment`, and `Notification`. `MaintenanceIncident` 1:N `IncidentUpdate`.
- **Communications:** `DirectMessage` links sender and recipient `User` records. `Announcement` links author and recipient `User`s (plus `acknowledged_by` M2M); supported by `NoticeDraft` and `NoticeTemplate`.
- **Rentals & configuration:** `RentalListing` links to `Unit`/`Building` with 1:N `RentalPhoto` and `ViewingRequest`; `ContactEnquiry` stores public enquiries; `SiteText` stores editable UI copy.

## Maintenance ticket workflow
`Submitted → Assigned → In progress → Resolved → Closed`. `Resolved → Reopened → Assigned`. Managers cancel active requests with a reason; residents can cancel their own unassigned `Submitted` requests. "Overdue" and "Information requested" are cues, not lifecycle statuses. Reassignment returns a job to `Assigned`.

## Nonfunctional requirements
- Responsive browser UI with role-scoped navigation and keyboard-accessible controls.
- Server-side role and building-scope enforcement on every view and private media endpoint.
- CSRF protection on all state-changing requests; `POST`-only logout; `SESSION_COOKIE_SECURE` and `CSRF_COOKIE_SECURE` in production.
- Stable dependency lock (`requirements.txt`), PostgreSQL support for production, and automated test coverage across all modules.

## Out of scope
No automated technician job scheduling, online rent payment/billing, accounting, automated lease signing, live GPS dispatch, emergency service integration, or open public self-registration for resident/staff accounts.
