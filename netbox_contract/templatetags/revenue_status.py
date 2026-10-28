from django import template

from ..status_badges import color_badge, forecast_badge, preview_badge, status_badge

register = template.Library()
register.simple_tag(status_badge, name='revenue_status_badge')
register.simple_tag(color_badge, name='revenue_color_badge')
register.simple_tag(forecast_badge, name='revenue_forecast_badge')
register.simple_tag(preview_badge, name='revenue_preview_badge')
