import ast
from pathlib import Path

from netbox_contract.project_badges import PROJECT_BADGE_PALETTES, PROJECT_CHOICE_TONES, render_project_badge


def luminance(color):
    channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4 for value in channels]
    return sum(value * weight for value, weight in zip(linear, (.2126, .7152, .0722)))


def test_project_badge_text_has_readable_contrast_in_both_themes():
    for tone, palette in PROJECT_BADGE_PALETTES.items():
        for theme, (background, foreground) in palette.items():
            light, dark = sorted((luminance(background), luminance(foreground)), reverse=True)
            contrast = (light + .05) / (dark + .05)
            assert contrast >= 4.5, (tone, theme, contrast)
            assert background.lower() != '#ffffff'
            if theme == 'dark':
                assert luminance(background) >= .35, (tone, background)


def test_every_project_choice_has_a_defined_badge_color():
    path = Path(__file__).resolve().parents[1] / 'models.py'
    tree = ast.parse(path.read_text(encoding='utf-8-sig'))
    for field, class_name in (
        ('project_type', 'RevenueProjectTypeChoices'), ('status', 'RevenueProjectStatusChoices'),
    ):
        node = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name)
        namespace = {'ChoiceSet': type('ChoiceSet', (), {}), '_': lambda value: value}
        exec(compile(ast.Module(body=[node], type_ignores=[]), str(path), 'exec'), namespace)
        choices = namespace[class_name].CHOICES
        if field == 'status':
            assert [(value, label) for value, label, color in choices] == [
                ('pending', '待启动'), ('in_progress', '进行中'), ('suspended', '暂停'),
                ('completed', '已完成'), ('terminated', '已终止'),
            ]
        assert set(PROJECT_CHOICE_TONES[field]) == {choice[0] for choice in choices}
        assert set(PROJECT_CHOICE_TONES[field].values()).issubset(PROJECT_BADGE_PALETTES)


def test_badge_labels_are_escaped_and_unknown_values_get_neutral_color():
    html = render_project_badge('status', 'unrecognized', '<script>bad</script>')
    assert 'revenue-project-badge--slate' in html
    assert '<script>' not in html
    assert '&lt;script&gt;' in html
