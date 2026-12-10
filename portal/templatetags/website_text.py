import re

from django import template
from django.forms import ChoiceField, ModelChoiceField
from django.forms.utils import pretty_name
from django.utils.html import escape

from portal.site_text import load_text

register = template.Library()


@register.simple_tag(takes_context=True)
def interface_label(context, value):
    return load_text(context.request)[1].get(str(value), value)


@register.simple_tag(takes_context=True)
def form_wording(context, form):
    """Apply display overrides only to this form instance, keeping submitted values intact."""
    overrides = load_text(context.request)[1]
    if not overrides or not form:
        return ""
    for name, field in form.fields.items():
        bound = form[name]
        label = str(field.label or pretty_name(name))
        if label in overrides:
            field.label = bound.label = overrides[label]
        if str(field.help_text) in overrides:
            field.help_text = bound.help_text = escape(overrides[str(field.help_text)])
        placeholder = field.widget.attrs.get("placeholder")
        if placeholder in overrides:
            field.widget.attrs["placeholder"] = overrides[placeholder]
        if isinstance(field, ModelChoiceField):
            field.empty_label = overrides.get(str(field.empty_label), field.empty_label)
        elif isinstance(field, ChoiceField):
            field.choices = [
                (key, overrides.get(str(label), label)) for key, label in field.choices
            ]
    if form.is_bound:
        for errors in form.errors.as_data().values():
            for error in errors:
                rendered = error.messages[0]
                replacement = overrides.get(rendered, overrides.get(str(error.message)))
                if replacement is not None:
                    params = error.params or {}
                    error.message = re.sub(
                        r"%\((\w+)\)[sd]",
                        lambda match: str(params.get(match[1], match[0])),
                        replacement,
                    )
                    error.params = None
    return ""
