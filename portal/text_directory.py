from django.db.models import Count

# Keep public-facing pages first, followed by the tools used by society members.
PAGE_GROUPS = {
    "public": (
        "rentals_board",
        "rentals_detail",
        "rentals_contacts",
        "rentals_guide",
        "rentals_public",
        "rentals_account_links",
    ),
    "workspace": (
        "dashboard",
        "base",
        "tickets",
        "detail",
        "ticket_rows",
        "units",
        "reports",
        "rentals_manage",
        "rentals_editor",
        "rentals_viewings",
        "notifications",
    ),
    "members": (
        "login",
        "activate",
        "people",
        "person_add",
        "person_add_links",
        "person_profile",
        "profile_edit",
        "messages_inbox",
        "messages_compose",
        "messages_conversation",
    ),
    "system": (
        "administration",
        "text_editor",
        "account_email",
        "workflow",
        "form",
        "interface",
        "paging",
    ),
}


def page_name(section, labels):
    return labels.get("page_" + section, section.replace("_", " ").capitalize())


def directory(queryset, labels):
    counts = dict(
        queryset.order_by()
        .values("section")
        .annotate(total=Count("pk"))
        .values_list("section", "total")
    )
    groups = []
    for group, sections in PAGE_GROUPS.items():
        pages = [
            (section, page_name(section, labels), counts.pop(section))
            for section in sections
            if section in counts
        ]
        if pages:
            groups.append((labels[group], pages))
    if counts:
        groups.append(
            (
                labels["other"],
                [(s, page_name(s, labels), n) for s, n in sorted(counts.items())],
            )
        )
    return groups
