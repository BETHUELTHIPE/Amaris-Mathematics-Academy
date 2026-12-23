"""Record completed offline verification; this command does not send email."""

from uuid import UUID

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from ...math_guardian_models import MathTutorGuardianAuthorization
from ...math_tutor_guardians import approve_contact


class Command(BaseCommand):
    help = "Record verification of a pending math tutor guardian nomination (no email sent)."

    def add_arguments(self, parser):
        parser.add_argument("authorization_id", type=UUID)
        parser.add_argument("--reviewer-id", type=int, required=True)
        parser.add_argument("--basis", choices=MathTutorGuardianAuthorization.Basis.values, required=True)
        parser.add_argument("--evidence-ref", type=UUID, required=True)
        parser.add_argument("--days", type=int, required=True)
        parser.add_argument("--verified-authority-and-mailbox", action="store_true")
        parser.add_argument(
            "--verified-correction-notice-authority",
            action="store_true",
            help="Also confirm that the reviewed evidence explicitly permits correction-video readiness notices.",
        )

    def handle(self, *args, **options):
        if not options["verified_authority_and_mailbox"]:
            raise CommandError("Verify the relationship, lawful authorization and mailbox before recording review.")
        reviewer = get_user_model().objects.filter(pk=options["reviewer_id"]).first()
        if reviewer is None:
            raise CommandError("Reviewer not found.")
        try:
            approve_contact(
                options["authorization_id"],
                reviewer,
                options["basis"],
                options["evidence_ref"],
                options["days"],
                correction_notices_allowed=options["verified_correction_notice_authority"],
            )
        except ValidationError as exc:
            raise CommandError(exc.messages[0]) from None
        self.stdout.write("Guardian authorization recorded. No email sent.")
