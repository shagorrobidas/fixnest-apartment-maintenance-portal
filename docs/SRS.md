# FixNest Software Requirements Specification
Version 0.1 · implemented baseline · verify against the instructor's topic-specific checklist before final submission.

## Purpose and scope
A browser portal for apartment maintenance from reporting through resident verification. Supports several buildings in one management installation. Not an emergency dispatch, rent collection, accounting or lease management platform.

## Actors
- System administrator: creates building/category records and scoped manager accounts; operates Django Admin.
- Manager: operates only assigned buildings; manages unit records, residents, technician accounts, work allocation and reports.
- Resident: logs in, submits requests for a current unit, sees own current and historic requests, and confirms repairs or reopens them.
- Technician: sees tasks assigned to them in an authorized building; updates tasks and submits repair evidence.

## Functional requirements and acceptance criteria
| ID | Requirement | Acceptance evidence |
| --- | --- | --- |
| FR-01 | Authenticate using Django sessions and hashed passwords; logout changes state only by POST. | Login/logout integration test. |
| FR-02 | Manager can invite a Resident or Technician within own building; recipient can set password once by a 24-hour link. | Invitation integration test with mail test backend. |
| FR-03 | Manage units and occupancy; occupied means one or more current records. Move-out and transfer preserve historical tickets. | Occupancy integration test. |
| FR-04 | A resident with a current unit can submit a categorized ticket, optionally attaching one image. Edit/cancel allowed before allocation. | Ticket and upload integration tests. |
| FR-05 | Manager assigns or reallocates an active technician in scope and sets priority and optional due date. | Cross-building assignment and reassignment tests. |
| FR-06 | Only assigned technician starts work and marks it resolved with a required note, optionally attaching one after image. | Full workflow test. |
| FR-07 | Only reporter accepts a resolution or reopens with a reason. Reopening clears current assignee for retriage. | Full workflow test. |
| FR-08 | Role-scoped dashboards, ticket search/filter, overdue queue, workload and summary reports. | Dashboard rendering and search/filter tests. |
| FR-09 | Record actor, event, note and time; hide staff-only notes from residents and technicians. | Private note test. |
| FR-10 | Only authorized users can open images; reject unsupported or invalid input and re-encode accepted files. | Private-media and upload validation tests. |
| FR-11 | Send in-app notifications for new request, assignment, resolution, info request, reply and reopen to relevant users. | Notification/info test. |
| FR-12 | Disabling an account does not end occupancy; active technician jobs must be reassigned first. | Occupancy isolation and account test. |

## Data model
- Building 1:N Unit; User N:M Building for scoped membership.
- User and Unit each 1:N Occupancy. Start is inclusive and end is exclusive; an open record has no end.
- Ticket belongs to reporter, unit and category; optional technician, deadline and resolution time. Unit is captured on submission.
- Ticket 1:N Event, Attachment and Notification. Notifications belong to a recipient; event history cannot be edited through the portal.

## Workflow
Submitted → Assigned → In progress → Resolved → Closed. Resolved → Reopened → Assigned. Manager cancels active requests with a reason; residents can cancel their own unassigned Submitted requests. "Overdue" and "Information requested" are cues, not lifecycle statuses. Reassignment returns a job to Assigned. Closing and resolving are different decisions.

## Nonfunctional requirements
Responsive browser UI; worker and user permissions enforced on the server; protected media; CSRF on mutation; stable dependency lock; safe production defaults; PostgreSQL for live usage; database and media backups with restore rehearsals. Availability, load and retention targets need owner agreement before actual production operations.

## Out of scope / validation needed
No automated job scheduling, visit booking, billing, map, emergency service integration or public signup. Confirm final rubric and choose remaining work per team; revise this SRS when implementation changes.
