from django import forms
from django.contrib.auth import get_user_model, password_validation
from django.core.exceptions import ValidationError

from .models import School, Settlement
from .validation import MAX_BYTES, normalize_cell


class SchoolRegistrationForm(forms.ModelForm):
    password = forms.CharField(widget=forms.PasswordInput, strip=False, max_length=128)

    class Meta:
        model = School
        fields = ("name", "emis", "province", "school_type", "address", "admin_name", "admin_email", "admin_cell")

    def clean_admin_email(self):
        email = self.cleaned_data["admin_email"].strip().casefold()
        if len(email) > 150:
            raise ValidationError("Use a school email of at most 150 characters.")
        if get_user_model().objects.filter(email__iexact=email).exists():
            raise ValidationError("Use an email not already registered to a Django account.")
        return email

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
