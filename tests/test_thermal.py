from contextlib import ExitStack
import threading

from backend.pipeline import thermal


def _run(readings):
    reads, waits, slept = iter(readings), [], []
    thermal.wait_until_cool(waits.append, read=lambda: next(reads), sleep=slept.append)
    return waits, slept


def test_a_hot_card_is_left_to_cool_before_the_next_heavy_step():
    waits, slept = _run([86, 81, 76, 74])
    assert waits == [86, 81, 76] and slept == [10, 10, 10]


def test_a_warm_card_or_no_nvidia_card_waits_for_nothing():
    assert _run([82]) == ([], [])
    assert _run([None]) == ([], [])


def test_a_card_that_never_cools_still_gets_its_work_done():
    waits, slept = _run([90] * 100)
    assert sum(slept) == thermal.LONGEST_WAIT_SEC


def test_without_nvidia_smi_the_tool_is_looked_for_once(monkeypatch):
    looked = []
    monkeypatch.setattr(thermal, "_absent", False)
    monkeypatch.setattr(thermal.shutil, "which", lambda name: looked.append(name))
    assert thermal.gpu_temperature() is None and thermal.gpu_temperature() is None
    assert looked == ["nvidia-smi"]


def test_the_hottest_of_several_cards_counts(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(thermal, "_absent", False)
    monkeypatch.setattr(thermal.shutil, "which", lambda name: "nvidia-smi")
    monkeypatch.setattr(thermal.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="64\n79\n"))
    assert thermal.gpu_temperature() == 79


def test_one_video_is_prepared_while_another_is_exported(tmp_path, monkeypatch):
    from backend.config import AppPaths
    from backend.db import Database
    from backend.pipeline import orchestrator as module

    monkeypatch.setattr(module, "wait_until_cool", lambda on_wait: None)
    paths = AppPaths(tmp_path)
    paths.ensure_dirs()
    db = Database(paths.db_path)
    db.init_db()
    pipe = module.PipelineOrchestrator(db, paths)
    exporting = threading.Event()
    release = threading.Event()

    def export():
        with ExitStack() as stack:
            pipe._wait_turn(stack, "export-a", 15, pipe.export_queue)
            exporting.set()
            release.wait(5)

    worker = threading.Thread(target=export)
    worker.start()
    assert exporting.wait(5)
    with ExitStack() as stack:
        pipe._wait_turn(stack, "prepare-b", 30)  # does not wait for the export
    release.set()
    worker.join(5)
    assert pipe.export_queue is not pipe.queue


def test_a_hot_card_shows_on_the_job(tmp_path, monkeypatch):
    from backend.config import AppPaths
    from backend.db import Database
    from backend.pipeline import orchestrator as module

    paths = AppPaths(tmp_path)
    paths.ensure_dirs()
    db = Database(paths.db_path)
    db.init_db()
    pipe = module.PipelineOrchestrator(db, paths)
    steps = []
    monkeypatch.setattr(module, "wait_until_cool", lambda on_wait: on_wait(85))
    monkeypatch.setattr(db, "update_job", lambda job, status, progress, step, **kw: steps.append(step))
    with ExitStack() as stack:
        pipe._wait_turn(stack, "job", 15, pipe.export_queue)
    assert steps == ["Card đồ hoạ đang 85°C, chờ nguội bớt"]
