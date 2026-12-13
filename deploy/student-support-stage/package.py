from pathlib import Path
from shutil import copy2
import sys

source = Path(sys.argv[1])
if sys.argv[2] == "backend":
    app = Path("/app")
    settings = app / "amaris_cms/settings.py"
    urls = app / "content/urls.py"
    for path, marker, addition in [
        (settings, "INSTALLED_APPS = [\n", '    "student_support",\n'),
        (settings, '        "assistant": "30/hour",\n', '        "student_support": "30/hour",\n'),
        (urls, "from rest_framework.routers import DefaultRouter\n", "\nfrom student_support.views import StudentSupportView\n"),
        (urls, '    path("student/notifications/", StudentNotificationsView.as_view(), name="student-notifications"),\n',
         '    path("student/support/", StudentSupportView.as_view(), name="student-support"),\n'),
    ]:
        text = path.read_text()
        assert text.count(marker) == 1
        path.write_text(text.replace(marker, marker + addition))
else:
    app = Path(sys.argv[2])
    for name in (
        "app/api/student-support/route.ts",
        "app/dashboard/complaint-or-suggestion/page.tsx",
        "components/site/student-support-chat.tsx",
        "components/site/student-support-referral.tsx",
        "lib/private-upstream.ts",
    ):
        target = app / name
        assert not target.exists(), target
        target.parent.mkdir(parents=True, exist_ok=True)
        copy2(source / name, target)

    base_auth = app / "lib/auth.ts"
    text = base_auth.read_text()
    updated = (source / "lib/auth.ts").read_text()
    marker = "export async function requireVerifiedStudent("
    start = updated.index("export async function getVerifiedStudentRequestToken")
    assert text.count(marker) == 1 and "getVerifiedStudentRequestToken" not in text
    base_auth.write_text(text.replace(marker, updated[start:updated.index(marker)] + marker))
    nav = app / "components/site/dashboard-navigation.tsx"
    text = nav.read_text()
    assert text.count("  LibraryBig,\n") == text.count('"library" | "profile";') == 1
    profile = '  { key: "profile", label: "Profile & security"'
    assert text.count(profile) == 1
    nav.write_text(
        text.replace("  LibraryBig,\n", "  LibraryBig,\n  MessageSquareText,\n").replace(
            '"library" | "profile";', '"library" | "profile" | "support";'
        ).replace(profile, '  { key: "support", label: "Complaint or Suggestion Box", href: "/dashboard/complaint-or-suggestion", icon: MessageSquareText },\n' + profile)
    )
