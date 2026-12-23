from uuid import uuid4

from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework import serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle
from rest_framework.views import APIView

from content.authentication import SupabaseStudentAuthentication

from .models import StudentSupportThread, StudentSupportTurn
from .policies import is_explicitly_unhappy, redact_message, support_reply

CONTACT = {"phone": "071 415 6665", "tel": "+27714156665", "email": "bethuelmoukangwe8@gmail.com"}
SATISFACTION_QUESTION = "Are you happy with how I helped resolve your complaint?"
FEEDBACK_REASSURANCE = "Amaris will take your feedback into consideration as we work to improve your experience."
PAGE_SIZE = 30


class SupportRequest(serializers.Serializer):
    action = serializers.ChoiceField(choices=("send", "feedback", "clear"))
    generation = serializers.UUIDField()
    request_id = serializers.UUIDField(required=False)
    kind = serializers.ChoiceField(choices=StudentSupportTurn.Kind.choices, required=False)
    message = serializers.CharField(max_length=1200, required=False)
    outcome = serializers.ChoiceField(choices=StudentSupportTurn.Outcome.choices, required=False)

    def validate(self, data):
        needed = {"send": ("request_id", "kind", "message"), "feedback": ("request_id", "outcome"), "clear": ()}
        if missing := {field: "This field is required." for field in needed[data["action"]] if field not in data}:
            raise serializers.ValidationError(missing)
        return data


class SupportWriteThrottle(UserRateThrottle):
    scope = "student_support"


def as_turn(row):
    closing = ""
    if row.kind == StudentSupportTurn.Kind.SUGGESTION:
        closing = f"Thank you for sharing your suggestion with us. {FEEDBACK_REASSURANCE}"
    elif row.outcome:
        closing = f"Thank you for bringing your complaint to our attention. {FEEDBACK_REASSURANCE}"
    return {
        "id": str(row.request_id),
        "kind": row.kind,
        "message": row.message,
        "reply": row.reply,
        "question": SATISFACTION_QUESTION if row.kind == StudentSupportTurn.Kind.COMPLAINT and not row.outcome else "",
        "outcome": row.outcome,
        "closing": closing,
        "created_at": row.created_at.isoformat(),
    }


def conflict():
    return Response({"detail": "This conversation changed in another tab. Reload it before continuing."}, status=409)


def previous_turn(turn, data):
    if turn.kind != data["kind"] or turn.message != data["message"]:
        return conflict()
    return Response({"turn": as_turn(turn)})


class StudentSupportView(APIView):
    authentication_classes = (SupabaseStudentAuthentication,)
    permission_classes = (IsAuthenticated,)
    throttle_classes = (SupportWriteThrottle,)

    def get_throttles(self):
        data = self.request.data if self.request.method == "POST" else None
        return super().get_throttles() if isinstance(data, dict) and data.get("action") == "send" else []

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    def thread(self, request):
        return StudentSupportThread.objects.get_or_create(student=request.user.student)[0]

    @extend_schema(responses={200: dict})
    def get(self, request):
        thread = self.thread(request)
        history = thread.turns.order_by("-id")
        if before := request.query_params.get("before"):
            validator = serializers.UUIDField()
            cursor = validator.run_validation(before)
            boundary = history.filter(request_id=cursor).values_list("id", flat=True).first()
            if boundary is None:
                return Response({"detail": "That history page is unavailable."}, status=404)
            history = history.filter(id__lt=boundary)
        rows = list(history[: PAGE_SIZE + 1])
        return Response(
            {
                "generation": str(thread.generation),
                "turns": [as_turn(row) for row in reversed(rows[:PAGE_SIZE])],
                "older": str(rows[PAGE_SIZE - 1].request_id) if len(rows) > PAGE_SIZE else None,
                "contact": CONTACT,
            }
        )

    @extend_schema(request=SupportRequest, responses={200: dict})
    def post(self, request):
        form = SupportRequest(data=request.data)
        form.is_valid(raise_exception=True)
        data = form.validated_data
        thread = self.thread(request)
        if data["action"] == "send":
            return self.send(thread, data)

        with transaction.atomic():
            current = StudentSupportThread.objects.select_for_update().get(pk=thread.pk)
            if current.generation != data["generation"]:
                return conflict()
            if data["action"] == "clear":
                current.turns.all().delete()
                current.generation = uuid4()
                current.revision = 0
                current.save(update_fields=["generation", "revision"])
                return Response({"generation": str(current.generation), "turns": [], "older": None, "contact": CONTACT})

            row = current.turns.filter(request_id=data["request_id"], kind=StudentSupportTurn.Kind.COMPLAINT).first()
            if row is None:
                return Response({"detail": "That complaint is unavailable."}, status=404)
            if row.outcome and row.outcome != data["outcome"]:
                return conflict()
            if not row.outcome:
                row.outcome = data["outcome"]
                row.save(update_fields=["outcome"])
            return Response({"turn": as_turn(row)})

    def send(self, thread, data):
        if thread.generation != data["generation"]:
            return conflict()
        data = {**data, "message": redact_message(data["message"])}
        if existing := thread.turns.filter(request_id=data["request_id"]).first():
            return previous_turn(existing, data)
        history = list(thread.turns.order_by("-id").values_list("kind", "message", "reply")[:5])
        unhappy = bool(
            data["kind"] == StudentSupportTurn.Kind.COMPLAINT
            and history
            and history[0][0] == StudentSupportTurn.Kind.COMPLAINT
            and is_explicitly_unhappy(data["message"])
        )
        answer = (
            "The academy admin can review this with you directly."
            if unhappy
            else support_reply(data["kind"], data["message"], history[::-1])
        )

        # The provider can take seconds. Recheck the generation and revision
        # after it returns so a concurrent clear or new message always wins.
        with transaction.atomic():
            current = StudentSupportThread.objects.select_for_update().get(pk=thread.pk)
            if current.generation != thread.generation:
                return conflict()
            if existing := current.turns.filter(request_id=data["request_id"]).first():
                return previous_turn(existing, data)
            if current.revision != thread.revision:
                return conflict()
            row = current.turns.create(
                request_id=data["request_id"],
                kind=data["kind"],
                message=data["message"],
                reply=answer,
                outcome=StudentSupportTurn.Outcome.UNHAPPY if unhappy else "",
            )
            current.revision += 1
            current.save(update_fields=["revision"])
        return Response({"turn": as_turn(row)})
