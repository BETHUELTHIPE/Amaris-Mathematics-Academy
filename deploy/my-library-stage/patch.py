from pathlib import Path
import sys

kind, root = sys.argv[1], Path(sys.argv[2])
def patch(path, old, new):
    text = path.read_text()
    if text.count(old) != 1:
        raise RuntimeError(f"Expected one library patch anchor in {path.name}")
    path.write_text(text.replace(old, new, 1))

if kind == "backend":
    urls = root / "content/urls.py"
    patch(urls, "from .library_views import (", "from .student_textbook_views import StudentTextbookListView, StudentTextbookFileView\nfrom .library_views import (")
    marker = '    path("student/library/",'
    patch(urls, marker, '    path("student/library/textbooks/", StudentTextbookListView.as_view(), name="student-textbooks"),\n    path("student/library/textbooks/<slug:book_id>/", StudentTextbookFileView.as_view(), name="student-textbook-file"),\n' + marker)
elif kind == "frontend":
    nav = root / "components/site/dashboard-navigation.tsx"
    patch(nav, 'label: "Library"', 'label: "My Library"')
    page = root / "app/dashboard/library/page.tsx"
    patch(page, "import { LibraryShelf }", 'import { CurriculumTextbookShelf } from "@/components/library/curriculum-textbook-shelf";\nimport { LibraryShelf }')
    patch(page, 'title: "Library — Student Dashboard"', 'title: "My Library — Student Dashboard"')
    patch(page, 'title="Library" description="Find textbooks, worksheets and study notes shared by your tutors and the academy."', 'title="My Library" description="Read and download open textbooks, worksheets and study notes from Amaris."')
    patch(page, "    <Suspense fallback={<LibrarySkeleton />}>", '    <CurriculumTextbookShelf />\n    <h2 className="mt-8 mb-4 text-xl font-bold text-[#0b2347]">Tutor and academy resources</h2>\n    <Suspense fallback={<LibrarySkeleton />}>')
else:
    raise RuntimeError("Unknown component")
