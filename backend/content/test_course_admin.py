from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Course, CourseCategory, CourseModule, Lesson, ResourceAsset


def rows(prefix, *items, initial=0):
    data = {f"{prefix}-TOTAL_FORMS": str(len(items)), f"{prefix}-INITIAL_FORMS": str(initial)}
    for number, item in enumerate(items):
        data |= {f"{prefix}-{number}-{name}": value for name, value in item.items()}
    return data


@override_settings(SECURE_SSL_REDIRECT=False)
class CourseAdminTests(TestCase):
    def setUp(self):
        self.category = CourseCategory.objects.create(name="Admin course", slug="admin-course")
        self.client.force_login(get_user_model().objects.create_superuser("course-builder", "b@example.com", "x"))

    def post(self, name, data, *args):
        response = self.client.post(reverse(f"admin:content_{name}", args=args), data)
        context = getattr(response, "context", None)
        self.assertEqual(response.status_code, 302, context and context["errors"])
        return " ".join(map(str, get_messages(response.wsgi_request)))

    def add_course(self, *modules, **changes):
        data = {
            "category": self.category.pk,
            "title": "Grade 11 Algebra",
            "slug": "grade-11-algebra",
            "short_description": "Short",
            "description": "Long",
            "curriculum": "CAPS",
            "academic_level": "Grade 11",
            "outcomes": "Solve equations\n\n  Draw graphs ",
            "price": "950",
            "estimated_hours": "0",
            "order": "0",
            "status": "published",
            **rows("modules", *modules),
            **rows("resources"),
            **changes,
        }
        notices = self.post("course_add", data)
        return Course.objects.get(slug=data["slug"]), notices

    def test_a_course_can_be_filled_in_with_plain_text(self):
        course, _notices = self.add_course(
            {"title": "Week 1", "order": "", "is_published": "on"}, {"title": "Week 2", "order": ""}
        )
        self.assertEqual(course.outcomes, ["Solve equations", "Draw graphs"])
        self.assertEqual(
            list(course.modules.values_list("title", "order", "is_published")),
            [("Week 1", 1, True), ("Week 2", 2, False)],
        )
        page = self.client.get(reverse("admin:content_course_change", args=[course.pk]))
        self.assertContains(page, "Solve equations\nDraw graphs")
        self.assertContains(page, "Add lessons")

    def test_new_modules_lessons_and_files_start_published(self):
        for page, prefix in (("course_add", "modules"), ("course_add", "resources"), ("coursemodule_add", "lessons")):
            response = self.client.get(reverse(f"admin:content_{page}"))
            formset = next(f.formset for f in response.context["inline_admin_formsets"] if f.formset.prefix == prefix)
            self.assertTrue(formset.empty_form["is_published"].value(), prefix)

    def test_a_typed_order_is_kept_and_others_follow_it(self):
        course, _notices = self.add_course({"title": "A", "order": "5"}, {"title": "B", "order": ""})
        self.assertEqual(list(course.modules.values_list("title", "order")), [("A", 5), ("B", 6)])

    def lessons(self, module, *lessons, **changes):
        data = {
            "course": module.course_id,
            "title": module.title,
            "order": module.order,
            "is_published": "on",
            **rows(
                "lessons", *({"duration_minutes": "0", "order": "", "is_published": "on", **item} for item in lessons)
            ),
            **changes,
        }
        return self.post("coursemodule_change", data, module.pk)

    def test_lessons_with_the_same_name_can_all_be_opened(self):
        course, notices = self.add_course({"title": "Week 1", "order": ""}, {"title": "Week 2", "order": ""})
        self.assertIn("no published lesson", notices)
        first, second = course.modules.all()
        self.lessons(first, {"title": "Introduction"}, {"title": "Introduction"})
        self.lessons(second, {"title": "Introduction"})
        found = Lesson.objects.filter(module__course=course).values_list("slug", flat=True)
        self.assertEqual(sorted(found), ["introduction", "introduction-2", "introduction-3"])
        self.assertEqual(list(first.lessons.values_list("order", flat=True)), [1, 2])

    def test_a_lesson_page_fills_in_its_order_and_address_and_takes_files(self):
        course, _notices = self.add_course({"title": "Week 1", "order": "", "is_published": "on"})
        module = course.modules.get()
        for _ in range(2):
            self.post(
                "lesson_add",
                {
                    "module": module.pk,
                    "title": "Factors",
                    "slug": "",
                    "order": "",
                    "duration_minutes": "0",
                    "is_published": "on",
                    **rows(
                        "resources",
                        {
                            "title": "Worksheet",
                            "resource_type": "worksheet",
                            "is_published": "on",
                            "student_download_allowed": "on",
                            "file": SimpleUploadedFile("work.pdf", b"%PDF-1.4 test"),
                        },
                    ),
                },
            )
        self.assertEqual(list(module.lessons.values_list("slug", "order")), [("factors", 1), ("factors-2", 2)])
        files = ResourceAsset.objects.filter(course=course)
        self.addCleanup(lambda: [file.file.delete(save=False) for file in files])
        self.assertEqual([file.lesson.slug for file in files.order_by("lesson__order")], ["factors", "factors-2"])

    def test_the_admin_is_warned_only_about_courses_without_lessons(self):
        course, _notices = self.add_course({"title": "Week 1", "order": "", "is_published": "on"})
        self.lessons(course.modules.get(), {"title": "Start"})
        empty = Course.objects.create(
            category=self.category,
            title="Empty",
            slug="empty",
            curriculum="CAPS",
            academic_level="Grade 9",
            price=Decimal(1),
        )
        response = self.client.post(
            reverse("admin:content_course_changelist"),
            {"action": "publish_selected", "_selected_action": [course.pk, empty.pk]},
        )
        notices = " ".join(map(str, get_messages(response.wsgi_request)))
        self.assertIn("lesson to open yet: Empty.", notices)

    def test_the_front_page_leads_to_adding_courses(self):
        page = self.client.get(reverse("admin:index"))
        self.assertContains(page, reverse("admin:content_course_upload"))
        self.assertContains(page, reverse("admin:content_course_add"))

    def test_lessons_and_modules_link_back_to_their_course(self):
        course, _notices = self.add_course({"title": "Week 1", "order": ""})
        module = CourseModule.objects.get(course=course)
        self.lessons(module, {"title": "Start"})
        back = reverse("admin:content_course_change", args=[course.pk])
        for name, record in (("coursemodule", module), ("lesson", module.lessons.get())):
            self.assertContains(self.client.get(reverse(f"admin:content_{name}_change", args=[record.pk])), back)
