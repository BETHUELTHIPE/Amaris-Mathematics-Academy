from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

class MarketingPermission(models.Model):
    """Append-only, staff-recorded evidence. Registration is never permission."""
    account_id = models.UUIDField(db_index=True)
    channel = models.CharField(max_length=5, choices=[("email","Email"),("phone","Telephone")])
    granted = models.BooleanField(default=False)
    adult_verified = models.BooleanField(default=False)
    contact_digest = models.CharField(max_length=64, blank=True)
    evidence_reference = models.CharField(max_length=200)
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    recorded_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ["-recorded_at","-pk"]

    def clean(self):
        if self.granted and (not self.adult_verified or len(self.contact_digest)!=64 or not self.evidence_reference.strip()):
            raise ValidationError("A grant requires verified adult status, channel-specific contact digest and recorded consent evidence.")

class RegistrationReport(models.Model):
    kind = models.CharField(max_length=7,choices=[("weekly","Friday report"),("monthly","Monthly archive")])
    period_start = models.DateField()
    period_end = models.DateField(help_text="Exclusive period boundary, South African local date.")
    created_at = models.DateTimeField(auto_now_add=True)
    summary = models.JSONField(default=dict)
    cohort_ids = models.JSONField(default=list, editable=False)
    delivery_status = models.CharField(max_length=12,default="not_due",choices=[
        ("not_due","Archive only"),("pending","Ready to send"),("sending","Sending / uncertain"),
        ("sent","SMTP accepted"),("uncertain","Review required")])
    smtp_accepted_at = models.DateTimeField(null=True,blank=True)
    recipient = models.EmailField(blank=True)
    class Meta:
        constraints=[models.UniqueConstraint(fields=["kind","period_start","period_end"],name="unique_registration_report_period")]
        ordering=["-period_end","kind"]
    def __str__(self):
        return f"{self.get_kind_display()} — {self.period_start} to {self.period_end}"


class SalesFollowUp(models.Model):
    account_id = models.UUIDField(db_index=True)
    channel = models.CharField(max_length=5,choices=[("email","Email"),("phone","Telephone")])
    outcome = models.CharField(max_length=16,choices=[("contacted","Contacted"),("no_answer","No answer"),("interested","Interested"),("not_interested","Not interested"),("requested_info","Requested information"),("do_not_contact","Do not contact")])
    recorded_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    recorded_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=["-recorded_at","-pk"]
