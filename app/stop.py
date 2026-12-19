"""The Stop button: lets the operator interrupt what the Agent or the crew is doing right now.

Each chat room is a scope. Pressing Stop raises that room's counter; every job started before the press sees it at its
next check and unwinds (locks and browsers are released by the usual `finally` blocks)."""
import contextvars
import threading

SCOPES = ("agent", "production")


class Stopped(BaseException):
    """Raised inside a job the operator stopped. A BaseException so the many `except Exception` safety nets don't swallow it."""


_lock = threading.Lock()
_generation = {s: 0 for s in SCOPES}
_running = {s: 0 for s in SCOPES}
_local = threading.local()


def _job() -> tuple[str, int] | None:
    return getattr(_local, "job", None)


def in_job() -> bool:
    return _job() is not None


def requested() -> bool:
    job = _job()
    return bool(job) and _generation[job[0]] != job[1]


def check() -> None:
    if requested():
        raise Stopped()


def request(scope: str) -> None:
    with _lock:
        _generation[scope] += 1


def busy(scope: str) -> bool:
    return _running[scope] > 0


def bind(fn):
    """For helper threads inside a job: they stop together with it."""
    job = _job()

    def run(*args, **kwargs):
        _local.job = job
        try:
            fn(*args, **kwargs)
        except Stopped:
            pass
        finally:
            _local.job = None
    return run


def spawn(scope: str | None, fn, *args, **kwargs) -> threading.Thread:
    """Runs fn in a background thread that Stop can interrupt. scope None = the same room as the caller."""
    current = _job()
    scope = scope or (current[0] if current else None)
    if scope is None:
        t = threading.Thread(target=fn, args=args, kwargs=kwargs, daemon=True)
        t.start()
        return t
    with _lock:
        generation = current[1] if current and current[0] == scope else _generation[scope]
        _running[scope] += 1

    def run():
        _local.job = (scope, generation)
        try:
            check()
            fn(*args, **kwargs)
        except Stopped:
            pass
        finally:
            _local.job = None
            with _lock:
                _running[scope] -= 1
    # the job keeps the caller's context (which chat it belongs to)
    t = threading.Thread(target=contextvars.copy_context().run, args=(run,), daemon=True)
    t.start()
    return t
