"""Load the admission gate in the pinned self-hosted Flagsmith image."""

import json
import os

from app.settings.production import *  # noqa: F403

WITNESS_VERIFY_URL = os.environ.get("WITNESS_VERIFY_URL", "http://witness:8765/verify")
WITNESS_VERIFIER = os.environ.get("WITNESS_VERIFIER", "")
WITNESS_GATE_TIMEOUT = float(os.environ.get("WITNESS_GATE_TIMEOUT", "3"))
WITNESS_POLICIES = json.loads(os.environ.get("WITNESS_POLICIES") or "{}")

if os.environ.get("WITNESS_GATE", "enabled") == "enabled":
    if TASK_RUN_METHOD != TaskRunMethod.TASK_PROCESSOR:  # noqa: F405
        raise RuntimeError("WITNESS requires database-backed TASK_PROCESSOR tasks")
    MIDDLEWARE = list(MIDDLEWARE)  # noqa: F405
    auth = MIDDLEWARE.index("django.contrib.auth.middleware.AuthenticationMiddleware")
    MIDDLEWARE.insert(auth + 1, "witness_admission.middleware.AdmissionGate")
