"""Schools that signed up, the people who work there, and the learners who share their progress with them."""

import secrets

from django.db import models

from .models import School, StudentRecord, TimeStampedModel
from .tutor_record_models import TutorRecord

# No letters or digits that are easily mistaken for each other, because learners copy the code from a board.
CODE_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def new_join_code():
    return "".join(secrets.choice(CODE_LETTERS) for _ in range(8))


class SchoolAccount(TimeStampedModel):
    """A school's request for an account. It opens only after the academy has approved it."""

    class Status(models.TextChoices):
        WAITING = "waiting", "Waiting for approval"
        APPROVED = "approved", "Approved"
        REFUSED = "refused", "Refused"
        STOPPED = "stopped", "Stopped"

    school = models.ForeignKey(School, related_name="accounts", on_delete=models.PROTECT)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.WAITING, db_index=True)
    applicant_id = models.UUIDField("sign-in of the person who asked", editable=False, db_index=True)
    applicant_name = models.CharField("person who asked", max_length=120)
    applicant_email = models.EmailField("their email")
    applicant_position = models.CharField("their position", max_length=80)
    phone = models.CharField("school's telephone", max_length=30)
    join_code = models.CharField(max_length=12, unique=True, default=new_join_code, editable=False)
    decided_at = models.DateTimeField("answered", blank=True, null=True, editable=False)
    # Set while the school has not been told of a change to its tutors.
    tutors_changed_at = models.DateTimeField(blank=True, null=True, editable=False)
    tutors_emailed_at = models.DateTimeField(blank=True, null=True, editable=False)

    class Meta:
        ordering = ["-created_at", "-pk"]
        verbose_name = "school account"
        constraints = [
            models.UniqueConstraint(
                fields=("school",), condition=models.Q(status="approved"), name="school_account_one_approved"
            ),
            models.UniqueConstraint(
                fields=("applicant_id",), condition=models.Q(status="waiting"), name="school_account_one_waiting"
            ),
        ]

    def __str__(self) -> str:
        return str(self.school)


class SchoolStaff(TimeStampedModel):
    """Someone who signs in for a school. Found by their verified email the first time, and then by their sign-in."""

    class Role(models.TextChoices):
        MANAGER = "manager", "Manager"
        TEACHER = "teacher", "Teacher"

    account = models.ForeignKey(SchoolAccount, related_name="staff", on_delete=models.CASCADE)
    name = models.CharField(max_length=120)
    email = models.EmailField(unique=True)
    role = models.CharField(max_length=8, choices=Role.choices, default=Role.TEACHER)
    # Grades a teacher may see. Empty means every grade.
    levels = models.JSONField("grades", default=list, blank=True)
    supabase_user_id = models.UUIDField(unique=True, blank=True, null=True, editable=False)

    class Meta:
        ordering = ["role", "name", "pk"]
        verbose_name = "person at a school"
        verbose_name_plural = "people at schools"

    def __str__(self) -> str:
        return f"{self.name} ({self.get_role_display()})"


class SchoolLearner(TimeStampedModel):
    """One learner of a school account. The school sees nothing of what they did until they agree."""

    class Status(models.TextChoices):
        WAITING = "waiting", "Waiting for the learner"
        AGREED = "agreed", "Shares progress"
        STOPPED = "stopped", "Does not share"

    account = models.ForeignKey(SchoolAccount, related_name="learners", on_delete=models.CASCADE)
    # What the school typed. The learner is found by this address when they sign in with it.
    email = models.EmailField(db_index=True)
    name = models.CharField(max_length=160, blank=True)
    class_name = models.CharField("class", max_length=40, blank=True)
    # False when the learner joined with the school's link. The school then does not see their address.
    added_by_school = models.BooleanField(default=True, editable=False)
    student = models.ForeignKey(
        StudentRecord, related_name="school_links", on_delete=models.CASCADE, blank=True, null=True
    )
    status = models.CharField(max_length=8, choices=Status.choices, default=Status.WAITING, db_index=True)
    agreed_at = models.DateTimeField("agreed", blank=True, null=True, editable=False)

    # From the school's Excel file, for the account the learner opens with the link in our email.
    first_name = models.CharField(max_length=80, blank=True)
    last_name = models.CharField(max_length=80, blank=True)
    curriculum = models.CharField(max_length=16, blank=True)
    academic_level = models.CharField("grade or level", max_length=100, blank=True)
    # Kept for this learner until they register. Empty for someone who already has an account.
    student_number = models.CharField(max_length=20, blank=True, db_index=True, editable=False)
    invite_wanted_at = models.DateTimeField(blank=True, null=True, editable=False)
    invited_at = models.DateTimeField("emailed", blank=True, null=True, db_index=True, editable=False)
    invite_tries = models.PositiveSmallIntegerField(default=0, editable=False)
    invites_sent = models.PositiveSmallIntegerField(default=0, editable=False)
    # The link itself is only in the email.
    invite_hash = models.CharField(max_length=64, blank=True, db_index=True, editable=False)
    opened_at = models.DateTimeField("account opened", blank=True, null=True, editable=False)

    class Meta:
        ordering = ["name", "pk"]
        verbose_name = "learner at a school"
        verbose_name_plural = "learners at schools"
        constraints = [models.UniqueConstraint(fields=("account", "email"), name="school_learner_unique")]

    def __str__(self) -> str:
        return self.name or self.email


class SchoolTutor(models.Model):
    """A registered tutor whom the website assigned to one grade of a school."""

    account = models.ForeignKey(SchoolAccount, related_name="tutors", on_delete=models.CASCADE)
    tutor = models.ForeignKey(TutorRecord, related_name="schools", on_delete=models.CASCADE)
    curriculum = models.CharField(max_length=16)
    level = models.CharField("grade or level", max_length=100)
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["tutor__name", "pk"]
        verbose_name = "tutor of a school"
        verbose_name_plural = "tutors of schools"
        constraints = [
            models.UniqueConstraint(fields=("account", "curriculum", "level", "tutor"), name="school_tutor_unique")
        ]

    def __str__(self) -> str:
        return f"{self.tutor} • {self.level}"
