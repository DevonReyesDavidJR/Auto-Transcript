from contextlib import contextmanager
import threading


class WorkQueue:
    """The heavy steps of a video (speech recognition, screen scan, the vision model, encoding) run one
    video at a time, in the order asked. Ten videos started at once otherwise share the CPU, the GPU and
    the vision model, and every one of them takes as long as all ten."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._line: list[str] = []

    @contextmanager
    def turn(self, key: str, on_wait=lambda position: None):
        """Waits for key's turn; on_wait(n) is called whenever n videos are ahead of it."""
        with self._cond:
            self._line.append(key)
        try:
            told = None
            while True:
                with self._cond:
                    ahead = self._line.index(key)
                    if ahead == 0:
                        break
                    if ahead != told:
                        told = ahead
                    else:
                        self._cond.wait(timeout=5)
                        continue
                on_wait(ahead)  # outside the lock: it writes to the database
            yield
        finally:
            with self._cond:
                self._line.remove(key)
                self._cond.notify_all()
