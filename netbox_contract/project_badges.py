"""Shared project choice colors for tables, details and select controls."""

from django.utils.html import format_html


PROJECT_CHOICE_TONES = {
    'project_type': {
        'fiber': 'blue', 'circuit': 'cyan', 'idc': 'violet',
        'rack': 'amber', 'pipe': 'slate', 'composite': 'teal',
    },
    'status': {
        'pending': 'slate', 'in_progress': 'green', 'suspended': 'orange',
        'completed': 'blue', 'terminated': 'red',
    },
}

# Background and foreground are paired explicitly in both themes.
PROJECT_BADGE_PALETTES = {
    'blue': {'light': ('#dbeafe', '#1e40af'), 'dark': ('#93c5fd', '#172554')},
    'cyan': {'light': ('#cffafe', '#155e75'), 'dark': ('#67e8f9', '#164e63')},
    'violet': {'light': ('#ede9fe', '#5b21b6'), 'dark': ('#c4b5fd', '#3b0764')},
    'amber': {'light': ('#fef3c7', '#92400e'), 'dark': ('#fcd34d', '#451a03')},
    'orange': {'light': ('#ffedd5', '#9a3412'), 'dark': ('#fdba74', '#431407')},
    'teal': {'light': ('#ccfbf1', '#115e59'), 'dark': ('#5eead4', '#042f2e')},
    'green': {'light': ('#dcfce7', '#166534'), 'dark': ('#86efac', '#052e16')},
    'red': {'light': ('#fee2e2', '#991b1b'), 'dark': ('#fca5a5', '#450a0a')},
    'slate': {'light': ('#e2e8f0', '#334155'), 'dark': ('#cbd5e1', '#1e293b')},
}


def render_project_badge(field_name, value, label):
    tone = PROJECT_CHOICE_TONES.get(field_name, {}).get(value, 'slate')
    if field_name == 'status':
        from .status_badges import color_badge
        return color_badge(label, 'grey' if tone == 'slate' else tone)
    return format_html(
        '<span class="badge revenue-project-badge revenue-project-badge--{}">{}</span>',
        tone, label,
    )
