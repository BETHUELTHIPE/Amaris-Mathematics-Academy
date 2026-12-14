"""The directory is reference data; an emailed claim never proves campus authority."""

import hashlib
import re
import uuid

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection, transaction
from django.utils import timezone

from .directory_import import public_source
from .models import DirectoryEntry, ExamBody, Institution, SchoolMember, Sector


def allowed_exams(sector):
    return {
        Sector.PUBLIC: {ExamBody.CAPS, ExamBody.IEB},
        Sector.INDEPENDENT: {ExamBody.CAPS, ExamBody.IEB},
        Sector.TVET: {ExamBody.NCV},
        Sector.CET: {ExamBody.CET},
    }.get(sector, set())


def identifier_for(entry):
    if entry.sector in {Sector.PUBLIC, Sector.INDEPENDENT} and re.fullmatch(r"[0-9]{9}", entry.official_identifier):
        return entry.official_identifier
    code = entry.official_identifier.upper()
    if code and re.fullmatch(r"[A-Z0-9_-]{2,40}", code):
        return f"{entry.sector}-{code}"
    return ""


@transaction.atomic
def register_claim(data):
    selected = data.get("directory_entry")
    requested = data.get("exam_body")
    if selected:
        entry = DirectoryEntry.objects.select_for_update().get(pk=selected.pk)
        if not entry.present or not entry.claimable:
            raise ValidationError("This directory entry is not available to claim.")
        if entry.sector == Sector.TVET and entry.kind != DirectoryEntry.Kind.CAMPUS:
            raise ValidationError("Select the TVET campus, not its parent college.")
        identifier = identifier_for(entry)
        if not identifier:
            raise ValidationError("This entry has no verified official identifier. Request manual review instead.")
        if entry.exam_body and requested not in ("", None, entry.exam_body):
            if not (entry.sector == Sector.PUBLIC and requested == ExamBody.IEB):
                raise ValidationError("The chosen record already specifies its exam body.")
        proposed = requested or entry.exam_body
        if proposed not in allowed_exams(entry.sector):
            raise ValidationError("Confirm the exam body for this institution.")
        institution = Institution.objects.select_for_update().filter(directory_entry=entry).first()
        if not institution:
            existing = Institution.objects.select_for_update().filter(identifier=identifier).first()
            if existing:
                if existing.sector != entry.sector or (
                    existing.directory_entry_id
                    and existing.directory_entry.official_identifier != entry.official_identifier
                ):
                    raise ValidationError("This identifier needs Amaris review before registration.")
                if not existing.directory_entry_id:
                    existing.directory_entry = entry
                    existing.save(update_fields=("directory_entry",))
                institution = existing
            else:
                institution = Institution.objects.create(
                    directory_entry=entry,
                    identifier=identifier,
                    name=entry.name[:180],
                    town=entry.town,
                    province=entry.province,
                    sector=entry.sector,
                    exam_body=proposed,
                    needs_exam_review=entry.sector == Sector.PUBLIC and proposed == ExamBody.IEB,
                    address=data["address"],
                    admin_name=data["admin_name"],
                    admin_email=data["admin_email"],
                    admin_cell=data["admin_cell"],
                )
    else:
        if not data.get("unlisted") or requested not in allowed_exams(data["sector"]):
            raise ValidationError("Enter the unlisted institution details and its exam body.")
        institution = Institution.objects.create(
            identifier="PENDING-" + uuid.uuid4().hex,
            reported_identifier=data.get("reported_identifier", ""),
            name=data["name"],
            town=data["town"],
            province=data["province"],
            sector=data["sector"],
            exam_body=requested,
            needs_exam_review=True,
            address=data["address"],
            admin_name=data["admin_name"],
            admin_email=data["admin_email"],
            admin_cell=data["admin_cell"],
        )
        proposed = requested

    User = get_user_model()
    email = data["admin_email"]
    if connection.vendor == "postgresql":
        lock = int.from_bytes(hashlib.sha256(email.encode()).digest()[:8], byteorder="big", signed=True)
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [lock])
    if User.objects.filter(email__iexact=email).exists():
        raise ValidationError("A sign-in already exists for that email. Sign in to request access.")
    user = User.objects.create_user(username=email, email=email, password=data["password"])
    member = SchoolMember.objects.create(
        school=institution, user=user, email=email, active=False, requested_exam_body=proposed
    )
    return member


def _verify_unlisted(school, exam_body, code, evidence, parent):
    try:
        public_source(
            evidence,
            {
                "www.education.gov.za",
                "education.gov.za",
                "www.dhet.gov.za",
                "dhetwebapps.dhet.gov.za",
                "www.gov.za",
                "www.ieb.co.za",
                "ieb.co.za",
            },
        )
    except ValueError as exc:
        raise ValidationError("Provide the reviewed DBE, DHET, government, or IEB evidence URL.") from exc
    code = code.strip().upper()
    if school.sector in {Sector.PUBLIC, Sector.INDEPENDENT}:
        if not re.fullmatch(r"[0-9]{9}", code):
            raise ValidationError("A verified nine-digit EMIS number is required.")
        kind = DirectoryEntry.Kind.SCHOOL
    elif not re.fullmatch(r"[0-9A-Z_-]{2,40}", code):
        raise ValidationError("A verified official college or campus identifier is required.")
    elif school.sector == Sector.TVET:
        if (
            not parent
            or parent.kind != DirectoryEntry.Kind.COLLEGE
            or parent.sector != Sector.TVET
            or not parent.present
        ):
            raise ValidationError("Select the official TVET parent college for this campus.")
        kind = DirectoryEntry.Kind.CAMPUS
    else:
        kind = DirectoryEntry.Kind.COLLEGE
    if DirectoryEntry.objects.filter(official_identifier=code, sector=school.sector, present=True).exists():
        raise ValidationError("That identifier is already in the directory. Select the existing record.")
    return DirectoryEntry.objects.create(
        source="MANUAL",
        source_key=f"{school.sector}-{code}",
        official_identifier=code,
        name=school.name,
        town=school.town,
        province=school.province,
        sector=school.sector,
        exam_body=exam_body,
        exam_source="ADMIN",
        status="VERIFIED",
        kind=kind,
        parent=parent if kind == DirectoryEntry.Kind.CAMPUS else None,
        present=True,
        claimable=True,
        source_url=evidence,
        source_period=timezone.localdate().isoformat(),
    )


@transaction.atomic
def verify_primary(
    institution_id,
    *,
    member_id,
    exam_body,
    directory_entry=None,
    official_identifier="",
    official_evidence="",
    campus_parent=None,
):
    school = (
        Institution.objects.select_for_update(of=("self",)).select_related("directory_entry").get(pk=institution_id)
    )
    if school.primary_claimant_id and school.primary_claimant_id != member_id:
        raise ValidationError("This institution already has a verified primary claimant.")
    member = SchoolMember.objects.select_related("user").get(pk=member_id, school=school)
    if not member.verified_at or not member.user.is_active or member.email.casefold() != member.user.email.casefold():
        raise ValidationError("Verify the claimant’s email first.")
    get_user_model().objects.select_for_update().get(pk=member.user_id)
    if Institution.objects.filter(primary_claimant__user_id=member.user_id).exclude(pk=school.pk).exists():
        raise ValidationError("An account may be the primary claimant for only one identifier.")
    entry = school.directory_entry or directory_entry
    if not entry and official_identifier and official_evidence:
        entry = _verify_unlisted(school, exam_body, official_identifier, official_evidence, campus_parent)
    if not entry or not entry.present or not entry.claimable or entry.sector != school.sector:
        raise ValidationError("Choose a verified official directory entry for this institution.")
    if directory_entry and school.directory_entry_id and directory_entry.pk != school.directory_entry_id:
        raise ValidationError("An existing official directory entry cannot be replaced here.")
    if entry.sector == Sector.TVET and entry.kind != DirectoryEntry.Kind.CAMPUS:
        raise ValidationError("A TVET claim must be for a campus.")
    identifier = identifier_for(entry)
    if not identifier or exam_body not in allowed_exams(entry.sector):
        raise ValidationError("An official identifier and a valid exam body are required.")
    if (
        entry.exam_body
        and entry.exam_body != exam_body
        and not (entry.sector == Sector.PUBLIC and exam_body == ExamBody.IEB)
    ):
        raise ValidationError("The verified body conflicts with the official directory.")
    if Institution.objects.exclude(pk=school.pk).filter(identifier=identifier).exists():
        raise ValidationError("That identifier is already registered. Use the access request on its institution.")
    school.directory_entry = entry
    school.identifier, school.exam_body = identifier, exam_body
    school.name, school.town, school.province = entry.name[:180], entry.town, entry.province
    school.exam_body_verified_at = timezone.now()
    school.approved_at = school.approved_at or school.exam_body_verified_at
    school.primary_claimant, school.needs_exam_review = member, False
    school.save(
        update_fields=(
            "directory_entry",
            "identifier",
            "exam_body",
            "name",
            "town",
            "province",
            "exam_body_verified_at",
            "approved_at",
            "primary_claimant",
            "needs_exam_review",
        )
    )
    if exam_body == ExamBody.IEB:
        DirectoryEntry.objects.filter(pk=entry.pk).update(exam_body=ExamBody.IEB, exam_source="ADMIN")
    member.active = True
    member.save(update_fields=("active",))
    return school


@transaction.atomic
def grant_member_access(school_id, actor, member_id):
    school = Institution.objects.select_for_update().get(pk=school_id)
    owner = school.primary_claimant
    if (
        not school.approved_at
        or not school.exam_body_verified_at
        or not owner
        or owner.user_id != actor.pk
        or not owner.active
        or not owner.verified_at
        or owner.email.casefold() != actor.email.casefold()
    ):
        raise PermissionDenied
    member = SchoolMember.objects.select_related("user").get(pk=member_id, school=school)
    if not member.verified_at or not member.user.is_active or member.user.email.casefold() != member.email.casefold():
        raise ValidationError("The requested email has not been verified.")
    member.active = True
    member.save(update_fields=("active",))
    return member


@transaction.atomic
def request_access(entry_id, actor):
    if not actor.is_active or actor.is_staff or not actor.email:
        raise PermissionDenied
    school = Institution.objects.select_for_update().get(
        identifier=identifier_for(DirectoryEntry.objects.get(pk=entry_id, present=True, claimable=True)),
        approved_at__isnull=False,
        exam_body_verified_at__isnull=False,
    )
    verified = SchoolMember.objects.filter(user=actor, verified_at__isnull=False, email__iexact=actor.email).exists()
    if not verified:
        raise PermissionDenied
    member, _ = SchoolMember.objects.get_or_create(
        school=school,
        user=actor,
        defaults={"email": actor.email.casefold(), "verified_at": timezone.now(), "active": False},
    )
    return member
