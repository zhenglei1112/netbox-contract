from django import forms
from django.templatetags.static import static

from .framework_pricing import empty_schedule, pricing_profile


class FrameworkPricingWidget(forms.Textarea):
    template_name = 'netbox_contract/widgets/framework_pricing.html'

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        context['pricing_template'] = empty_schedule()
        context['pricing_profiles'] = getattr(self, 'pricing_profiles', {})
        return context

    @property
    def media(self):
        # Resolve the static path first so storage backends do not encode the query.
        return forms.Media(js=[f"{static('netbox_contract/framework_pricing.js')}?v=20261105-aligned-billing-5"])


def configure_pricing_widget(form):
    form.fields['maintenance_pricing'].widget.pricing_profiles = {
        str(t.pk): pricing_profile(t) for t in form.fields['contract_type'].queryset
    }
