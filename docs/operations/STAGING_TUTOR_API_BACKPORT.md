# Staging tutor API backport

This branch was opened to restore the protected tutor and applicant routes that exist on `production-release-20260923` and are missing from current `main` (`backend/content/urls.py`).

Do not merge this note by itself. The backport must copy the tested tutor views, models, services, admin, tasks, tests, and migrations, then be deployed to staging and checked so anonymous requests return 401 or 403 rather than 404.
