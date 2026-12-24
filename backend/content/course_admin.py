"""Admin forms that let someone build a course without knowing how it is stored."""

from django import forms
from django.contrib import admin
from django.db import models
from django.db.models import Max
from django.forms.models import BaseInlineFormSet
from django.urls import reverse
from django.utils.html import format_html
from django.utils.text import slugify

from .direct_upload_admin import COURSE_RESOURCE_WIDGETS
from .models import CourseModule, Lesson, ResourceAsset
from .student_curriculum import COURSE_CURRICULA, COURSE_LEVELS, course_enrolment_open

MAX_ORDER = 32767  # The largest number the order column holds.
SHORT_TEXT = {models.TextField: {"widget": forms.Textarea(attrs={"rows": 2, "cols": 24})}}


class LinesField(forms.CharField):
    """A list of short texts, typed one to a line."""

    widget = forms.Textarea(attrs={"rows": 5, "cols": 40})

    def prepare_value(self, value):
        return "\n".join(map(str, value)) if isinstance(value, list) else value

    def to_python(self, value):
        if isinstance(value, list):
            return value
        return [line.strip() for line in super().to_python(value).splitlines() if line.strip()]

    def has_changed(self, initial, data):
        return (initial or []) != self.to_python(data)


class CourseForm(forms.ModelForm):
    """Offer the curricula and levels students register with. An older course keeps its own."""

    outcomes = LinesField(required=False, help_text="What students will achieve. Put each one on its own line.")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, options in (("curriculum", COURSE_CURRICULA), ("academic_level", COURSE_LEVELS)):
            if name not in self.fields:
                continue
            current = getattr(self.instance, name)
            offered = [*([current] if current and current not in options else []), *options]
            self.fields[name] = forms.ChoiceField(
                label=self.fields[name].label, choices=[("", "Choose one"), *((option, option) for option in offered)]
            )
        for name, note in (
            ("slug", "The end of the course's web address. It is filled in from the title."),
            ("short_description", "Shown on the course card. Up to 300 characters."),
            ("price", "In rand, for example 950."),
            ("status", "Choose Published to show the course on the website."),
            ("publish_at", "Leave this empty to show the course straight away."),
        ):
            if name in self.fields:
                self.fields[name].help_text = note

    def clean(self):
        cleaned = super().clean()
        curriculum, level = cleaned.get("curriculum"), cleaned.get("academic_level")
        changed = {"curriculum", "academic_level"} & set(self.changed_data)
        if curriculum and level and changed and not course_enrolment_open(curriculum, level):
            self.add_error("academic_level", f"{curriculum} students do not register with {level}.")
        return cleaned


class CoursePartForm(forms.ModelForm):
    """A module, lesson or file. New ones are published with their course unless this is unticked."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        adding = self.instance._state.adding
        if adding and "is_published" in self.fields:
            self.initial["is_published"] = True
        if "order" in self.fields:
            self.fields["order"].required = False
            self.fields["order"].help_text = "Leave this empty to add it at the end."
            if adding:
                self.initial["order"] = None


def _next_order(taken):
    return min(max(taken, default=0) + 1, MAX_ORDER)


class OrderedForm(CoursePartForm):
    """The page of one module or lesson: an empty order means the next free place."""

    parent = ""

    def clean(self):
        cleaned = super().clean()
        parent = cleaned.get(self.parent)
        if "order" in self.fields and "order" not in self.errors and cleaned.get("order") is None and parent:
            siblings = self._meta.model.objects.filter(**{self.parent: parent}).exclude(pk=self.instance.pk)
            cleaned["order"] = _next_order([siblings.aggregate(last=Max("order"))["last"] or 0])
        return cleaned


class CourseModuleForm(OrderedForm):
    parent = "course"


def free_lesson_slug(module, title, *, lesson=None, also_taken=()):
    """Lessons open by course and slug, so a slug must be free in the whole course."""
    taken = set(also_taken)
    if module and module.course_id:
        others = Lesson.objects.filter(module__course_id=module.course_id)
        taken |= set(others.exclude(pk=lesson and lesson.pk).values_list("slug", flat=True))
    base = slugify(title)[:190].strip("-") or "lesson"
    slug, number = base, 2
    while slug in taken:
        slug, number = f"{base}-{number}", number + 1
    return slug


class LessonForm(OrderedForm):
    parent = "module"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "slug" in self.fields:
            self.fields["slug"].required = False
            self.fields["slug"].help_text = "The end of the lesson's web address. It is filled in from the title."

    def clean(self):
        cleaned = super().clean()
        module, title = cleaned.get("module"), cleaned.get("title")
        if module and title and "slug" in self.fields and "slug" not in self.errors:
            if not cleaned.get("slug") or {"slug", "module"} & set(self.changed_data):
                cleaned["slug"] = free_lesson_slug(module, cleaned.get("slug") or title, lesson=self.instance)
        return cleaned


class OrderedFormSet(BaseInlineFormSet):
    """Rows left without an order follow the others, in the sequence they were typed."""

    def clean(self):
        kept = [
            form
            for form in self.forms
            if hasattr(form, "cleaned_data")
            and not (self.can_delete and self._should_delete_form(form))
            and (form.has_changed() or not form.instance._state.adding)
        ]
        taken = [form.cleaned_data["order"] for form in kept if form.cleaned_data.get("order") is not None]
        for form in kept:
            if "order" in form.fields and form.cleaned_data.get("order") is None and "order" not in form.errors:
                form.cleaned_data["order"] = form.instance.order = _next_order(taken)
                taken.append(form.instance.order)
        super().clean()


class LessonFormSet(OrderedFormSet):
    def clean(self):
        super().clean()
        given = []
        for form in self.forms:
            title = getattr(form, "cleaned_data", {}).get("title")
            if title and form.instance._state.adding:
                form.instance.slug = free_lesson_slug(self.instance, title, also_taken=given)
                given.append(form.instance.slug)


class LessonFileFormSet(BaseInlineFormSet):
    """A file added on a lesson's page belongs to that lesson's course too."""

    def _construct_form(self, i, **kwargs):
        form = super()._construct_form(i, **kwargs)
        if self.instance.module_id:
            form.instance.course_id = self.instance.module.course_id
        return form

    def save_new(self, form, commit=True):
        form.instance.course_id = self.instance.module.course_id
        return super().save_new(form, commit=commit)


class CourseModuleInline(admin.TabularInline):
    model = CourseModule
    form = CoursePartForm
    formset = OrderedFormSet
    formfield_overrides = SHORT_TEXT
    extra = 0
    fields = ("title", "lessons", "description", "order", "is_published")
    readonly_fields = ("lessons",)
    ordering = ("order",)

    @admin.display(description="Lessons")
    def lessons(self, obj):
        if obj is None or obj.pk is None:
            return "Save first"
        count = obj.lessons.count()
        return format_html(
            '<a class="btn btn-sm btn-info" href="{}#lessons-tab">{}</a>',
            reverse("admin:content_coursemodule_change", args=[obj.pk]),
            f"{count} lesson{'' if count == 1 else 's'}: open" if count else "Add lessons",
        )


class CourseResourceInline(admin.TabularInline):
    model = ResourceAsset
    form = CoursePartForm
    formfield_overrides = COURSE_RESOURCE_WIDGETS
    extra = 0
    fields = ("title", "resource_type", "file", "is_published", "student_download_allowed")
    verbose_name = "course file"
    verbose_name_plural = "Course files"


class LessonResourceInline(CourseResourceInline):
    fk_name = "lesson"
    formset = LessonFileFormSet
    verbose_name = "lesson file"
    verbose_name_plural = "Lesson files"


class LessonInline(admin.TabularInline):
    model = Lesson
    form = CoursePartForm
    formset = LessonFormSet
    extra = 0
    fields = ("title", "text_and_files", "video", "order", "is_published", "is_free_preview", "duration_minutes")
    readonly_fields = ("text_and_files",)
    ordering = ("order",)
    autocomplete_fields = ("video",)

    @admin.display(description="Text and files")
    def text_and_files(self, obj):
        if obj is None or obj.pk is None:
            return "Save first"
        return format_html(
            '<a class="btn btn-sm btn-info" href="{}">Open lesson</a>',
            reverse("admin:content_lesson_change", args=[obj.pk]),
        )
