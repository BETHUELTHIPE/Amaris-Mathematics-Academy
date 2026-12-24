import io

from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Group, User
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from .course_upload import COLUMNS, MAX_ROWS, parse_price
from .models import Course, CourseCategory
from .student_curriculum import COURSE_LEVELS

HEADINGS = [label for label, *_ in COLUMNS]


def row(title, **changes):
    values = {
        "Title": title,
        "Category": "School maths",
        "Curriculum": "CAPS",
        "Level": "Grade 12",
        "Price": 950,
        "Short description": "Short",
        "Full description": "Long",
        "Outcomes": "Solve equations; Draw graphs",
        "Hours": 28,
    }
    values.update(changes)
    return [values[heading] for heading in HEADINGS]


def excel(*rows, headings=HEADINGS):
    workbook, output = Workbook(), io.BytesIO()
    for values in (headings, *rows):
        workbook.active.append(values)
    workbook.save(output)
    return SimpleUploadedFile("courses.xlsx", output.getvalue())


@override_settings(SECURE_SSL_REDIRECT=False)
class CourseUploadTests(TestCase):
    def setUp(self):
        self.category = CourseCategory.objects.create(name="School maths", slug="school-maths")
        self.publisher = User.objects.create_user("course-uploader", password="x", is_staff=True)
        self.publisher.groups.add(Group.objects.get(name="Academy Content Publishers"))
        self.client.force_login(self.publisher)
        self.url = reverse("admin:content_course_upload")

    def upload(self, file):
        return self.client.post(self.url, {"file": file})

    def problems(self, file):
        response = self.upload(file)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "No courses were added")
        self.assertFalse(Course.objects.filter(category=self.category).exists())
        return response.context["problems"]

    def test_new_categories_are_added_when_asked(self):
        rows = [row("One", Category="Grade 12 Maths"), row("Two", Category="grade 12 maths"), row("Three")]
        self.assertIn("not a category", " ".join(self.problems(excel(*rows))))
        response = self.client.post(self.url, {"file": excel(*rows), "add_categories": "on"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(CourseCategory.objects.get(name="Grade 12 Maths").courses.count(), 2)
        self.assertEqual(self.category.courses.count(), 1)

    def test_a_refused_file_adds_no_categories(self):
        rows = [row("One", Category="Grade 12 Maths"), row("Two", Price="free")]
        self.client.post(self.url, {"file": excel(*rows), "add_categories": "on"})
        self.assertFalse(CourseCategory.objects.filter(name="Grade 12 Maths").exists())

    def test_a_long_list_is_added_as_drafts_then_published_together(self):
        response = self.upload(excel(*(row(f"Course {number}") for number in range(MAX_ROWS))))
        self.assertRedirects(response, reverse("admin:content_course_changelist") + "?status__exact=draft")
        courses = Course.objects.filter(category=self.category)
        self.assertEqual(courses.filter(status="draft", is_published=False).count(), MAX_ROWS)
        self.assertEqual(LogEntry.objects.filter(user=self.publisher).count(), MAX_ROWS)
        course = courses.get(slug="course-7")
        self.assertEqual((course.price, course.estimated_hours), (950, 28))
        self.assertEqual(course.outcomes, ["Solve equations", "Draw graphs"])

        self.client.post(
            reverse("admin:content_course_changelist"),
            {"action": "publish_selected", "select_across": "1", "index": "0", "_selected_action": [course.pk]},
        )
        self.assertEqual(self.client.get(reverse("courses-list")).json()["count"], MAX_ROWS)

    def test_one_mistake_stops_the_whole_file_and_names_the_row(self):
        problems = self.problems(
            excel(
                row("Good"),
                row("good!"),
                [None] * len(HEADINGS),
                row("", Price=""),
                row("Bad values", Category="Nope", Price="free", Hours="ten"),
                row("Negative", Price=-5),
                row("Long", **{"Short description": "x" * 301}),
            )
        )
        text = "\n".join(problems)
        for expected in (
            "Row 3, Title: “good!” is also in row 2.",
            "Row 5, Title: this must be filled in.",
            "Row 5, Price: this must be filled in.",
            "Row 6, Category: “Nope” is not a category. Use one of:",
            "Row 6, Price: “free” is not an amount.",
            "Row 6, Hours: “ten” is not a whole number.",
            "Row 7, Price:",
            "Row 8, Short description:",
        ):
            self.assertIn(expected, text)
        self.assertEqual(len(problems), 8, text)

    def test_tvet_courses_use_ncv_levels_two_to_four(self):
        rows = [row(f"TVET {n}", Curriculum="NC(V)", Level=f"NC(V) Level {n}") for n in (2, 3, 4)]
        self.assertEqual(self.upload(excel(*rows)).status_code, 302)
        levels = Course.objects.filter(category=self.category, curriculum="NC(V)").order_by("academic_level")
        self.assertEqual(
            list(levels.values_list("academic_level", flat=True)), ["NCV Level 2", "NCV Level 3", "NCV Level 4"]
        )
        response = self.upload(excel(row("N4", Curriculum="NATED", Level="TVET N4"), row("Mixed", Level="NCV Level 2")))
        text = "\n".join(response.context["problems"])
        self.assertIn("Row 2, Curriculum: “NATED” is not offered.", text)
        self.assertIn("Row 2, Level: “TVET N4” is not offered.", text)
        self.assertIn("Row 3, Level: CAPS students do not register with NCV Level 2.", text)

    def test_an_existing_course_is_never_changed(self):
        self.upload(excel(row("Algebra")))
        response = self.upload(excel(row("Algebra", Price=1), row("Geometry")))
        self.assertEqual(response.context["problems"], ["Row 2, Title: a course called “Algebra” already exists."])
        self.assertEqual(Course.objects.get(category=self.category).price, 950)

    def test_csv_as_excel_saves_it_in_south_africa(self):
        lines = [";".join(HEADINGS), "Café maths;school maths;caps;grade 9;R1 250,50;Short;Long;;"]
        file = SimpleUploadedFile("courses.csv", "\r\n".join(lines).encode("cp1252"))
        self.assertEqual(self.upload(file).status_code, 302)
        course = Course.objects.get(category=self.category)
        self.assertEqual((course.title, course.curriculum, course.academic_level), ("Café maths", "CAPS", "Grade 9"))
        self.assertEqual(str(course.price), "1250.50")

    def test_prices(self):
        for text, price in (("950", "950"), ("R 950.00", "950.00"), ("1,250", "1250"), ("1,250.5", "1250.5")):
            self.assertEqual(str(parse_price(text)), price)

    def test_unusable_files_are_explained(self):
        self.assertIn("could not be read", self.problems(SimpleUploadedFile("a.xlsx", b"not excel"))[0])
        self.assertIn("Missing: Title", self.problems(excel(headings=["Name"]))[0])
        self.assertIn("no courses", self.problems(excel())[0])
        self.assertIn("more than", self.problems(excel(*(row(f"C{n}") for n in range(MAX_ROWS + 1))))[0])
        response = self.upload(SimpleUploadedFile("courses.pdf", b"x"))
        self.assertContains(response, "Choose an Excel (.xlsx) or CSV file.")

    def test_the_template_can_be_filled_in_and_uploaded(self):
        response = self.client.get(reverse("admin:content_course_upload_template"))
        workbook = load_workbook(io.BytesIO(response.content))
        workbook["Courses"].append(row("From the template", Level=COURSE_LEVELS[0]))
        output = io.BytesIO()
        workbook.save(output)
        response = self.upload(SimpleUploadedFile("courses.xlsx", output.getvalue()))
        self.assertIn("Added 1 course(s) as drafts", " ".join(map(str, get_messages(response.wsgi_request))))

    def test_only_staff_who_may_add_courses_can_use_it(self):
        self.assertContains(self.client.get(reverse("admin:content_course_changelist")), self.url)
        self.client.force_login(User.objects.create_user("viewer", password="x", is_staff=True))
        for url in (self.url, reverse("admin:content_course_upload_template")):
            self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.upload(excel(row("Sneaky"))).status_code, 403)
        self.assertFalse(Course.objects.filter(category=self.category).exists())
