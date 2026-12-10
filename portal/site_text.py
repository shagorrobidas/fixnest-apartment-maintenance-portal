import json
from functools import lru_cache
from pathlib import Path

from django.utils.functional import SimpleLazyObject

from .models import SiteText


@lru_cache(maxsize=1)
def defaults():
    return json.loads(
        Path(__file__).with_name("site_copy.json").read_text(encoding="utf-8")
    )


def load_text(request):
    if not hasattr(request, "_site_text"):
        sections = {name: entries.copy() for name, entries in defaults().items()}
        overrides = {}
        for section, key, text in SiteText.objects.exclude(replacement="").values_list(
            "section", "key", "replacement"
        ):
            if key in sections.get(section, {}):
                if section == "interface":
                    overrides[sections[section][key]] = text
                sections[section][key] = text
        request._site_text = sections, overrides
    return request._site_text


def website_text(request):
    return {"site_copy": SimpleLazyObject(lambda: load_text(request)[0])}
