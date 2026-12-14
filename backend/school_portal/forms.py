import re

from django import forms
from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError

from .models import DirectoryEntry, ExamBody, Province, SchoolMember, Sector, Settlement
from .validation import MAX_BYTES, normalize_cell


class SchoolRegistrationForm(forms.Form):
    directory_entry = forms.ModelChoiceField(
        queryset=DirectoryEntry.objects.filter(present=True), required=False, widget=forms.HiddenInput
    )
    unlisted = forms.BooleanField(required=False, label="Enter school or college details manually")
    name = forms.CharField(max_length=180, required=False, label="School or college name")
    reported_identifier = forms.CharField(
        max_length=40,
        required=False,
        label="EMIS number or official campus/college code (if known)",
        help_text="Leave blank if you don’t know it. Amaris will verify any number you enter.",
    )
    town = forms.CharField(max_length=150, required=False)
    province = forms.ChoiceField(choices=Province.choices, required=False)
    sector = forms.ChoiceField(choices=Sector.choices, required=False)
    exam_body = forms.ChoiceField(
        choices=ExamBody.choices, required=False, label="Exam body if not listed, or public-school IEB review"
    )
    address = forms.CharField(max_length=600)
    admin_name = forms.CharField(max_length=160)
    admin_email = forms.EmailField(max_length=150)
    admin_cell = forms.CharField(max_length=20)
    password = forms.CharField(widget=forms.PasswordInput, strip=False, max_length=128)

    def clean_admin_email(self):
        return self.cleaned_data["admin_email"].strip().casefold()

    def clean_admin_cell(self):
        try:
            return normalize_cell(self.cleaned_data["admin_cell"])
        except ValueError as exc:
            raise ValidationError("Enter a South African number in 0XX or +27 format.") from exc

    def clean(self):
        data = super().clean()
        if password := data.get("password"):
            try:
                password_validation.validate_password(password)
            except ValidationError as error:
                self.add_error("password", error)
        selected, unlisted = data.get("directory_entry"), data.get("unlisted")
        if bool(selected) == bool(unlisted):
            self.add_error(None, "Select a directory result or choose to enter the details manually.")
        elif unlisted:
            for field in ("name", "town", "province", "sector", "exam_body"):
                if not data.get(field):
                    self.add_error(field, "Required when entering details manually.")
            code = data.get("reported_identifier", "").upper()
            if code and data.get("sector") in {Sector.PUBLIC, Sector.INDEPENDENT}:
                if not re.fullmatch(r"[0-9]{9}", code):
                    self.add_error("reported_identifier", "Enter a nine-digit EMIS number.")
            elif code and not re.fullmatch(r"[A-Z0-9_-]{2,40}", code):
                self.add_error("reported_identifier", "Enter a valid campus or college code.")
            if "reported_identifier" not in self.errors:
                data["reported_identifier"] = code
        return data


class LearnerUploadForm(forms.Form):
    file = forms.FileField()
    consent = forms.BooleanField(
        label="I confirm that each learner under 18 has the required parent or guardian consent."
    )

    def clean_file(self):
        f = self.cleaned_data["file"]
        if f.size > MAX_BYTES or not f.name.lower().endswith((".csv", ".xlsx")):
            raise ValidationError("Choose a CSV or XLSX file up to 5 MiB.")
        return f


class ManualSettlementForm(forms.Form):
    method = forms.ChoiceField(choices=[(Settlement.Method.EFT, "EFT"), (Settlement.Method.PO, "Purchase order")])
    external_reference = forms.CharField(max_length=120)
    amount = forms.DecimalField(min_value=0.01, max_digits=15, decimal_places=2)


class DirectorySelectionForm(forms.Form):
    directory_entry = forms.ModelChoiceField(
        queryset=DirectoryEntry.objects.filter(present=True, claimable=True), widget=forms.HiddenInput
    )


class InstitutionReviewForm(DirectorySelectionForm):
    member = forms.ModelChoiceField(queryset=SchoolMember.objects.none(), label="Verified claimant")
    exam_body = forms.ChoiceField(choices=ExamBody.choices)
    official_identifier = forms.CharField(
        max_length=48, required=False, label="Verified identifier (manual review only)"
    )
    official_evidence = forms.URLField(
        max_length=600, required=False, label="Official evidence URL (manual review only)"
    )
    campus_parent = forms.ModelChoiceField(
        queryset=DirectoryEntry.objects.filter(
            kind=DirectoryEntry.Kind.COLLEGE,
            sector=Sector.TVET,
            present=True,
        ),
        required=False,
        label="Official parent college (manual TVET campuses only)",
    )

    def __init__(self, *args, institution, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["directory_entry"].required = False
        self.fields["member"].queryset = institution.members.filter(verified_at__isnull=False, user__is_active=True)
