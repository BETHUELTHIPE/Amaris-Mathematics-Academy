"""Admin file fields that send large files straight to private storage."""

from django import forms
from django.core.exceptions import ValidationError
from django.db import models
from django.urls import reverse
from django.utils.html import format_html

from .services import direct_uploads


class DirectUploadInputMixin:
    purpose = ""

    class Media:
        js = ("content/admin-direct-upload.js",)

    def render(self, name, value, attrs=None, renderer=None):
        control = super().render(name, value, attrs, renderer)
        if not direct_uploads.enabled():
            return control
        return format_html(
            '<div data-direct-upload data-purpose="{}" data-url="{}">{}<input type="hidden" name="{}-upload">'
            '<progress value="0" max="1" hidden></progress>'
            '<p class="help" data-direct-upload-status aria-live="polite">Up to 1 GB.</p></div>',
            self.purpose,
            reverse("admin-direct-upload"),
            control,
            name,
        )

    def value_from_datadict(self, data, files, name):
        upload_id = data.get(f"{name}-upload")
        if upload_id:
            try:
                return direct_uploads.ready_file(upload_id, purpose=self.purpose)
            except ValidationError:
                pass  # The field then reports a missing file, and the admin chooses it again.
        return super().value_from_datadict(data, files, name)

    def value_omitted_from_data(self, data, files, name):
        return not data.get(f"{name}-upload") and super().value_omitted_from_data(data, files, name)


class LibraryFileInput(DirectUploadInputMixin, forms.FileInput):
    purpose = "admin-library"


class CourseResourceFileInput(DirectUploadInputMixin, forms.ClearableFileInput):
    purpose = "admin-resource"


COURSE_RESOURCE_WIDGETS = {models.FileField: {"widget": CourseResourceFileInput}}
