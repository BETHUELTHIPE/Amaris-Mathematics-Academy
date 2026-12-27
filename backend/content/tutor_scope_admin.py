"""What each tutor may teach. Staff tick the grades, so nobody has to know how a grade is written."""

from django import forms
from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html

from .models import TutorTeachingScope
from .services.registration import approved_tutors
from .student_curriculum import COURSE_LEVELS, CURRICULUM_CHOICES, valid_scope


def _name(curriculum: str, label: str, level: str) -> str:
    return f"{label} {level}" if curriculum in ("caps", "ieb") else level


GRADES = [
    (label, [(f"{key}:{level}", _name(key, label, level)) for level in COURSE_LEVELS if valid_scope(key, level)])
    for key, label in CURRICULUM_CHOICES
]


class TutorChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, tutor):
        name = tutor.get_full_name().strip()
        return f"{name} ({tutor.email or tutor.get_username()})" if name else tutor.email or tutor.get_username()


class NewScopesForm(forms.ModelForm):
    """One tutor and all their grades at once. Each grade is saved as its own entry."""

    tutor = TutorChoiceField(queryset=None)
    grades = forms.MultipleChoiceField(
        choices=GRADES,
        widget=forms.CheckboxSelectMultiple,
        help_text="Tick every grade this tutor may teach. Grades that the tutor already has stay as they are.",
    )

    class Meta:
        model = TutorTeachingScope
        fields = ("tutor",)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tutor"].queryset = approved_tutors().order_by("first_name", "last_name", "email").distinct()
        self.fields["tutor"].help_text = format_html(
            "Only active tutors are listed. Is someone missing? Open or add them under "
            '<a href="{}">Staff access, Users</a>, fill in their name and email address, keep Active ticked and put '
            "them in the Tutors group. Approving an application does not do this.",
            reverse("admin:auth_user_changelist"),
        )
        # Without a ticked grade, the model's own check would complain about a box that this form does not have.
        self.instance.curriculum, self.instance.level = "caps", COURSE_LEVELS[0]

    def clean_grades(self):
        pairs = [tuple(value.split(":", 1)) for value in self.cleaned_data["grades"]]
        # The model checks the entry itself, and the others are as valid because they come from the same list.
        self.instance.curriculum, self.instance.level = pairs[0]
        return pairs


@admin.register(TutorTeachingScope)
class TutorTeachingScopeAdmin(admin.ModelAdmin):
    list_display = ("tutor", "curriculum", "level", "active", "updated_at")
    list_filter = ("curriculum", "active")
    list_select_related = ("tutor",)
    search_fields = ("tutor__email", "tutor__username", "tutor__first_name", "tutor__last_name", "level")

    def get_form(self, request, obj=None, change=False, **kwargs):
        if obj is None:
            kwargs["form"] = NewScopesForm
        return super().get_form(request, obj, change=change, **kwargs)

    def get_fields(self, request, obj=None):
        return ("tutor", "curriculum", "level", "active") if obj else ("tutor", "grades")

    def get_readonly_fields(self, request, obj=None):
        # Another grade is a new entry, so that the old one keeps when it was given.
        return ("tutor", "curriculum", "level") if obj else ()

    def save_model(self, request, obj, form, change):
        if change:
            return super().save_model(request, obj, form, change)
        saved = [
            TutorTeachingScope.objects.update_or_create(
                tutor=obj.tutor, curriculum=curriculum, level=level, defaults={"active": True}
            )[0]
            for curriculum, level in form.cleaned_data["grades"]
        ]
        obj.pk, obj._state.adding = saved[0].pk, False
        if len(saved) > 1:
            self.message_user(request, f"{obj.tutor} may now teach: {', '.join(scope.level for scope in saved)}.")

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return False  # Deactivate to retain when the assignment was last updated.
