from django.db.migrations.loader import MigrationLoader
from django.test import SimpleTestCase


class StagingMigrationNameTests(SimpleTestCase):
    """Staging has already applied these names. Renaming one makes its upgrade add the same column twice."""

    applied = (
        "0032_tutor_manual_eft_audit",
        "0033_announcement_storage_state",
        "0034_tutor_zoom_presence",
        "0035_library_exam_document_types",
        "0036_student_curriculum_scope",
        "0037_library_storage_routing",
    )

    def test_applied_names_stay_in_order(self):
        graph = MigrationLoader(None, ignore_no_migrations=True).graph
        for earlier, later in zip(self.applied, self.applied[1:], strict=False):
            self.assertIn(("content", earlier), graph.forwards_plan(("content", later)))
