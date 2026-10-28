"""Collect the visible files belonging to a contract and its versions/orders."""

from pathlib import PurePosixPath

from django.apps import apps
from django.db.models import Q
from django.urls import reverse


PREVIEW_TYPES = {'.pdf': 'application/pdf', '.png': 'image/png', '.jpg': 'image/jpeg',
                 '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.webp': 'image/webp',
                 '.txt': 'text/plain'}


def attachment_model():
    try:
        return apps.get_model('netbox_attachments', 'NetBoxAttachment')
    except LookupError:
        return None


def contract_attachment_rows(contract, user):
    sources = [(contract, '合同')]
    sources.extend((obj, '合同版本') for obj in contract.versions.all().restrict(user, 'view'))
    sources.extend((obj, '订单/开工单') for obj in contract.orders.all().restrict(user, 'view'))
    rows = []
    for obj, label in sources:
        file = getattr(obj, 'attachment', None)
        if not file:
            continue
        action = 'revenuecontractversion_attachment' if label == '合同版本' else 'revenueorder_attachment'
        row = _file_row(obj, label, file, reverse(f'plugins:netbox_contract:{action}', args=[obj.pk]))
        row['name'] = getattr(obj, 'attachment_name', '') or row['filename']
        rows.append(row)

    model = attachment_model()
    if model is None:
        return rows
    source_map = {(obj._meta.app_label, obj._meta.model_name, obj.pk): (obj, label)
                  for obj, label in sources}
    scope = Q(pk__in=[])
    for app_label, model_name in {(key[0], key[1]) for key in source_map}:
        ids = [key[2] for key in source_map if key[:2] == (app_label, model_name)]
        scope |= Q(object_type__app_label=app_label, object_type__model=model_name, object_id__in=ids)
    visible_files = model.objects.all().restrict(user, 'view')
    if {'object_type', 'object_id'} <= {field.name for field in model._meta.fields}:
        # Legacy plugin schema stored the source directly on each file.
        links = visible_files.filter(scope).select_related('object_type')
        attachments = ((link, link) for link in links)
    else:
        # Newer plugins allow a shared file to have multiple source assignments.
        assignment_model = model._meta.get_field('attachment_assignments').related_model
        links = assignment_model.objects.filter(scope, attachment__in=visible_files).restrict(
            user, 'view',
        ).select_related('object_type', 'attachment')
        attachments = ((link, link.attachment) for link in links)
    for link, item in attachments:
        if not item.file:
            continue
        obj, label = source_map[(link.object_type.app_label, link.object_type.model, link.object_id)]
        url = reverse('plugins:netbox_contract:revenuecontract_attachment_preview',
                      args=[contract.pk, item.pk])
        row = _file_row(obj, label, item.file, url)
        row.update(plugin_attachment_id=item.pk, name=item.name or row['filename'])
        rows.append(row)
    return rows


def _file_row(obj, label, file, url):
    filename = PurePosixPath(file.name).name
    content_type = PREVIEW_TYPES.get(PurePosixPath(filename).suffix.lower())
    return {'source_type': label, 'source': str(obj), 'source_url': obj.get_absolute_url(),
            'filename': filename, 'name': filename, 'file': file, 'preview_url': url,
            'can_preview': content_type is not None, 'content_type': content_type,
            'plugin_attachment_id': None}
