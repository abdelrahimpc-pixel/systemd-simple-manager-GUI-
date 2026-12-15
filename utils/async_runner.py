"""Thread-safe background task runner integrated with Tkinter's event loop."""

import queue
import sys
import threading
import tkinter as tk
import traceback
from typing import Any, Callable, Optional, Tuple


class AsyncTaskRunner:
    """Runs blocking tasks in worker threads and dispatches callbacks on the UI thread."""

    def __init__(self, root_widget: Any, poll_interval_ms: int = 50) -> None:
        self._root = root_widget
        self._poll_interval_ms = poll_interval_ms
        self._queue: "queue.Queue[Tuple[Optional[Callable[[Any], None]], Optional[Callable[[Exception], None]], Any, Optional[Exception]]]" = queue.Queue()
        self._active_tasks = 0
        self._polling = False
        self._lock = threading.Lock()

    def submit(
        self,
        task: Callable[[], Any],
        on_success: Optional[Callable[[Any], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
    ) -> None:
        """Schedule a callable in a daemon thread and invoke callbacks on completion."""
        with self._lock:
            self._active_tasks += 1
            should_start_poll = not self._polling
            if should_start_poll:
                self._polling = True

        if should_start_poll:
            try:
                self._root.after(self._poll_interval_ms, self._poll_queue)
            except tk.TclError:
                with self._lock:
                    self._active_tasks = max(0, self._active_tasks - 1)
                    self._polling = False
                return

        def _worker() -> None:
            try:
                result = task()
                self._queue.put((on_success, on_error, result, None))
            except Exception as exc:  # noqa: BLE001
                self._queue.put((on_success, on_error, None, exc))

        thread = threading.Thread(target=_worker, daemon=True)
        thread.start()

    def _poll_queue(self) -> None:
        """Drain completed task results on the main Tkinter thread."""
        completed_count = 0
        try:
            while True:
                on_success, on_error, result, exc = self._queue.get_nowait()
                completed_count += 1
                try:
                    if exc is not None:
                        if on_error is not None:
                            on_error(exc)
                    elif on_success is not None:
                        on_success(result)
                except Exception:  # noqa: BLE001
                    traceback.print_exc(file=sys.stderr)
        except queue.Empty:
            pass
        finally:
            with self._lock:
                self._active_tasks = max(0, self._active_tasks - completed_count)
                keep_polling = self._active_tasks > 0
                if not keep_polling:
                    self._polling = False

            if keep_polling:
                try:
                    self._root.after(self._poll_interval_ms, self._poll_queue)
                except tk.TclError:
                    with self._lock:
                        self._polling = False


def run_in_background(
    widget: Any,
    task: Callable[[], Any],
    on_success: Optional[Callable[[Any], None]] = None,
    on_error: Optional[Callable[[Exception], None]] = None,
) -> None:
    """Run a one-off blocking callable in a daemon thread and dispatch result on UI thread."""
    result_queue: "queue.Queue[Tuple[Any, Optional[Exception]]]" = queue.Queue(maxsize=1)

    def _poll() -> None:
        try:
            result, exc = result_queue.get_nowait()
        except queue.Empty:
            try:
                if widget.winfo_exists():
                    widget.after(25, _poll)
            except tk.TclError:
                pass
            return

        try:
            if not widget.winfo_exists():
                return
        except tk.TclError:
            return

        if exc is not None:
            if on_error is not None:
                on_error(exc)
        elif on_success is not None:
            on_success(result)

    try:
        widget.after(25, _poll)
    except tk.TclError:
        return

    def _worker() -> None:
        try:
            result = task()
            result_queue.put((result, None))
        except Exception as exc:  # noqa: BLE001
            result_queue.put((None, exc))

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
