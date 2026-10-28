from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator


def validate_pdf_attachment(value):
    """Validate new uploads without reopening files already stored on a version."""
    FileExtensionValidator(allowed_extensions=['pdf'])(value)
    if getattr(value, '_committed', False):
        return
    position = value.tell()
    try:
        value.seek(0)
        if value.read(5) != b'%PDF-':
            raise ValidationError('请上传有效的 PDF 附件。', code='invalid_pdf')
    finally:
        value.seek(position)
