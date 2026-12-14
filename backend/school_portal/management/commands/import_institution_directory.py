import hashlib
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from school_portal.directory_import import (
    CET_GAZETTE_SHA,
    DBE_SHA,
    TVET_CODES_SHA,
    TVET_ROSTER_SHA,
    read_cet_colleges,
    read_dbe,
    read_tvet_colleges,
    reconcile,
    reconcile_ieb,
    vetted_campuses,
)


class Command(BaseCommand):
    help = "Validate a source-verified snapshot, or reconcile it explicitly with --apply."

    def add_arguments(self, parser):
        parser.add_argument("source", choices=["DBE", "DHET-TVET", "DHET-CET", "DHET-CAMPUS", "IEB"])
        parser.add_argument("file", type=Path)
        parser.add_argument("--provider-register", type=Path)
        parser.add_argument("--sha256", help="Independently verified download fingerprint (required for DHET roster).")
        parser.add_argument("--provider-sha256", help="Independently verified provider register fingerprint.")
        parser.add_argument("--publication-url")
        parser.add_argument("--period")
        parser.add_argument("--apply", action="store_true", help="Write into the currently configured database.")

    def handle(self, **options):
        source, path = options["source"], options["file"]
        try:
            supplied = options["sha256"] or {
                "DBE": DBE_SHA,
                "DHET-TVET": TVET_ROSTER_SHA,
                "DHET-CET": CET_GAZETTE_SHA,
            }.get(source)
            if not supplied or hashlib.sha256(path.read_bytes()).hexdigest() != supplied:
                raise ValueError("Source file fingerprint did not match.")
            if source in {"DHET-CAMPUS", "IEB"} and not options.get("publication_url"):
                raise ValueError("The verified source publication URL is required.")
            if source == "IEB":
                count, unknown, missing = reconcile_ieb(path, options["publication_url"], commit=options["apply"])
                self.stdout.write(f"IEB matches: {count}; unmatched in DBE: {len(unknown)}")
                for key in unknown:
                    self.stdout.write(f"UNMATCHED IEB:{key}")
                for key in missing:
                    self.stdout.write(f"MISSING IEB:{key}")
                if unknown and options["apply"]:
                    raise ValueError("No IEB changes applied because some records do not match.")
                return
            if source == "DBE":
                rows = list(read_dbe(path))
                if len(rows) != 25527:
                    raise ValueError("This release expects all 25,527 records in the pinned DBE workbook.")
            elif source == "DHET-CET":
                rows = read_cet_colleges(path)
            else:
                provider = options["provider_register"]
                if not provider or hashlib.sha256(provider.read_bytes()).hexdigest() != (
                    options["provider_sha256"] or TVET_CODES_SHA
                ):
                    raise ValueError("The DHET TVETMIS provider register fingerprint did not match.")
                if source == "DHET-CAMPUS":
                    rows = list(
                        vetted_campuses(path, provider, options["publication_url"], options.get("period") or "")
                    )
                else:
                    rows = list(read_tvet_colleges(path, provider))
            if source == "DHET-TVET" and len(rows) != 50:
                raise ValueError("The TVET college roster is incomplete.")
            counts, missing = reconcile(source, rows, commit=options["apply"])
        except (OSError, ValueError, KeyError) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write("APPLIED" if options["apply"] else "DRY RUN (no database changes)")
        for (sector, kind), count in sorted(counts.items()):
            self.stdout.write(f"{source} {sector} {kind}: {count}")
        self.stdout.write(f"Missing from the current source: {len(missing)}")
        for key in missing:
            self.stdout.write(f"MISSING {source}:{key}")
        if source == "DHET-TVET":
            self.stdout.write("Campus claimability: not verified; no campus rows loaded.")
        if source == "DHET-CET":
            self.stdout.write("College identifiers are not published in this notice; claims need review.")
