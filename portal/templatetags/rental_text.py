import nh3
from django import template
from django.utils.safestring import mark_safe

register = template.Library()
EDITOR_TAGS = {"p", "br", "strong", "b", "i", "em", "h2", "h3", "h4", "ul", "ol", "li"}


def clean_rich_text(value):
    return nh3.clean(value, tags=EDITOR_TAGS, attributes={})


@register.filter
def rental_html(value):
    return mark_safe(clean_rich_text(value))
