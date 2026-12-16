from amaris_cms.settings import *  # noqa: F403
from amaris_cms.settings import DATABASES

# This alias points to a disposable database that the integration job creates.
DATABASES["celery_history"]["TEST"] = {"MIRROR": "celery_history"}
