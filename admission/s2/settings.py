"""Settings used by the pinned S2 image."""

import os

from app.settings.production import *  # noqa: F403

MIDDLEWARE = list(MIDDLEWARE)  # noqa: F405
if os.environ.get("WITNESS_S2_GATE", "enabled") == "enabled":
    if TASK_RUN_METHOD != TaskRunMethod.TASK_PROCESSOR:  # noqa: F405
        raise RuntimeError("The S2 gate requires database-backed tasks")
    auth = MIDDLEWARE.index("django.contrib.auth.middleware.AuthenticationMiddleware")
    MIDDLEWARE.insert(auth + 1, "witness_s2.middleware.DenyWrites")
