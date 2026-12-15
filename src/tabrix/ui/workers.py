"""Run slow work (model import, verification, inference) off the UI thread."""
from __future__ import annotations

import logging
from typing import Any, Callable

from PySide6.QtCore import QEventLoop, QObject, QThread, Signal, Slot
from PySide6.QtWidgets import QProgressDialog, QWidget

log = logging.getLogger(__name__)


class Worker(QObject):
    progress = Signal(int, int, str)   # done, total, message
    finished = Signal(object)
    failed = Signal(object)            # the exception

    def __init__(self, fn: Callable[..., Any], with_progress: bool = True):
        super().__init__()
        self.fn = fn
        self.with_progress = with_progress
        self.cancelled = False

    @Slot()
    def run(self) -> None:
        try:
            if self.with_progress:
                result = self.fn(self._report)
            else:
                result = self.fn()
        except BaseException as exc:  # forwarded to the UI thread
            log.debug("Worker failed", exc_info=True)
            self.failed.emit(exc)
            return
        self.finished.emit(result)

    def _report(self, done: int, total: int, message: str) -> bool:
        self.progress.emit(done, total, message)
        return not self.cancelled


class Relay(QObject):
    """Lives on the UI thread; worker signals connected to its slots are delivered there (queued)."""

    def __init__(self, on_progress=None, on_done=None, on_fail=None, on_token=None, parent=None):
        super().__init__(parent)
        self._p, self._d, self._f, self._t = on_progress, on_done, on_fail, on_token

    @Slot(int, int, str)
    def progress(self, done: int, total: int, msg: str) -> None:
        if self._p:
            self._p(done, total, msg)

    @Slot(object)
    def done(self, result: object) -> None:
        if self._d:
            self._d(result)

    @Slot(object)
    def fail(self, exc: object) -> None:
        if self._f:
            self._f(exc)

    @Slot(str)
    def token(self, text: str) -> None:
        if self._t:
            self._t(text)

    def attach(self, worker: Worker) -> None:
        worker.progress.connect(self.progress)
        worker.finished.connect(self.done)
        worker.failed.connect(self.fail)


def start_worker(owner: QObject, worker: Worker) -> QThread:
    """Start ``worker`` on a new thread that cleans itself up when the work ends."""
    thread = QThread(owner)
    worker.moveToThread(thread)
    thread.started.connect(worker.run)
    worker.finished.connect(thread.quit)
    worker.failed.connect(thread.quit)
    thread.finished.connect(worker.deleteLater)
    thread.finished.connect(thread.deleteLater)
    owner._tabrix_workers = getattr(owner, "_tabrix_workers", set())  # keep Python references alive
    owner._tabrix_workers.add(worker)
    thread.finished.connect(lambda: owner._tabrix_workers.discard(worker))
    thread.start()
    return thread


def run_with_progress(parent: QWidget, title: str, fn: Callable[[Callable[[int, int, str], bool]], Any],
                      cancellable: bool = True) -> tuple[bool, Any]:
    """Run ``fn(progress)`` in a thread while showing a modal progress dialog.

    Returns (ok, result_or_exception).
    """
    dlg = QProgressDialog(title, "Cancel" if cancellable else "", 0, 1000, parent)
    dlg.setWindowTitle(title)
    dlg.setMinimumDuration(300)
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    if not cancellable:
        dlg.setCancelButton(None)
    worker = Worker(fn)
    loop = QEventLoop()
    outcome: dict[str, Any] = {}

    def on_progress(done: int, total: int, msg: str) -> None:
        dlg.setLabelText(msg)
        dlg.setValue(int(1000 * done / total) if total else 0)

    def on_done(result: Any) -> None:
        outcome["ok"] = result
        loop.quit()

    def on_fail(exc: BaseException) -> None:
        outcome["err"] = exc
        loop.quit()

    relay = Relay(on_progress, on_done, on_fail, parent=dlg)
    relay.attach(worker)
    dlg.canceled.connect(lambda: setattr(worker, "cancelled", True))
    thread = start_worker(parent, worker)
    if "ok" not in outcome and "err" not in outcome:
        loop.exec()
    thread.wait(5000)
    dlg.close()
    if "err" in outcome:
        return False, outcome["err"]
    return True, outcome.get("ok")
