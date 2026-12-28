"""A school's own pages: ask for an account, add learners and teachers, and follow the learners who agreed."""

from datetime import timedelta

from django.db import IntegrityError
from django.db.models import Avg, Case, Count, IntegerField, Max, Q, When
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from openpyxl import Workbook
from openpyxl.styles import Font
from rest_framework import serializers
from rest_framework.exceptions import APIException, PermissionDenied
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from .course_upload import XLSX_TYPE
from .live_students import student_progress
from .models import Enrollment, StudentRecord
from .school_account_models import SchoolAccount, SchoolLearner, SchoolStaff
from .services import school_accounts, school_tutors, school_uploads
from .services.school_accounts import SchoolAccountError
from .student_curriculum import COURSE_LEVELS, CURRICULUM_CHOICES
from .student_page_models import StudentPageView
from .student_views import StudentAPIView
from .tutor_academic_models import TutorAcademicRecord
from .tutor_application_views import ApplicantAuthentication

PER_PAGE = 50
ACTIVE = timedelta(days=7)
ALL_LEVELS = ("Grade 7", *COURSE_LEVELS)
Shares = SchoolLearner.Status


class NotAllowed(APIException):
    status_code = 409


class SchoolAPIView(APIView):
    """For any verified sign-in. A school's staff need no student record."""

    authentication_classes = (ApplicantAuthentication,)
    permission_classes = (IsAuthenticated,)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    def handle_exception(self, exc):
        return super().handle_exception(NotAllowed(str(exc)) if isinstance(exc, SchoolAccountError) else exc)

    def person(self, *, manager=False) -> SchoolStaff:
        person = school_accounts.staff_member(self.request.user.id, self.request.user.email)
        if person is None or (manager and person.role != SchoolStaff.Role.MANAGER):
            raise PermissionDenied("Your school account does not allow this.")
        return person


def visible_learners(person: SchoolStaff):
    """A manager sees the whole list. A teacher sees only learners who agreed, in the teacher's grades."""
    learners = SchoolLearner.objects.filter(account=person.account).filter(Q(student=None) | Q(student__is_active=True))
    if person.role == SchoolStaff.Role.MANAGER:
        return learners
    learners = learners.filter(status=Shares.AGREED)
    return learners.filter(student__academic_level__in=person.levels) if person.levels else learners


def figures(students) -> dict[int, dict]:
    """The same few figures for each learner, in four questions to the database however many there are."""
    found: dict[int, dict] = {}
    for row in (
        TutorAcademicRecord.objects.filter(booking__student__in=students)
        .order_by()
        .values("booking__student")
        .annotate(
            mark=Avg("score"),
            marked=Count("score"),
            attended=Count("pk", filter=Q(attendance="attended")),
            missed=Count("pk", filter=Q(attendance="missed")),
        )
    ):
        found.setdefault(row["booking__student"], {}).update(
            mark=None if row["mark"] is None else round(row["mark"]),
            marked=row["marked"],
            attended=row["attended"],
            missed=row["missed"],
        )
    for row in (
        Enrollment.objects.filter(student__in=students, status__in=("active", "completed"))
        .order_by()
        .values("student")
        .annotate(progress=Avg("progress_percent"), courses=Count("pk"))
    ):
        found.setdefault(row["student"], {}).update(progress=round(row["progress"]), courses=row["courses"])
    for pk, seen in (
        StudentPageView.objects.filter(student__in=students)
        .order_by()
        .values("student")
        .annotate(seen=Max("last_seen_at"))
        .values_list("student", "seen")
    ):
        found.setdefault(pk, {})["last_seen"] = seen
    return found


class LearnerRowSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    class_name = serializers.CharField(allow_blank=True)
    status = serializers.ChoiceField(choices=Shares.choices)
    # What became of the email with the learner's sign-in details. Empty when the school did not upload them.
    invite = serializers.ChoiceField(choices=("", "queued", "sent", "opened", "failed"), allow_blank=True)
    # Only the address the school typed itself. A learner who joined with the link shares no address.
    email = serializers.CharField(allow_blank=True)
    student_number = serializers.CharField(allow_blank=True)
    level = serializers.CharField(allow_blank=True)
    curriculum = serializers.CharField(allow_blank=True)
    mark = serializers.IntegerField(allow_null=True)
    marked = serializers.IntegerField()
    attended = serializers.IntegerField()
    missed = serializers.IntegerField()
    progress = serializers.IntegerField(allow_null=True)
    courses = serializers.IntegerField()
    last_seen = serializers.DateTimeField(allow_null=True)


def invite_state(link: SchoolLearner) -> str:
    if not link.invite_wanted_at or link.status != Shares.WAITING:
        return ""
    if link.opened_at:
        return "opened"
    if link.invited_at:
        return "sent"
    return "failed" if link.invite_tries >= school_uploads.MAX_TRIES else "queued"


def learner_rows(learners) -> list[dict]:
    learners = list(learners)
    known = figures([link.student_id for link in learners if link.status == Shares.AGREED])
    rows = []
    for link in learners:
        student: StudentRecord | None = link.student if link.status == Shares.AGREED else None
        rows.append(
            {
                "id": link.pk,
                "name": f"{student.first_name} {student.last_name}".strip() if student else link.name,
                "class_name": link.class_name,
                "status": link.status,
                "invite": invite_state(link),
                "email": link.email if link.added_by_school else "",
                # Before a learner agrees, the school sees only what it uploaded and the number kept for them.
                "student_number": (student.student_number or "") if student else link.student_number,
                "level": student.academic_level if student else link.academic_level,
                "curriculum": (
                    student.get_curriculum_display() if student else dict(CURRICULUM_CHOICES).get(link.curriculum, "")
                ),
                **{"mark": None, "marked": 0, "attended": 0, "missed": 0, "progress": None, "courses": 0},
                "last_seen": None,
                **(known.get(student.pk, {}) if student else {}),
            }
        )
    return rows


class SchoolStateSerializer(serializers.Serializer):
    state = serializers.ChoiceField(choices=("none", "waiting", "refused", "open"))
    school = serializers.CharField(required=False)
    place = serializers.CharField(required=False)
    name = serializers.CharField(required=False)
    role = serializers.ChoiceField(choices=SchoolStaff.Role.choices, required=False)
    levels = serializers.ListField(child=serializers.CharField(), required=False)
    join_code = serializers.CharField(required=False)
    counts = serializers.DictField(required=False)
    grades = serializers.ListField(child=serializers.DictField(), required=False)
    uploads = serializers.BooleanField(required=False)
    listed = serializers.ListField(child=serializers.CharField(), required=False)


class SchoolView(SchoolAPIView):
    @extend_schema(responses=SchoolStateSerializer)
    def get(self, request):
        person = school_accounts.staff_member(request.user.id, request.user.email)
        if person is None:
            asked = SchoolAccount.objects.filter(applicant_id=request.user.id).select_related("school").first()
            if asked is None:
                return Response({"state": "none"})
            state = "waiting" if asked.status == SchoolAccount.Status.WAITING else "refused"
            return Response({"state": state, "school": asked.school.name, "place": asked.school.place})
        learners = visible_learners(person)
        agreed = learners.filter(status=Shares.AGREED)
        marks = TutorAcademicRecord.objects.filter(booking__student__in=agreed.values("student"), score__isnull=False)
        courses = Enrollment.objects.filter(student__in=agreed.values("student"), status__in=("active", "completed"))
        active = StudentPageView.objects.filter(
            student__in=agreed.values("student"), last_seen_at__gte=timezone.now() - ACTIVE
        )
        mark, progress = marks.aggregate(n=Avg("score"))["n"], courses.aggregate(n=Avg("progress_percent"))["n"]
        manager = person.role == SchoolStaff.Role.MANAGER
        grades = agreed.order_by().values("student__academic_level").annotate(n=Count("pk"))
        listed = {row["student__academic_level"] for row in grades}
        listed.update(learners.exclude(status=Shares.AGREED).values_list("academic_level", flat=True))
        order = {level: place for place, level in enumerate(ALL_LEVELS)}
        return Response(
            {
                "state": "open",
                "school": person.account.school.name,
                "place": person.account.school.place,
                "name": person.name,
                "role": person.role,
                "levels": person.levels,
                **(
                    {"join_code": person.account.join_code, "uploads": school_uploads.uploads_ready()}
                    if manager
                    else {}
                ),
                "counts": {
                    "agreed": agreed.count(),
                    "waiting": learners.filter(status=Shares.WAITING).count(),
                    "stopped": learners.filter(status=Shares.STOPPED).count(),
                    "emails": school_uploads.waiting_emails().filter(account=person.account).count() if manager else 0,
                    "active": active.values("student").distinct().count(),
                    "mark": None if mark is None else round(mark),
                    "progress": None if progress is None else round(progress),
                },
                "listed": sorted(listed & order.keys(), key=lambda level: order[level]),
                "grades": sorted(
                    ({"level": row["student__academic_level"], "learners": row["n"]} for row in grades),
                    key=lambda row: order.get(row["level"], len(order)),
                ),
            }
        )


class SchoolApplySerializer(serializers.Serializer):
    school_code = serializers.CharField(max_length=40)
    name = serializers.CharField(min_length=2, max_length=120)
    position = serializers.CharField(min_length=2, max_length=80)
    phone = serializers.RegexField(r"^\+?[0-9 ()-]{7,30}$", max_length=30)
    # The school answers for having its parents' permission. Each learner is still asked too.
    permission = serializers.BooleanField()

    def validate_permission(self, value):
        if not value:
            raise serializers.ValidationError("Confirm that you act for the school and have permission.")
        return value


class SchoolApplyView(SchoolAPIView):
    @extend_schema(request=SchoolApplySerializer, responses=SchoolStateSerializer)
    def post(self, request):
        form = SchoolApplySerializer(data=request.data)
        form.is_valid(raise_exception=True)
        values = form.validated_data
        account = school_accounts.apply(
            request.user.id,
            request.user.email,
            code=values["school_code"],
            name=values["name"],
            position=values["position"],
            phone=values["phone"],
        )
        return Response({"state": "waiting", "school": account.school.name, "place": account.school.place}, status=201)


class SchoolJoinCodeView(SchoolAPIView):
    @extend_schema(request=None, responses={204: None})
    def post(self, request):
        """A new code, when the old one reached people who are not learners of the school."""
        school_accounts.change_join_code(self.person(manager=True).account)
        return Response(status=204)


class LearnerFilterSerializer(serializers.Serializer):
    q = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    level = serializers.CharField(max_length=100, required=False, allow_blank=True, default="")
    status = serializers.ChoiceField(choices=["", *Shares.values], required=False, allow_blank=True, default="")
    page = serializers.IntegerField(min_value=1, max_value=1000, required=False, default=1)


class LearnerInputSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=300, required=False, allow_blank=True)
    email = serializers.CharField(max_length=300, allow_blank=True)
    class_name = serializers.CharField(max_length=100, required=False, allow_blank=True)


class LearnersInputSerializer(serializers.Serializer):
    learners = LearnerInputSerializer(many=True, allow_empty=False, max_length=school_accounts.MAX_ROWS)


class LearnersPageSerializer(serializers.Serializer):
    learners = LearnerRowSerializer(many=True)
    found = serializers.IntegerField()
    page = serializers.IntegerField()
    pages = serializers.IntegerField()


class AddedSerializer(serializers.Serializer):
    added = serializers.IntegerField()
    updated = serializers.IntegerField()
    wrong = serializers.ListField(child=serializers.CharField())


def in_level(level: str) -> Q:
    """The learner's own grade once they agreed, and until then the grade that the school uploaded."""
    return Q(status=Shares.AGREED, student__academic_level=level) | (~Q(status=Shares.AGREED) & Q(academic_level=level))


def filtered_learners(request, person):
    form = LearnerFilterSerializer(data=request.query_params)
    form.is_valid(raise_exception=True)
    wanted = form.validated_data
    # Grade 8 before Grade 10. Learners whose grade the school may not know yet come last.
    grade = Case(
        *(When(in_level(name), then=place) for place, name in enumerate(ALL_LEVELS)),
        default=len(ALL_LEVELS),
        output_field=IntegerField(),
    )
    learners = visible_learners(person).select_related("student").order_by(grade, "class_name", "name", "pk")
    for word in wanted["q"].split()[:6]:
        # A learner's own details are searched only once they agreed to share them.
        shared = Q(status=Shares.AGREED) & (
            Q(student__first_name__icontains=word)
            | Q(student__last_name__icontains=word)
            | Q(student__student_number__icontains=word)
        )
        typed = Q(name__icontains=word) | Q(class_name__icontains=word) | Q(student_number__icontains=word)
        learners = learners.filter(typed | shared)
    if wanted["level"]:
        learners = learners.filter(in_level(wanted["level"]))
    if wanted["status"]:
        learners = learners.filter(status=wanted["status"])
    return learners, wanted["page"]


class SchoolLearnersView(SchoolAPIView):
    @extend_schema(
        operation_id="v1_school_learners_list", parameters=[LearnerFilterSerializer], responses=LearnersPageSerializer
    )
    def get(self, request):
        learners, page = filtered_learners(request, self.person())
        found = learners.count()
        pages = max(1, -(-found // PER_PAGE))
        page = min(page, pages)
        rows = learner_rows(learners[(page - 1) * PER_PAGE : page * PER_PAGE])
        return Response(
            {"learners": LearnerRowSerializer(rows, many=True).data, "found": found, "page": page, "pages": pages}
        )

    @extend_schema(request=LearnersInputSerializer, responses=AddedSerializer)
    def post(self, request):
        person = self.person(manager=True)
        form = LearnersInputSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        return Response(school_accounts.add_learners(person.account, form.validated_data["learners"]))


class UploadInputSerializer(serializers.Serializer):
    file = serializers.FileField(max_length=200)
    # The school answers for having its parents' permission to give us these details.
    permission = serializers.BooleanField()

    def validate_file(self, file):
        if not file.name.lower().endswith((".xlsx", ".csv")) or file.size > school_uploads.MAX_FILE_BYTES:
            raise serializers.ValidationError("Choose an Excel file (.xlsx) of up to 5 MB.")
        return file

    def validate_permission(self, value):
        if not value:
            raise serializers.ValidationError("Tick the box about permission first.")
        return value


class UploadedSerializer(serializers.Serializer):
    learners = serializers.IntegerField()
    added = serializers.IntegerField()
    emails = serializers.IntegerField()


class SchoolUploadView(SchoolAPIView):
    parser_classes = (MultiPartParser,)

    @extend_schema(request=UploadInputSerializer, responses=UploadedSerializer)
    def post(self, request):
        """Save every learner in the file and email them, or say what is wrong and save nothing."""
        person = self.person(manager=True)
        form = UploadInputSerializer(data=request.data)
        if not form.is_valid():
            return Response({"problems": [str(e) for errors in form.errors.values() for e in errors]}, status=400)
        file = form.validated_data["file"]
        try:
            rows = school_uploads.read_learners(file.name, file.read())
        except school_uploads.UploadProblems as exc:
            return Response({"problems": exc.problems}, status=400)
        return Response(school_uploads.upload(person.account, rows))


class SchoolUploadTemplateView(SchoolAPIView):
    @extend_schema(responses={(200, XLSX_TYPE): OpenApiTypes.BINARY})
    def get(self, request):
        """An empty sheet with the right headings and the choices for curriculum and grade."""
        school = self.person(manager=True).account.school.name
        response = HttpResponse(content_type=XLSX_TYPE)
        response["Content-Disposition"] = 'attachment; filename="amaris-learners.xlsx"'
        school_uploads.template(school).save(response)
        return response


class SchoolInviteView(SchoolAPIView):
    @extend_schema(request=None, responses={204: None})
    def post(self, request, pk):
        """Send one learner a new email with a new link."""
        school_uploads.send_again(self.person(manager=True).account, pk)
        return Response(status=204)


class WelcomeSerializer(serializers.Serializer):
    name = serializers.CharField()
    school = serializers.CharField()
    email = serializers.CharField()
    student_number = serializers.CharField()
    level = serializers.CharField()


class WelcomeInputSerializer(serializers.Serializer):
    password = serializers.RegexField(
        r"^(?=.*[a-z])(?=.*[A-Z])(?=.*[0-9])(?=.*[^A-Za-z0-9]).{12,72}$", trim_whitespace=False
    )
    terms = serializers.BooleanField()

    def validate_terms(self, value):
        if not value:
            raise serializers.ValidationError("Accept the Terms and Privacy Policy.")
        return value


class WelcomeView(APIView):
    """Opened with the private link in the learner's email, to choose a password."""

    authentication_classes = ()
    permission_classes = (AllowAny,)
    # Every learner arrives through the website's own address, and the link cannot be guessed.
    throttle_classes = ()

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "private, no-store"
        return response

    @extend_schema(responses=WelcomeSerializer)
    def get(self, request, token):
        learner = get_object_or_404(school_uploads.learner_for_link(token))
        return Response(
            {
                "name": learner.first_name,
                "school": learner.account.school.name,
                "email": learner.email,
                "student_number": learner.student_number,
                "level": learner.academic_level,
            }
        )

    @extend_schema(request=WelcomeInputSerializer, responses={201: OpenApiTypes.OBJECT})
    def post(self, request, token):
        form = WelcomeInputSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        try:
            email = school_uploads.open_account(token, form.validated_data["password"])
        except SchoolAccountError as exc:
            exists = isinstance(exc, school_uploads.AccountExists)
            return Response({"detail": str(exc), "exists": exists}, status=409)
        return Response({"email": email}, status=201)


class LearnerDetailSerializer(serializers.Serializer):
    learner = LearnerRowSerializer()
    classes = serializers.ListField(child=serializers.DictField())
    courses = serializers.ListField(child=serializers.DictField())


class SchoolLearnerView(SchoolAPIView):
    @extend_schema(responses=LearnerDetailSerializer)
    def get(self, request, pk):
        links = visible_learners(self.person()).filter(status=Shares.AGREED).select_related("student")
        link = get_object_or_404(links, pk=pk)
        classes, courses = student_progress(link.student, timezone.now())
        return Response(
            {"learner": LearnerRowSerializer(learner_rows([link])[0]).data, "classes": classes, "courses": courses}
        )

    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        """Take a learner off the school's list. Their own account stays as it is."""
        get_object_or_404(SchoolLearner, account=self.person(manager=True).account, pk=pk).delete()
        return Response(status=204)


EXCEL = (
    ("Name", "name"),
    ("Class", "class_name"),
    ("Student number", "student_number"),
    ("Curriculum", "curriculum"),
    ("Grade or level", "level"),
    ("Sharing", "sharing"),
    ("Average class mark %", "mark"),
    ("Classes marked", "marked"),
    ("Classes attended", "attended"),
    ("Classes missed", "missed"),
    ("Courses", "courses"),
    ("Average course progress %", "progress"),
    ("Last on the website", "seen"),
)


class SchoolLearnersExcelView(SchoolAPIView):
    @extend_schema(parameters=[LearnerFilterSerializer], responses={(200, XLSX_TYPE): OpenApiTypes.BINARY})
    def get(self, request):
        learners, _ = filtered_learners(request, self.person())
        book = Workbook()
        sheet = book.active
        sheet.title = "Learners"
        sheet.append([heading for heading, _ in EXCEL])
        for cell in sheet[1]:
            cell.font = Font(bold=True)
            sheet.column_dimensions[cell.column_letter].width = len(str(cell.value)) + 4
        sheet.column_dimensions["A"].width = 32
        sheet.freeze_panes = "A2"
        for number, row in enumerate(learner_rows(learners), 2):
            row["sharing"] = Shares(row["status"]).label
            row["seen"] = f"{timezone.localtime(row['last_seen']):%Y-%m-%d}" if row["last_seen"] else ""
            for column, (_, field) in enumerate(EXCEL, 1):
                cell = sheet.cell(number, column, row[field])
                if isinstance(row[field], str):
                    # A name that starts with "=" must stay text and never run as a formula.
                    cell.data_type = "s"
        response = HttpResponse(content_type=XLSX_TYPE)
        response["Content-Disposition"] = f'attachment; filename="learners-{timezone.localdate()}.xlsx"'
        book.save(response)
        return response


class SchoolTutorSerializer(serializers.Serializer):
    name = serializers.CharField()
    number = serializers.CharField()


class GradeTutorsSerializer(serializers.Serializer):
    grade = serializers.CharField()
    tutors = SchoolTutorSerializer(many=True)


class SchoolTutorsView(SchoolAPIView):
    @extend_schema(responses=GradeTutorsSerializer(many=True))
    def get(self, request):
        """The Amaris tutors for each grade. A teacher sees those of the teacher's grades."""
        person = self.person()
        return Response(
            [
                {"grade": label, "tutors": [{"name": t.name, "number": t.tutor_number or ""} for t in tutors]}
                for (_, level), label, tutors in school_tutors.tutors_by_grade(person.account)
                if not person.levels or level in person.levels
            ]
        )


class StaffInputSerializer(serializers.Serializer):
    name = serializers.CharField(min_length=2, max_length=120)
    email = serializers.EmailField(max_length=254)
    role = serializers.ChoiceField(choices=SchoolStaff.Role.choices)
    levels = serializers.ListField(
        child=serializers.ChoiceField(choices=ALL_LEVELS), required=False, default=list, max_length=len(ALL_LEVELS)
    )


class StaffSerializer(serializers.ModelSerializer):
    signed_in = serializers.SerializerMethodField()
    you = serializers.SerializerMethodField()

    class Meta:
        model = SchoolStaff
        fields = ("id", "name", "email", "role", "levels", "signed_in", "you")

    def get_signed_in(self, person) -> bool:
        return person.supabase_user_id is not None

    def get_you(self, person) -> bool:
        return person.pk == self.context.get("you")


class SchoolStaffView(SchoolAPIView):
    @extend_schema(responses=StaffSerializer(many=True))
    def get(self, request):
        person = self.person(manager=True)
        return Response(StaffSerializer(person.account.staff.all(), many=True, context={"you": person.pk}).data)

    @extend_schema(request=StaffInputSerializer, responses=StaffSerializer)
    def post(self, request):
        person = self.person(manager=True)
        form = StaffInputSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        added = school_accounts.add_teacher(person.account, **form.validated_data)
        return Response(StaffSerializer(added, context={"you": person.pk}).data, status=201)


class SchoolStaffMemberView(SchoolAPIView):
    @extend_schema(responses={204: None})
    def delete(self, request, pk):
        person = self.person(manager=True)
        school_accounts.remove_staff(person.account, pk, person)
        return Response(status=204)


# The learner's side


class SharingSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    school = serializers.CharField()
    place = serializers.CharField()
    status = serializers.ChoiceField(choices=Shares.choices)


class SharingAnswerSerializer(serializers.Serializer):
    id = serializers.IntegerField(required=False)
    code = serializers.CharField(max_length=40, required=False)
    agrees = serializers.BooleanField()


class CodeSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=40)


class SchoolNameSerializer(serializers.Serializer):
    school = serializers.CharField()
    place = serializers.CharField()


class StudentSchoolSharingView(StudentAPIView):
    """The learner decides which schools see their progress, and can stop at any time."""

    def handle_exception(self, exc):
        return super().handle_exception(NotAllowed(str(exc)) if isinstance(exc, SchoolAccountError) else exc)

    def _state(self):
        return Response(
            [
                {
                    "id": link.pk,
                    "school": link.account.school.name,
                    "place": link.account.school.place,
                    "status": link.status,
                }
                for link in school_accounts.links_for(self.student)
            ]
        )

    @extend_schema(responses=SharingSerializer(many=True))
    def get(self, request):
        return self._state()

    @extend_schema(request=SharingAnswerSerializer, responses=SharingSerializer(many=True))
    def post(self, request):
        form = SharingAnswerSerializer(data=request.data)
        form.is_valid(raise_exception=True)
        values = form.validated_data
        try:
            if values.get("id"):
                school_accounts.answer(self.student, values["id"], agrees=values["agrees"])
            elif values.get("code") and values["agrees"]:
                school_accounts.join(self.student, values["code"])
            else:
                raise serializers.ValidationError({"detail": "Choose a school."})
        except IntegrityError as exc:
            raise SchoolAccountError("Contact Amaris: another account already uses your place at this school.") from exc
        return self._state()


class StudentSchoolCodeView(StudentAPIView):
    @extend_schema(parameters=[CodeSerializer], responses=SchoolNameSerializer)
    def get(self, request):
        """Which school a code belongs to, so that the learner knows before they agree."""
        form = CodeSerializer(data=request.query_params)
        form.is_valid(raise_exception=True)
        account = school_accounts.account_for_code(form.validated_data["code"])
        if account is None:
            return Response({"detail": "This code does not work."}, status=404)
        return Response({"school": account.school.name, "place": account.school.place})
