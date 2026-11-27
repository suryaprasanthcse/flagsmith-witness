"""Close task-local Django connections in G2's pinned Flagsmith worker."""

import sys
from functools import wraps

import django
from common.core.main import ensure_cli_env, execute_from_command_line
from django.db import connections


def main():
    with ensure_cli_env():
        django.setup()
        from task_processor.models import AbstractBaseTask

        run_task = AbstractBaseTask.run

        @wraps(run_task)
        def run_and_close(task):
            try:
                return run_task(task)
            finally:
                connections.close_all()

        # The pinned worker submits each task to a new executor. Django's
        # request lifecycle does not run on that executor thread.
        AbstractBaseTask.run = run_and_close
        print("WITNESS G2 task connection cleanup enabled", flush=True)
        execute_from_command_line(["flagsmith", *sys.argv[1:]])


if __name__ == "__main__":
    main()
