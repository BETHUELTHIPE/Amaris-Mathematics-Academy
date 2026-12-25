from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core.cache import caches
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Course, CourseCategory
from .student_curriculum import course_enrolment_open
from .views import CourseThrottle


@override_settings(SECURE_SSL_REDIRECT=False)
class CourseCatalogueTests(TestCase):
    def setUp(self):
        caches["public_content"].clear()
        self.category = CourseCategory.objects.create(name="Catalogue", slug="catalogue")

    def course(self, slug, **fields):
        values = {
            "category": self.category,
            "title": "Same title",
            "short_description": "Short",
            "description": "Long",
            "curriculum": "CAPS",
            "academic_level": "Grade 12",
            "price": 100,
            "status": Course.Status.PUBLISHED,
            **fields,
        }
        return Course.objects.create(slug=slug, **values)

    def test_every_published_course_can_be_listed(self):
        expected = {self.course(f"course-{number}").slug for number in range(130)}
        found, page = [], 1
        while True:
            body = self.client.get(reverse("courses-list"), {"page_size": 100, "page": page}).json()
            self.assertEqual(body["count"], 130)
            found += [row["slug"] for row in body["results"]]
            if not body["next"]:
                break
            page += 1
        self.assertEqual(page, 2)
        self.assertEqual(len(found), 130)
        self.assertEqual(set(found), expected)

    def test_page_size_has_a_limit(self):
        for number in range(101):
            self.course(f"course-{number}")
        body = self.client.get(reverse("courses-list"), {"page_size": 5000}).json()
        self.assertEqual(len(body["results"]), 100)

    def test_browsing_many_courses_is_not_cut_off(self):
        # The website server opens every course page for every visitor from one address.
        limit, seconds = CourseThrottle().parse_rate(CourseThrottle().get_rate())
        self.assertGreaterEqual(limit * 3600 / seconds, 6000)


@override_settings(SECURE_SSL_REDIRECT=False)
class CourseAdminNoticeTests(TestCase):
    def setUp(self):
        self.category = CourseCategory.objects.create(name="Notices", slug="notices")
        self.client.force_login(get_user_model().objects.create_superuser("course-admin", "c@example.com", "x"))

    def add(self, **fields):
        data = {
            "category": self.category.pk,
            "title": "New course",
            "slug": "new-course",
            "short_description": "Short",
            "description": "Long",
            "curriculum": "CAPS",
            "academic_level": "Grade 12",
            "price": "100",
            "outcomes": "",
            "estimated_hours": "1",
            "order": "0",
            "status": "published",
            "modules-TOTAL_FORMS": "0",
            "modules-INITIAL_FORMS": "0",
            "resources-TOTAL_FORMS": "0",
            "resources-INITIAL_FORMS": "0",
            **fields,
        }
        response = self.client.post(reverse("admin:content_course_add"), data)
        self.assertEqual(response.status_code, 302, getattr(response, "context", None) and response.context["errors"])
        return " ".join(str(message) for message in get_messages(response.wsgi_request))

    def test_a_published_course_has_no_warning(self):
        notices = self.add()
        self.assertNotIn("not on the website", notices)
        self.assertNotIn("no student can enrol", notices)

    def test_the_admin_is_told_when_a_course_is_not_visible(self):
        self.assertIn("not on the website", self.add(status="draft"))
        tomorrow = timezone.localtime() + timedelta(days=1)
        later = {"publish_at_0": tomorrow.strftime("%Y-%m-%d"), "publish_at_1": "10:00:00"}
        self.assertIn("once its publish date", self.add(slug="later", **later))

    def test_the_admin_is_told_when_nobody_can_enrol(self):
        course = self.old_course()
        response = self.client.post(
            reverse("admin:content_course_changelist") + "?status__exact=draft",
            {"action": "publish_selected", "_selected_action": [course.pk]},
        )
        self.assertIn("no student can enrol", " ".join(map(str, get_messages(response.wsgi_request))))

    def old_course(self):
        return Course.objects.create(
            category=self.category,
            title="Mathematics N4",
            slug="n4",
            short_description="Short",
            description="Long",
            curriculum="NATED",
            academic_level="TVET N4",
            price=100,
        )

    def test_new_courses_use_the_levels_students_register_with(self):
        for level in (2, 3, 4):
            self.add(slug=f"ncv-{level}", curriculum="NC(V)", academic_level=f"NCV Level {level}")
        self.assertEqual(Course.objects.filter(category=self.category).count(), 3)
        url = reverse("admin:content_course_add")
        # "N4" alone also matches the page's random security token now and then.
        self.assertNotContains(self.client.get(url), "TVET N4")
        for curriculum, level in (("NATED", "TVET N4"), ("CAPS", "NCV Level 2")):
            with self.assertRaises(AssertionError):
                self.add(slug="refused", curriculum=curriculum, academic_level=level)
        self.assertFalse(Course.objects.filter(slug="refused").exists())

    def test_an_existing_n4_course_can_still_be_edited(self):
        course = self.old_course()
        url = reverse("admin:content_course_change", args=[course.pk])
        form = self.client.get(url).context["adminform"].form
        values = {name: form[name].value() for name in form.fields if name not in ("cover_image", "publish_at")}
        data = {name: value for name, value in values.items() if value is not None and value is not False}
        data |= {"outcomes": "", "price": "200"}
        for prefix in ("modules", "resources"):
            data |= {f"{prefix}-TOTAL_FORMS": "0", f"{prefix}-INITIAL_FORMS": "0"}
        self.assertEqual(self.client.post(url, data).status_code, 302)
        course.refresh_from_db()
        self.assertEqual((course.curriculum, course.academic_level, course.price), ("NATED", "TVET N4", 200))

    def test_enrolment_labels_match_the_students_choices(self):
        for labels in (("caps", "grade 9"), ("CAPS / IEB", "Grade 12"), ("Higher Education", "University")):
            self.assertTrue(course_enrolment_open(*labels), labels)
        for labels in (("CAPS", "Grades 9–11"), ("NATED", "TVET N4"), ("", "")):
            self.assertFalse(course_enrolment_open(*labels), labels)
