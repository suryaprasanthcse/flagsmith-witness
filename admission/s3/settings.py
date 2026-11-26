"""Instrument successful DRF authentication for the isolated S3 run."""

from app.settings.production import *  # noqa: F403

MIDDLEWARE = [*MIDDLEWARE, "witness_s3.trace.TraceAuthentication"]  # noqa: F405
