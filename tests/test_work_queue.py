import threading
import time

from backend.pipeline.work_queue import WorkQueue


def test_heavy_work_runs_one_at_a_time_in_the_order_asked():
    queue = WorkQueue()
    running, order, waits = [], [], {}
    first_in = threading.Event()

    def job(key):
        with queue.turn(key, on_wait=lambda pos: waits.setdefault(key, []).append(pos)):
            running.append(key)
            assert len(running) == 1, running
            order.append(key)
            if key == "a":
                first_in.set()
            time.sleep(0.2)
            running.remove(key)

    a = threading.Thread(target=job, args=("a",))
    a.start()
    first_in.wait(2)
    b = threading.Thread(target=job, args=("b",))
    b.start()
    time.sleep(0.05)
    c = threading.Thread(target=job, args=("c",))
    c.start()
    for t in (a, b, c):
        t.join(5)
    assert order == ["a", "b", "c"]
    assert waits["b"] == [1]
    assert waits["c"][0] == 2 and waits["c"][-1] == 1
    assert "a" not in waits


def test_a_failed_job_lets_the_next_one_go():
    queue = WorkQueue()
    try:
        with queue.turn("a"):
            raise RuntimeError("boom")
    except RuntimeError:
        pass
    done = []
    t = threading.Thread(target=lambda: queue.turn("b").__enter__() or done.append(1))
    t.start()
    t.join(2)
    assert done == [1]
