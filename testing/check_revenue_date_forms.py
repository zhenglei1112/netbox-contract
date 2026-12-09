"""Audit all revenue model dates using production form setup and Django fields."""

import ast
from datetime import date
from pathlib import Path
import sys
from types import SimpleNamespace

import django
from django import forms
from django.conf import settings

settings.configure(USE_I18N=False, SECRET_KEY='revenue-dates-check')
django.setup()
ROOT = Path(__file__).resolve().parents[1]


class DatePicker(forms.TextInput):
    """NetBox widget contract; the full NetBox suite checks its actual type."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.attrs['class'] = 'date-picker'
        self.attrs['placeholder'] = 'YYYY-MM-DD'


tree = ast.parse((ROOT / 'netbox_contract/forms.py').read_text(encoding='utf-8-sig'))
node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'RevenueModelForm')
node.bases = [ast.Name(id='Parent', ctx=ast.Load())]
namespace = {'Parent': forms.Form, 'forms': forms, 'DatePicker': DatePicker, '_': lambda value: value}
exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), '<revenue-form>', 'exec'), namespace)
Base = namespace['RevenueModelForm']
whitelist = next(n.value for n in tree.body if isinstance(n, ast.Assign)
                 and any(getattr(t, 'id', '') == '_REVENUE_FORM_FIELDS' for t in n.targets))
allowed = {key.id: ast.literal_eval(value) for key, value in zip(whitelist.keys, whitelist.values)}
model_tree = ast.parse((ROOT / 'netbox_contract/models.py').read_text(encoding='utf-8-sig'))
model_count = field_count = 0
for model in model_tree.body:
    if not isinstance(model, ast.ClassDef) or model.name not in allowed:
        continue
    dates = {}
    for assignment in model.body:
        if not isinstance(assignment, ast.Assign) or not isinstance(assignment.value, ast.Call):
            continue
        if getattr(assignment.value.func, 'attr', '') != 'DateField':
            continue
        name = assignment.targets[0].id
        assert name in allowed[model.name], (model.name, name, 'Missing maintenance field')
        kwargs = {keyword.arg: keyword.value for keyword in assignment.value.keywords}
        required = not ast.literal_eval(kwargs.get('blank', ast.Constant(False)))
        dates[name] = forms.DateField(required=required, widget=forms.DateInput(
            attrs={'class': 'form-control original-class', 'data-existing': 'retained'},
        ))
    if not dates:
        continue
    model_count += 1
    field_count += len(dates)
    Form = type(f'{model.name}DateForm', (Base,), dates.copy())
    Form.instance = SimpleNamespace(pk=1)  # Existing object for date-edit validation.
    data = {name: '2026-10-27' for name in dates}
    bound = Form(data=data)
    assert bound.is_valid(), bound.errors.as_data()
    edit = Form(initial={name: date(2026, 10, 27) for name in dates})
    for name in dates:
        field = edit.fields[name]
        assert isinstance(field.widget, DatePicker), (model.name, name)
        assert 'date-picker' in field.widget.attrs['class']
        assert 'form-control' in field.widget.attrs['class']
        assert 'original-class' in field.widget.attrs['class']
        assert field.widget.attrs['data-existing'] == 'retained'
        assert 'data-revenue-date-picker' in str(edit[name])
        assert '年-月-日' in str(edit[name])
        assert '2026-10-27' in str(edit[name])
        assert bound.cleaned_data[name] == date(2026, 10, 27)
        invalid = Form(data={**data, name: '2026-02-30'})
        assert not invalid.is_valid() and name in invalid.errors
        blank = Form(data={**data, name: ''})
        assert (name in blank.errors) == field.required
        assert ('data-revenue-date-picker' not in Form.base_fields[name].widget.attrs), 'Shared field mutated'


class OtherFields(Base):
    hidden = forms.DateField(widget=forms.HiddenInput)
    timestamp = forms.DateTimeField()
    text = forms.CharField()


other = OtherFields()
assert other.fields['hidden'].widget.is_hidden
assert not isinstance(other.fields['timestamp'].widget, DatePicker)
assert not isinstance(other.fields['text'].widget, DatePicker)
assert model_count == 10 and field_count == 23, (model_count, field_count)
print(f'Revenue dates: {field_count} fields across {model_count} models; create/edit rendering, '
      'required/optional, invalid dates, ISO values and existing attributes passed.')


if '--serve' in sys.argv:
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class PreviewForm(Base):
        valid_from = forms.DateField(label='生效起始日')
        valid_to = forms.DateField(label='生效截止日', required=False)

    preview = PreviewForm(initial={'valid_from': date(2026, 10, 27)})
    html = ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<link rel="stylesheet" href="/netbox-external.css">'
            '<link rel="stylesheet" href="/netbox.css">'
            '<script src="/netbox.js"></script>'
            '<script src="/revenue_date_picker.js" defer></script>'
            '<style>body{padding:40px}form{max-width:700px}input{margin:12px}</style>'
            '</head><body><h1>收入计费规则 · 中文日期选择</h1>'
            f'<form>{preview.as_p()}<button type="reset">重置</button></form></body></html>').encode()
    assets = {f'/{name}': Path('D:/Src/netbox/netbox/project-static/dist') / name
              for name in ('netbox.js', 'netbox.css', 'netbox-external.css')}
    assets['/revenue_date_picker.js'] = ROOT / 'netbox_contract/static/netbox_contract/revenue_date_picker.js'

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            asset = assets.get(self.path)
            if self.path != '/' and (asset is None or not asset.is_file()):
                self.send_error(404)
                return
            self.send_response(200)
            content_type = ('application/javascript' if self.path.endswith('.js')
                            else 'text/css' if self.path.endswith('.css') else 'text/html; charset=utf-8')
            self.send_header('Content-Type', content_type)
            self.end_headers()
            self.wfile.write(asset.read_bytes() if asset else html)

    server = HTTPServer(('127.0.0.1', 0), Handler)
    print(f'Preview: http://127.0.0.1:{server.server_port}/', flush=True)
    server.serve_forever()
