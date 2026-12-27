from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, transaction
from jwt import PyJWKClient
from jwt import decode as decode_jwt
from jwt.exceptions import PyJWTError
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.exceptions import APIException, AuthenticationFailed

from .models import School, StudentRecord
from .services.parent_contacts import parent_details_complete, save_registered_parent
from .services.registration import register_student
from .services.school_uploads import reserved_number
from .student_curriculum import pin_scope, valid_scope
from .teaching import registered_teaching

GITHUB_OIDC_ISSUER = "https://token.actions.githubusercontent.com"
GITHUB_OIDC_JWKS = "https://token.actions.githubusercontent.com/.well-known/jwks"
GITHUB_ACCEPTANCE_STUDENT_ID = uuid.UUID("00000000-0000-4000-8000-000000009001")
GITHUB_ACCEPTANCE_EMAIL = "acceptance.student@example.test"
GITHUB_ACCEPTANCE_NAMESPACE = uuid.UUID("d510440b-815e-4d04-ac8e-99c869758e64")
_GITHUB_JWK_CLIENT = PyJWKClient(
    GITHUB_OIDC_JWKS,
    cache_keys=True,
    cache_jwk_set=True,
    lifespan=3600,
    timeout=5,
)


# A cell number: 7 to 15 digits, with an optional + and spaces, brackets or dashes between them.
# The same rule is in frontend/lib/student-registration.ts.
CELL_NUMBER = re.compile(r"\+?(?:[ ()-]*[0-9]){7,15}[ ()-]*")


class RegistrationIncomplete(APIException):
    status_code = 403
    default_detail = "Complete your registration details before using student services."
    default_code = "registration_incomplete"


class AuthenticationServiceUnavailable(APIException):
    status_code = 503
    default_detail = "Student authentication is temporarily unavailable."
    default_code = "authentication_unavailable"


def _registered_names(payload: dict) -> tuple[str, str]:
    metadata = payload.get("user_metadata")
    if not isinstance(metadata, dict):
        return "", ""

    def clean(key: str) -> str:
        value = metadata.get(key)
        return " ".join(value.split())[:80] if isinstance(value, str) else ""

    names = (clean("full_name") or clean("name")).split()
    first_name = clean("first_name") or clean("given_name") or (names[0] if names else "")
    last_name = clean("last_name") or clean("family_name") or " ".join(names[1:])
    return first_name, last_name


def _registered_contact(payload: dict) -> dict[str, str]:
    """The cell number and school typed on the registration form."""
    metadata = payload.get("user_metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    return {
        field: " ".join(value.split())[:length] if isinstance(value := metadata.get(field), str) else ""
        for field, length in (("mobile", 30), ("institution", 160))
    }


def _registered_school(payload: dict) -> School | None:
    """The school picked from the list on the registration form."""
    metadata = payload.get("user_metadata")
    code = metadata.get("school_code") if isinstance(metadata, dict) else None
    if not isinstance(code, str) or not code or len(code) > 40:
        return None
    return School.objects.filter(code=code, is_active=True).first()


def _registers_as_teacher(payload: dict) -> bool:
    """Whether they used the form for school teachers. It counts once, when the record is made."""
    metadata = payload.get("user_metadata")
    return isinstance(metadata, dict) and metadata.get("account_type") == "teacher"


def _complete_registered_names(names: tuple[str, str]) -> bool:
    first, last = names
    return len(first) >= 2 and len(last) >= 2 and (first.casefold(), last.casefold()) != ("student", "learner")


def registration_complete(payload: dict) -> bool:
    """Whether the account holds every detail that the registration form asks for."""
    metadata = payload.get("user_metadata")
    if not isinstance(metadata, dict):
        return False

    def filled(key: str) -> bool:
        value = metadata.get(key)
        return isinstance(value, str) and len(value.strip()) >= 2

    return (
        _complete_registered_names(_registered_names(payload))
        and all(filled(key) for key in ("country", "province", "city", "institution", "terms_accepted_at"))
        and CELL_NUMBER.fullmatch(_registered_contact(payload)["mobile"]) is not None
        and valid_scope(metadata.get("curriculum"), metadata.get("academic_level"))
        and parent_details_complete(metadata, str(payload.get("email") or ""))
    )


@dataclass(frozen=True)
class SupabaseStudentPrincipal:
    student: StudentRecord
    supabase_user_id: str
    email: str
    has_registered_booking_name: bool = True

    @property
    def id(self):
        return self.student.pk

    @property
    def pk(self):
        return self.student.pk

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def is_anonymous(self) -> bool:
        return False


class SupabaseStudentAuthentication(BaseAuthentication):
    """Validate a Supabase access token against the project's Auth server.

    The project currently uses the legacy shared-secret signing system. Supabase
    recommends server validation through /auth/v1/user in this mode rather than
    duplicating the JWT secret into another backend. Successful validations are
    cached briefly by token hash only; raw bearer tokens are never persisted.
    """

    keyword = b"bearer"

    def authenticate(self, request):
        header = get_authorization_header(request).split()
        if not header:
            return None
        if len(header) != 2 or header[0].lower() != self.keyword:
            raise AuthenticationFailed("Use Authorization: Bearer <access-token>.")

        try:
            token = header[1].decode("ascii")
        except UnicodeDecodeError as exc:
            raise AuthenticationFailed("The access token is malformed.") from exc

        if request.headers.get("X-Amaris-Acceptance", "").strip().lower() == "github-actions":
            return self._authenticate_github_acceptance(token, request)

        user_payload = self._validate_token(token)
        user_id = str(user_payload.get("id") or "").strip()
        email = str(user_payload.get("email") or "").strip().lower()
        if not user_id or not email:
            raise AuthenticationFailed("The authenticated Supabase user is incomplete.")
        if not user_payload.get("email_confirmed_at"):
            raise AuthenticationFailed("Verify your email before using student services.")

        try:
            student = self._get_or_create_student(user_payload, user_id, email)
        except RegistrationIncomplete:
            # Look again on the next request, which may follow the missing details within seconds.
            self._forget_token(token)
            raise
        if not student.is_active:
            raise AuthenticationFailed("This student profile is inactive.")

        metadata = user_payload.get("user_metadata")
        if isinstance(metadata, dict):
            pin_scope(student, metadata.get("curriculum"), metadata.get("academic_level"))
            save_registered_parent(student, metadata)

        principal = SupabaseStudentPrincipal(
            student=student,
            supabase_user_id=user_id,
            email=email,
            has_registered_booking_name=_complete_registered_names(_registered_names(user_payload)),
        )
        return principal, {"provider": "supabase", "token_sha256": hashlib.sha256(token.encode()).hexdigest()}

    def authenticate_header(self, request):
        return "Bearer"

    def _authenticate_github_acceptance(self, token: str, request):
        if not bool(getattr(settings, "ACCEPTANCE_GITHUB_OIDC_ENABLED", False)):
            raise AuthenticationFailed("Synthetic acceptance authentication is disabled.")

        audience = str(getattr(settings, "ACCEPTANCE_GITHUB_AUDIENCE", "amaris-staging"))
        expected_repository = str(
            getattr(
                settings,
                "ACCEPTANCE_GITHUB_REPOSITORY",
                "BETHUELTHIPE/Amaris-Mathematics-Academy",
            )
        )
        expected_environment = str(getattr(settings, "ACCEPTANCE_GITHUB_ENVIRONMENT", "staging"))
        expected_ref = str(getattr(settings, "ACCEPTANCE_GITHUB_REF", "refs/heads/main"))

        try:
            signing_key = _GITHUB_JWK_CLIENT.get_signing_key_from_jwt(token).key
            claims = decode_jwt(
                token,
                signing_key,
                algorithms=["RS256"],
                audience=audience,
                issuer=GITHUB_OIDC_ISSUER,
                options={"require": ["exp", "iat", "nbf"]},
            )
        except (PyJWTError, ValueError, TypeError, OSError) as exc:
            raise AuthenticationFailed("The synthetic acceptance identity is invalid.") from exc

        if claims.get("repository") != expected_repository:
            raise AuthenticationFailed("The synthetic acceptance repository is not trusted.")
        if claims.get("event_name") != "push":
            raise AuthenticationFailed("Synthetic acceptance requires a protected main-branch push.")
        if claims.get("environment") != expected_environment:
            raise AuthenticationFailed("Synthetic acceptance requires the staging environment.")
        if expected_ref and claims.get("ref") != expected_ref:
            raise AuthenticationFailed("Synthetic acceptance is restricted to the main branch.")

        synthetic_id = request.headers.get("X-Amaris-Acceptance-Student", "").strip()
        if synthetic_id:
            try:
                synthetic_id = str(uuid.UUID(synthetic_id))
            except ValueError as exc:
                raise AuthenticationFailed("The synthetic student identifier is invalid.") from exc
            run_id = str(claims.get("run_id") or "")
            if not run_id.isdecimal():
                raise AuthenticationFailed("The synthetic acceptance run is invalid.")
            student_id = uuid.uuid5(GITHUB_ACCEPTANCE_NAMESPACE, f"{run_id}:{synthetic_id}")
            email = f"acceptance-{student_id.hex}@example.test"
        else:
            student_id = GITHUB_ACCEPTANCE_STUDENT_ID
            email = GITHUB_ACCEPTANCE_EMAIL

        student, _ = StudentRecord.objects.get_or_create(
            supabase_user_id=student_id,
            defaults={
                "email": email,
                "first_name": "Acceptance",
                "last_name": "Student",
                "is_active": True,
            },
        )
        if not student.is_active:
            raise AuthenticationFailed("The synthetic student profile is inactive.")
        pin_scope(student, "caps", "Grade 12")
        principal = SupabaseStudentPrincipal(
            student=student,
            supabase_user_id=str(student_id),
            email=email,
        )
        return principal, {
            "provider": "github-actions-oidc",
            "repository": claims.get("repository"),
            "run_id": claims.get("run_id"),
            "sha": claims.get("sha"),
        }

    @staticmethod
    def _cache_key(token: str) -> str:
        return f"supabase-auth:{hashlib.sha256(token.encode('utf-8')).hexdigest()}"

    def _forget_token(self, token: str) -> None:
        try:
            cache.delete(self._cache_key(token))
        except Exception:
            pass

    def _validate_token(self, token: str) -> dict:
        url = str(getattr(settings, "SUPABASE_URL", "") or "").rstrip("/")
        publishable_key = str(getattr(settings, "SUPABASE_PUBLISHABLE_KEY", "") or "")
        if not url or not publishable_key:
            raise AuthenticationServiceUnavailable("Supabase authentication is not configured.")

        cache_key = self._cache_key(token)
        try:
            cached = cache.get(cache_key)
        except Exception:
            cached = None
        if isinstance(cached, dict):
            return cached

        request = Request(
            f"{url}/auth/v1/user",
            headers={
                "Authorization": f"Bearer {token}",
                "apikey": publishable_key,
                "Accept": "application/json",
            },
            method="GET",
        )
        try:
            with urlopen(request, timeout=float(getattr(settings, "SUPABASE_AUTH_TIMEOUT_SECONDS", 4))) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            if exc.code in {400, 401, 403}:
                raise AuthenticationFailed("The student session is invalid or expired.") from exc
            raise AuthenticationServiceUnavailable() from exc
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise AuthenticationServiceUnavailable() from exc

        ttl = max(0, int(getattr(settings, "SUPABASE_AUTH_CACHE_SECONDS", 15)))
        if ttl:
            try:
                cache.set(cache_key, payload, timeout=ttl)
            except Exception:
                pass
        return payload

    @staticmethod
    def _get_or_create_student(payload: dict, user_id: str, email: str) -> StudentRecord:
        first_name, last_name = _registered_names(payload)
        contact = _registered_contact(payload)

        # Nobody new is registered, numbered or emailed until every detail is there. Students who
        # were registered before this rule keep their access, and the website asks for what is missing.
        student = StudentRecord.objects.filter(supabase_user_id=user_id).first()
        if student is None:
            if not registration_complete(payload):
                raise RegistrationIncomplete()
            school = _registered_school(payload)
            if school:
                contact["institution"] = school.name

        try:
            # The number and its email are saved with the student, so neither can be missed.
            with transaction.atomic():
                created = False
                if student is None:
                    teacher = _registers_as_teacher(payload)
                    number = None if teacher else reserved_number(email)
                    student, created = StudentRecord.objects.get_or_create(
                        supabase_user_id=user_id,
                        defaults={
                            "email": email,
                            "first_name": first_name or "Student",
                            "last_name": last_name or "Learner",
                            "school": school,
                            "student_number": number,
                            "is_teacher": teacher,
                            **(registered_teaching(payload["user_metadata"]) if teacher else {}),
                            **contact,
                        },
                    )
                if created and not number:  # A school's upload already emailed them their number.
                    register_student(student)
        except (IntegrityError, ValueError) as exc:
            raise AuthenticationFailed("The authenticated account could not be linked to a student profile.") from exc

        if created:
            return student
        updated = []
        if student.email != email:
            if StudentRecord.objects.exclude(pk=student.pk).filter(email=email).exists():
                raise AuthenticationFailed("The authenticated email is already linked to another student profile.")
            student.email = email
            updated.append("email")
        stored_names = (student.first_name.strip().casefold(), student.last_name.strip().casefold())
        if _complete_registered_names((first_name, last_name)) and (
            len(stored_names[0]) < 2
            or len(stored_names[1]) < 2
            or stored_names[0] == "student"
            or stored_names[1] == "learner"
        ):
            student.first_name, student.last_name = first_name, last_name
            updated.extend(("first_name", "last_name"))
        for field, value in contact.items():
            # Never replace what the academy already has on file.
            if value and not getattr(student, field):
                setattr(student, field, value)
                updated.append(field)
        if updated:
            student.save(update_fields=[*updated, "updated_at"])
        return student
