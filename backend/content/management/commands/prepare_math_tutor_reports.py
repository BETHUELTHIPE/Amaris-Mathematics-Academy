"""Build private progress and support work items from final AI Tutor marks."""

import os
from datetime import datetime
from importlib import import_module

from django.apps import apps
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError
from django.db.models import F, Window
from django.db.models.functions import RowNumber
from django.utils import timezone

from content.math_tutor_report_archive import store_once
from content.math_tutor_reporting import Score, build_snapshot, validate_window
from content.services.official_letterhead import official_letterhead_html


class Command(BaseCommand):
    help = "Prepare private AI Tutor reports. Default is no writes; this command does not send email."

    def add_arguments(self, parser):
        parser.add_argument("--kind", choices=("progress", "support"), required=True)
        parser.add_argument("--start", required=True)
        parser.add_argument("--end", required=True)
        parser.add_argument("--archive", action="store_true")
        parser.add_argument("--support-threshold", type=int, default=3, choices=range(2, 11))

    def handle(self, *args, **options):
        kind = options["kind"]
        threshold = options["support_threshold"]
        try:
            start, end = validate_window(
                datetime.fromisoformat(options["start"]),
                datetime.fromisoformat(options["end"]),
                days=14 if kind == "progress" else 1,
            )
        except ValueError as exc:
            raise CommandError("Invalid AI Tutor reporting window.") from exc
        if end > timezone.now():
            raise CommandError("Cannot report an unfinished interval.")
        if options["archive"]:
            if os.environ.get("AMARIS_MATH_TUTOR_REPORT_ARCHIVE") != "1":
                raise CommandError("AI Tutor report archiving is disabled.")
            bucket = os.environ.get("AMARIS_MATH_TUTOR_REPORT_BUCKET", "").strip()
            region = os.environ.get("AMARIS_MATH_TUTOR_REPORT_REGION", "").strip()
            if not (bucket and region):
                raise CommandError("Missing private report archive configuration.")
        try:
            Activity = apps.get_model("content", "MathTutorActivity")
            guardian_recipient = import_module("content.math_tutor_guardians").guardian_recipient
        except (LookupError, ImportError, AttributeError) as exc:
            raise CommandError("AI Tutor activity and guardian authorization must be installed.") from exc
        if options["archive"]:
            # Instantiated only after deployment prerequisites are present.
            import boto3

            client = boto3.client("s3", region_name=region)
            site = apps.get_model("content", "SiteSettings").objects.first()
            if site is None:
                raise ImproperlyConfigured("Official report branding requires the Academy site settings.")
        base = Activity.objects.filter(
            status="final",
            student__is_active=True,
            marked_at__lt=end,
            earned_marks__isnull=False,
            possible_marks__gt=0,
        ).exclude(mark_review__status__in=("pending", "voided"))
        active = (
            base.filter(marked_at__gte=start)
            .order_by("student_id")
            .values_list(
                "student_id",
                "student__supabase_user_id",
            )
            .distinct()
        )
        prepared = inserted = 0
        for student_id, learner_id in active.iterator(chunk_size=100):
            history = base.filter(student_id=student_id)
            rows = history.filter(marked_at__gte=start)
            previous = (
                history.filter(marked_at__lt=start)
                .annotate(
                    scope_row=Window(
                        expression=RowNumber(),
                        partition_by=[F("track"), F("level"), F("topic")],
                        order_by=[F("marked_at").desc(), F("pk").desc()],
                    )
                )
                .filter(scope_row__lte=threshold)
                if kind == "support"
                else history.none()
            )
            fields = ("pk", "track", "level", "topic", "marked_at", "earned_marks", "possible_marks")
            scores = [
                Score(ident, track, level, track, topic, marked, earned, possible)
                for subset in (rows, previous)
                for ident, track, level, topic, marked, earned, possible in subset.values_list(*fields)
            ]
            guardian = guardian_recipient(student_id)
            plan = build_snapshot(
                learner_id=learner_id,
                scores=scores,
                start=start,
                end=end,
                kind=kind,
                guardian_authorization_id=guardian.authorization_id if guardian else None,
                threshold=threshold,
            )
            if plan is None:
                continue
            prepared += 1
            if options["archive"]:
                # This document is private staff/authorized-app content, not an email body.
                heading = "AI Tutor fortnightly progress" if kind == "progress" else "AI Tutor learning support"
                lines = [
                    f"Reporting period: {start:%d %B %Y %H:%M} to {end:%d %B %Y %H:%M} SAST.",
                    *(
                        f"{row['marked_at'][:10]} · {row['level']} · {row['track']} · {row['topic']}: "
                        f"{row['awarded']}/{row['possible']}"
                        for row in plan.get("marks", [])
                    ),
                    *(
                        f"{row['level']} · {row['track']} · {row['topic']}: "
                        f"{row['threshold']} consecutive final activities below 80%. "
                        "Recommend an optional live Zoom lesson with an Amaris tutor."
                        for row in plan.get("support", [])
                    ),
                ]
                plan["official_letterhead_html"] = official_letterhead_html(
                    heading=heading, body_lines=lines, site=site
                )
                inserted += int(store_once(client, bucket, plan))
        # Do not print learner IDs, names, marks, schoolwork, recipient addresses or report payloads.
        self.stdout.write(f"AI Tutor reports prepared={prepared} archived={inserted} outbound_emails=0")
