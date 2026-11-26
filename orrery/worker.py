"""Run an oracle in a reusable process with a wall clock limit per case."""

import multiprocessing
from dataclasses import dataclass


@dataclass(frozen=True)
class Observation:
    state: str
    value: object = None


def _serve(pipe, evaluate):
    with pipe:
        pipe.send("ready")
        while True:
            try:
                args = pipe.recv()
            except EOFError:
                break
            if args is None:
                break
            try:
                result = Observation("returned", evaluate(*args))
            except Exception as error:
                result = Observation("raises", type(error).__name__)
            pipe.send(result)


class OracleWorker:
    def __init__(self, evaluate, *, timeout=1.0, startup_timeout=10.0):
        if timeout <= 0 or startup_timeout <= 0:
            raise ValueError("Worker timeouts must be positive")
        self.evaluate = evaluate
        self.timeout = timeout
        self.startup_timeout = startup_timeout
        self.context = multiprocessing.get_context("spawn")
        self.process = None
        self.pipe = None

    def _start(self):
        self.pipe, child = self.context.Pipe()
        self.process = self.context.Process(target=_serve, args=(child, self.evaluate), daemon=True)
        try:
            self.process.start()
        finally:
            child.close()
        try:
            if not self.pipe.poll(self.startup_timeout) or self.pipe.recv() != "ready":
                raise RuntimeError("Oracle worker did not initialize")
        except (EOFError, RuntimeError):
            self.close(force=True)
            raise RuntimeError("Oracle worker did not initialize") from None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def __call__(self, *args):
        if self.process is None:
            self._start()
        try:
            self.pipe.send(args)
            if self.pipe.poll(self.timeout):
                return self.pipe.recv()
        except (EOFError, OSError):
            self.close(force=True)
            return Observation("worker-failure")
        self.close(force=True)
        return Observation("engine-timeout")

    def close(self, *, force=False):
        if self.process is None:
            return
        if self.process.pid is not None:
            if self.process.is_alive() and not force:
                try:
                    self.pipe.send(None)
                except (EOFError, OSError):
                    pass
                self.process.join(1)
            if self.process.is_alive():
                self.process.terminate()
            self.process.join(1)
            if self.process.is_alive():
                self.process.kill()
                self.process.join()
        self.pipe.close()
        self.process.close()
        self.pipe = self.process = None
