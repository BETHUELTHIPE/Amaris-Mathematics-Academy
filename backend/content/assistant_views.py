"""Verified, owner-scoped web assistant. Profile data is not sent to the AI provider."""

import logging
import re
import uuid
from dataclasses import dataclass

from django.conf import settings
from django.contrib.postgres.search import SearchQuery, SearchRank, SearchVector
from django.db import OperationalError, ProgrammingError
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
from .services.assistant_discovery import catalogue_answer, discovery_filter, topic_answer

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


class AssistantQuestionThrottle(UserRateThrottle):
    scope = "assistant"


def turn_data(turn):
    discovery = discovery_filter(turn.question)
    kind = discovery.get("kind") if discovery else None
    result = {
        "id": str(turn.request_id), "question": turn.question, "answer": turn.answer,
        "actions": [] if discovery else student_actions(turn.question),
    }
    if kind == "topics":
        result["discovery"] = discovery
    elif kind == "courses":
        result["discovery"] = {"kind": "courses"}
    return result


NAME_REQUESTS = frozenset({
    "what is my name", "whats my name", "what is my full name", "whats my full name",
    "do you remember my name", "can you remember my name", "tell me my name",
    "what is my first name", "what is my surname",
})
RECALL_CUE = re.compile(
    r"^(?:do you remember|can you remember|remind me|what did (?:we|i) (?:discuss|talk about|chat about|ask|say)"
    r"|(?:find|show|search)(?: me| my| our| the)* (?:older |old |previous |past |saved )"
    r"(?:chat|discussion|conversation|message))\b",
    re.IGNORECASE,
)
RECALL_STOP = frozenset("""
    about again amaris ask asked assistant before bring can chat chats conversation could did discuss discussed
    do earlier find
    from have last look message mine name old older past please previous previously recall remind remember
    said saved show speak spoke talk talked tell our my between these those
    that the then there thing this time today together was were what when where which who will with would you your
""".split())


def name_request(message):
    normalized = " ".join(re.findall(r"[^\W_]+", message.casefold().replace("’", "").replace("'", "")))
    return normalized if normalized in NAME_REQUESTS else None


def is_private_recall(message):
    return bool(RECALL_CUE.search(message.strip()))


STUDENT_ACTIONS = (
    ("live-class", re.compile(
        r"\b(?:book|schedule|reserve)(?:\s+[\w'-]+){0,8}\s+(?:class(?:es)?|lesson(?:s)?|session(?:s)?)\b"
        r"|\b(?:online|live|zoom)\s+(?:class|lesson|session)\s+booking\b"
    )),
    ("video-request", re.compile(
        r"\b(?:request|order|commission|get)(?:\s+[\w'-]+){0,8}\s+(?:video|vidio|vedio)(?:s)?\b"
    )),
    ("course-catalogue", re.compile(
        r"\b(?:buy|purchase|browse|find|choose|enrol|enroll)(?:\s+[\w'-]+){0,8}\s+courses?\b"
    )),
)
NON_TRANSACTION_INTENT = re.compile(
    r"\b(?:refund|cancel|reschedule|invoice|payment status|order status|already paid|did i pay|"
    r"my payment|my order|my booking|my purchases?|not buy|not book|ai tutor|correction videos?)\b"
)
STUDENT_ACTION_REPLIES = {
    "live-class": "Choose your topic, tutor and available time. Review the booking before paying.",
    "video-request": "Choose a video package and tell us what you need explained. You can add your work in the form.",
    "course-catalogue": "Choose a course and review the price and details before continuing to secure checkout.",
}


def student_actions(message):
    """Return only stable action identifiers. A chat reply cannot create an order or change a payment."""
    cleaned = " ".join(message.casefold().split())
    if name_request(cleaned) or is_private_recall(cleaned) or NON_TRANSACTION_INTENT.search(cleaned):
        return []
    return [key for key, pattern in STUDENT_ACTIONS if pattern.search(cleaned)]


def recent_provider_context(profile):
    # Local answers may contain profile names or older transcript excerpts. Never relay those to the provider.
    rows = profile.turns.order_by("-id").values_list("question", "answer")[:12]
    recent = [row for row in rows if not name_request(row[0]) and not is_private_recall(row[0])][:5]
    return list(reversed(recent))


def recall_answer(profile, message):
    """Search only the signed-in owner's saved questions. Older excerpts never go to the AI provider."""
    tokens = re.findall(r"[^\W\d_]{3,32}", message.casefold())
    keywords = list(dict.fromkeys(word for word in tokens if word not in RECALL_STOP))[:8]
    turns = profile.turns.order_by("-id").exclude(question__iregex=RECALL_CUE.pattern.removesuffix(r"\b") + r"\y")
    if keywords:
        queries = [SearchQuery(word, config="simple") for word in keywords]
        query = queries[0]
        for extra in queries[1:]:
            query |= extra
        vector = SearchVector("question", config="simple")
        turns = (
            turns.alias(search_text=vector)
            .filter(search_text=query)
            .annotate(relevance=SearchRank(vector, query))
            .order_by("-relevance", "-id")
        )
    matches = [row for row in turns.values_list("question", "answer")[:8] if not name_request(row[0])][:3]
    if not matches:
        return "I couldn’t find a matching exchange in your saved chats. Try a topic you mentioned before."
    excerpts = "\n\n".join(
        f"You asked: {question[:240]}\nPrevious reply: {answer[:700]}" for question, answer in matches
    )
    return f"Here’s what I found in your saved chat history.\n\n{excerpts}"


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
        identity_question = name_request(message)
        actions = student_actions(message)
        if identity_question:
            value = (profile.first_name if identity_question == "what is my first name" else
                     profile.surname if identity_question == "what is my surname" else
                     f"{profile.first_name} {profile.surname}")
            answer = f"Your Amaris Assistant profile says your name is {value}."
        elif is_private_recall(message):
            answer = recall_answer(profile, message)
        elif discovery := discovery_filter(message):
            if "error" in discovery:
                answer = discovery["error"]
            elif discovery["kind"] == "courses":
                answer = catalogue_answer(discovery)
            else:
                answer = topic_answer(discovery)
        elif actions:
            answer = "\n\n".join(STUDENT_ACTION_REPLIES[key] for key in actions)
        elif getattr(settings, "OPENAI_API_KEY", ""):
            history = recent_provider_context(profile)
            try:
                answer, _ = answer_website_question(message, history=history)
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
