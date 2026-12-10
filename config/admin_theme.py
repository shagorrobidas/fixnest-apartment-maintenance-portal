from django.urls import reverse_lazy


def menu_item(label, icon, model, *, superuser=False):
    app, name = model.split(".")

    def visible(request):
        return (
            request.user.is_superuser
            if superuser
            else (
                request.user.has_perm(f"{app}.view_{name}")
                or request.user.has_perm(f"{app}.change_{name}")
            )
        )

    return {
        "title": label,
        "icon": icon,
        "link": reverse_lazy(f"admin:{app}_{name}_changelist"),
        "permission": visible,
    }


def admin_labels(request):
    from portal.site_text import load_text

    return load_text(request)[0]["administration"]


def navigation(request):
    labels = admin_labels(request)
    return [
        {
            "title": labels["website"],
            "items": [
                menu_item(
                    labels["website_text"],
                    "edit_note",
                    "portal.sitetext",
                    superuser=True,
                ),
                menu_item(
                    labels["apartments"],
                    "apartment",
                    "portal.rentallisting",
                    superuser=True,
                ),
                menu_item(labels["enquiries"], "inbox", "portal.contactenquiry"),
            ],
        },
        {
            "title": labels["property_management"],
            "items": [
                menu_item(labels["buildings"], "location_city", "portal.building"),
                menu_item("Blocks and floors", "layers", "portal.buildinglocation"),
                menu_item(labels["units"], "door_front", "portal.unit"),
                menu_item(
                    labels["notice_templates"], "description", "portal.noticetemplate"
                ),
                menu_item(labels["categories"], "category", "portal.category"),
            ],
        },
        {
            "title": labels["accounts"],
            "items": [
                menu_item(labels["people"], "group", "portal.user"),
                menu_item(labels["groups"], "admin_panel_settings", "auth.group"),
            ],
        },
    ]


UNFOLD = {
    "SITE_TITLE": lambda request: admin_labels(request)["site_title"],
    "SITE_HEADER": lambda request: admin_labels(request)["brand"],
    "SITE_SUBHEADER": lambda request: admin_labels(request)["subheader"],
    "SITE_SYMBOL": "apartment",
    "COLORS": {
        "primary": {
            "50": "#eff8f4",
            "100": "#d8eee3",
            "200": "#b1dcc8",
            "300": "#82c4a8",
            "400": "#50a785",
            "500": "#298564",
            "600": "#146b50",
            "700": "#125640",
            "800": "#124535",
            "900": "#12392e",
            "950": "#08251d",
        }
    },
    "SIDEBAR": {
        "show_search": True,
        "show_all_applications": True,
        "navigation": navigation,
    },
}
