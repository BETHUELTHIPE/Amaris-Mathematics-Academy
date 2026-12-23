"""Verified, owner-scoped web assistant. Profile data is not sent to the AI provider."""

import logging
import uuid
from dataclasses import dataclass

from django.conf import settings
from django.db import OperationalError, ProgrammingError
from django.http import HttpResponse
from django.utils import timezone
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.authentication import get_authorization_header
from rest_framework.exceptions import APIException, AuthenticationFailed
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from assistant_history.database import RUNTIME_ALIAS
from assistant_history.models import AssistantProfile

from .authentication import SupabaseStudentAuthentication
from .services.assistant import answer_published_website_question, answer_website_question
from .services.claude import ai_configured
from .services.speech import SpeechUnavailable, speak, spoken_parts

CONSENT_VERSION = "2026-12-10.1"
PAGE_SIZE = 30
PROVINCES = (
    "Eastern Cape",
    "Free State",
    "Gauteng",
    "KwaZulu-Natal",
    "Limpopo",
    "Mpumalanga",
    "North West",
    "Northern Cape",
    "Western Cape",
)


@dataclass(frozen=True)
class AssistantIdentity:
    pk: uuid.UUID
    email: str
    is_authenticated: bool = True


class AssistantAuthentication(SupabaseStudentAuthentication):
    """Verify the existing Auth token without creating a StudentRecord or using CI identity overrides."""

    def authenticate(self, request):
        parts = get_authorization_header(request).split()
        if not parts:
            return None
        if len(parts) != 2 or parts[0].lower() != b"bearer":
            raise AuthenticationFailed("Sign in to Amaris Assistant.")
        try:
            token = parts[1].decode("ascii")
        except UnicodeDecodeError as exc:
            raise AuthenticationFailed("Sign in to Amaris Assistant.") from exc
        payload = self._validate_token(token)
        email = str(payload.get("email") or "").strip().lower()
        if not email or not payload.get("email_confirmed_at") or payload.get("is_anonymous"):
            raise AuthenticationFailed("Verify your email before opening Amaris Assistant.")
        try:
            owner = uuid.UUID(str(payload.get("id")))
        except ValueError as exc:
            raise AuthenticationFailed("Sign in to Amaris Assistant.") from exc
        return AssistantIdentity(owner, email), None


class AssistantOnboardingSerializer(serializers.Serializer):
    first_name = serializers.CharField(max_length=80)
    surname = serializers.CharField(max_length=80)
    email = serializers.EmailField(max_length=254)
    south_african = serializers.BooleanField()
    province = serializers.ChoiceField(choices=PROVINCES, allow_blank=True, required=False, default="")
    accept_terms = serializers.BooleanField()
    accept_disclaimer = serializers.BooleanField()
    consent_version = serializers.CharField(max_length=24)

    def validate(self, attrs):
        errors = {}
        for name in ("first_name", "surname"):
            attrs[name] = " ".join(attrs[name].split())
            if not any(char.isalpha() for char in attrs[name]):
                errors[name] = "Enter a name containing letters."
        if attrs["email"].casefold() != self.context["identity"].email.casefold():
            errors["email"] = "Use the verified email address on this account."
        if attrs["south_african"] and not attrs["province"]:
            errors["province"] = "Select your province."
        if not attrs["south_african"] and attrs["province"]:
            errors["province"] = "Select a province only if you answered Yes."
        for field in ("accept_terms", "accept_disclaimer"):
            if not attrs[field]:
                errors[field] = "Please accept before continuing."
        if attrs["consent_version"] != CONSENT_VERSION:
            errors["consent_version"] = "Reload the assistant to review the current terms and disclaimer."
        if errors:
            raise serializers.ValidationError(errors)
        attrs["email"] = self.context["identity"].email
        return attrs


class AssistantQuestionSerializer(serializers.Serializer):
    message = serializers.CharField(max_length=1200)
    request_id = serializers.UUIDField()


class AssistantSpeechSerializer(serializers.Serializer):
    request_id = serializers.UUIDField()
    part = serializers.IntegerField(min_value=0, default=0)


class AssistantQuestionThrottle(UserRateThrottle):
    scope = "assistant"


class AssistantVoiceThrottle(UserRateThrottle):
    scope = "assistant_voice"


def turn_data(turn):
    return {"id": str(turn.request_id), "question": turn.question, "answer": turn.answer}


class AssistantStorageUnavailable(APIException):
    status_code = 503
    default_detail = "Saved Amaris Assistant chats are temporarily unavailable."
    default_code = "assistant_storage_unavailable"


class PrivateAssistantView(APIView):
    authentication_classes = (AssistantAuthentication,)
    permission_classes = (IsAuthenticated,)

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if RUNTIME_ALIAS not in settings.DATABASES:
            raise AssistantStorageUnavailable()

    def handle_exception(self, exc):
        if isinstance(exc, (OperationalError, ProgrammingError)):
            logging.getLogger(__name__).warning("Assistant history unavailable: %s", type(exc).__name__)
            exc = AssistantStorageUnavailable()
        return super().handle_exception(exc)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response


class AmarisAssistantView(PrivateAssistantView):
    throttle_classes = (AssistantQuestionThrottle,)

    def get_throttles(self):
        return super().get_throttles() if self.request.method == "POST" else []

    @extend_schema(responses={200: dict})
    def get(self, request):
        profile = AssistantProfile.objects.filter(owner_id=request.user.pk).first()
        ready = bool(profile and profile.consent_version == CONSENT_VERSION and profile.email == request.user.email)
        result = {
            "ready": ready,
            "email": request.user.email,
            "first_name": profile.first_name if profile else "",
            "surname": profile.surname if profile else "",
            "south_african": profile.south_african if profile else None,
            "province": profile.province if profile else "",
            "consent_version": CONSENT_VERSION,
            "voice": bool(settings.AMARIS_ASSISTANT_VOICE_URL),
            "turns": [],
            "older": None,
        }
        if ready:
            turns = profile.turns.order_by("-id")
            before = request.query_params.get("before")
            if before is not None:
                try:
                    cursor = uuid.UUID(before)
                except ValueError:
                    return Response({"detail": "Invalid history cursor."}, status=400)
                boundary = turns.filter(request_id=cursor).values_list("id", flat=True).first()
                if boundary is None:
                    return Response({"detail": "Invalid history cursor."}, status=400)
                turns = turns.filter(id__lt=boundary)
            window = list(turns[: PAGE_SIZE + 1])
            result["turns"] = [turn_data(turn) for turn in reversed(window[:PAGE_SIZE])]
            result["older"] = str(window[PAGE_SIZE - 1].request_id) if len(window) > PAGE_SIZE else None
        return Response(result)

    @extend_schema(request=AssistantQuestionSerializer, responses={200: dict})
    def post(self, request):
        profile = AssistantProfile.objects.filter(
            owner_id=request.user.pk, email=request.user.email, consent_version=CONSENT_VERSION
        ).first()
        if profile is None:
            return Response({"detail": "Complete your assistant profile and accept the terms first."}, status=403)
        form = AssistantQuestionSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        message, key = form.validated_data["message"], form.validated_data["request_id"]
        stored = profile.turns.filter(request_id=key).first()
        if stored:
            return self._result(stored, message)

        fallback = answer_published_website_question(message)
        answer = None
        if ai_configured():
            history = list(profile.turns.order_by("-id").values_list("question", "answer")[:5])
            try:
                answer, _ = answer_website_question(message, history=list(reversed(history)))
            except (RuntimeError, ValueError) as error:
                logging.getLogger(__name__).warning("Assistant provider failed: %s", type(error).__name__)
        answer = answer or fallback
        if not answer:
            return Response({"detail": "Amaris Assistant is temporarily unavailable. Try sending again."}, status=503)

        stored, _ = profile.turns.get_or_create(request_id=key, defaults={"question": message, "answer": answer})
        return self._result(stored, message)

    @staticmethod
    def _result(turn, message):
        if turn.question != message:
            return Response({"detail": "This request was already used for another question."}, status=409)
        return Response({"turn": turn_data(turn)})


class AmarisAssistantSpeechView(PrivateAssistantView):
    """Speak one part of a saved answer. It takes a turn, not text, so it cannot be used to voice anything else."""

    throttle_classes = (AssistantVoiceThrottle,)

    @extend_schema(request=AssistantSpeechSerializer, responses={(200, "audio/mpeg"): bytes})
    def post(self, request):
        form = AssistantSpeechSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        profile = AssistantProfile.objects.filter(
            owner_id=request.user.pk, email=request.user.email, consent_version=CONSENT_VERSION
        ).first()
        if profile is None:
            return Response({"detail": "Complete your assistant profile and accept the terms first."}, status=403)
        turn = profile.turns.filter(request_id=form.validated_data["request_id"]).first()
        if turn is None:
            return Response({"detail": "This answer was not found."}, status=404)
        parts, part = spoken_parts(turn.answer), form.validated_data["part"]
        if part >= len(parts):
            return Response({"detail": "This answer has no such part."}, status=404)
        try:
            return HttpResponse(
                speak(parts[part]), content_type="audio/mpeg", headers={"X-Speech-Parts": str(len(parts))}
            )
        except SpeechUnavailable:
            return Response({"detail": "The spoken answer is unavailable."}, status=503)


class AmarisAssistantOnboardingView(PrivateAssistantView):
    @extend_schema(request=AssistantOnboardingSerializer, responses={200: dict})
    def post(self, request):
        form = AssistantOnboardingSerializer(data=request.data, context={"identity": request.user})
        form.is_valid(raise_exception=True)
        details = form.validated_data.copy()
        details.pop("accept_terms")
        details.pop("accept_disclaimer")
        AssistantProfile.objects.update_or_create(
            owner_id=request.user.pk, defaults={**details, "accepted_at": timezone.now()}
        )
        return Response({"ready": True})
