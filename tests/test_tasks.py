import threading
import time

from podbridge.core.tasks import Cancelled, TaskManager, TaskState


def test_task_success_and_progress():
    mgr = TaskManager()
    seen = []
    mgr.subscribe(lambda info: seen.append((info.state, info.progress)))

    def work(ctx):
        ctx.report(0.5, "half")
        return 42

    handle = mgr.submit("t", work)
    info = handle.wait(5)
    assert info.state is TaskState.SUCCEEDED and info.result == 42
    assert any(p == 0.5 for _, p in seen)
    mgr.shutdown()


def test_task_failure_is_recorded():
    mgr = TaskManager()
    info = mgr.submit("boom", lambda ctx: 1 / 0).wait(5)
    assert info.state is TaskState.FAILED and "ZeroDivisionError" in info.error
    mgr.shutdown()


def test_task_cancel():
    mgr = TaskManager()
    started = threading.Event()

    def work(ctx):
        started.set()
        while True:
            time.sleep(0.01)
            ctx.token.raise_if_cancelled()

    handle = mgr.submit("loop", work)
    assert started.wait(5)
    handle.cancel()
    assert handle.wait(5).state is TaskState.CANCELLED
    mgr.shutdown()


def test_cancelled_is_exception():
    assert issubclass(Cancelled, Exception)
