"""Acceptance-only settings; not available in the released container."""
import os
from pathlib import Path

import dj_database_url
from django.test.runner import DiscoverRunner

from amaris_cms.settings import *  # noqa: F403

root = Path(os.environ["ASSISTANT_QA_DIR"]).resolve()
if not root.is_dir() or root.name != "assistant-isolated-qa":
    raise RuntimeError("Use a fresh, explicitly named isolated test directory.")
DATABASES = {
    "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": str(root / "default.sqlite3")},
}
for alias, username in (("assistant_schema", "postgres"), ("assistant", "amaris_assistant_app")):
    db = dj_database_url.parse(os.environ[f"QA_{alias.upper()}_URL"], conn_max_age=0)
    if (
        db["HOST"] != "127.0.0.1"
        or db["USER"] != username
        or db["NAME"] != "amaris_assistant_isolated"
        or db["ENGINE"] != "django.db.backends.postgresql"
    ):
        raise RuntimeError("Acceptance must use the loopback PostgreSQL fixture and exact isolated database.")
    db["OPTIONS"] = {"options": "-c search_path=amaris_assistant"}
    DATABASES[alias] = db


class PreparedDatabaseRunner(DiscoverRunner):
    """Use the schema prepared by the fixture; app role cannot create or destroy databases."""

    def setup_databases(self, **kwargs):
        return []

    def teardown_databases(self, old_config, **kwargs):
        return None


TEST_RUNNER = "isolated_assistant_settings.PreparedDatabaseRunner"
