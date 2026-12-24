import json
import os
from pathlib import Path
import subprocess
import sys

import psutil
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"bin"))
import resources as r
import scratch
import usage


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(scratch, "BASE", tmp_path/"pool")
    monkeypatch.setattr(usage, "HISTORY", tmp_path/"usage.jsonl")
    return r.Store(tmp_path/"ledger.json", tmp_path, "codex:one", "trial", psutil.Process())


def test_repeat_and_failure(store):
    cmd = [sys.executable, "-c", "import os,pathlib,sys; (pathlib.Path(os.environ['ASKEWLY_SCRATCH'])/'copy').write_bytes(b'abc'); sys.exit(int(sys.argv[1]))"]
    for _ in range(3):
        assert scratch.run(store, "build", [*cmd, "0"]) == 0
        assert not list(scratch.BASE.iterdir())
    assert scratch.run(store, "build", [*cmd, "7"]) == 7
    assert next(scratch.BASE.glob("*/data/copy")).read_bytes() == b"abc"
    assert len(list(scratch.pending(store.root))) == 1
    assert [json.loads(x)["bytes"] for x in usage.HISTORY.read_text().splitlines()] == [0,3,0]*3+[0,3]


def test_parallel_crash_owner_and_link(store):
    first = scratch.allocate(store, "test")
    other = scratch.allocate(store, "test")
    assert len(list(scratch.pending(store.root))) == 2
    assert scratch.finish({**other, "session":"claude:two"}, True)["state"]=="unverified"
    assert scratch.finish(first, True)["state"]=="reclaimed"
    outside = store.root/"outside"
    outside.mkdir()
    link = Path(other["path"])/"data"/"link"
    if os.name == "nt":
        subprocess.run(["cmd","/c","mklink","/J",str(link),str(outside)], check=True,
                       stdout=subprocess.DEVNULL)  # cp949 안내문이 pytest 의 utf-8 읽기를 깨뜨린다
    else:
        link.symlink_to(outside, target_is_directory=True)
    assert scratch.finish(other, True)["state"]=="unverified"
    assert link.is_dir() and outside.exists()


def test_emulator_transfer_and_close(store, monkeypatch):
    item = scratch.allocate(store, "emulator")
    child = r.identity(psutil.Process())
    with store.edit() as rows:
        rows.append(dict(root=str(store.root), owner={"pid":99999999, "birth":1},
                     session="claude:old", work=store.work, kind="emulator", process=child,
                     members=[child], keep=False, shared=False, marker="test", state="started", scratch=item))
    monkeypatch.setattr(r, "owned", lambda *a: True)
    monkeypatch.setattr(r, "refresh", lambda row: None)
    monkeypatch.setattr(r, "stop", lambda row, preview: "would-close" if preview else "closed")
    assert store.close() == []
    assert store.transfer("claude:old")
    assert store.close(preview=True)[0]["state"]=="would-close"
    assert Path(item["path"]).exists()
    assert store.close()[0]["storage"]["state"]=="reclaimed"
    assert not Path(item["path"]).exists()


def test_running_child_preserved(store, monkeypatch, capsys):
    monkeypatch.setattr(scratch, "LINGER", 0.5)
    cmd = [sys.executable, "-c", "import subprocess,sys;subprocess.Popen([sys.executable,'-c','import time;time.sleep(5)'])"]
    assert scratch.run(store,"test",cmd) != 0
    assert len(list(scratch.pending(store.root))) == 1
    assert "남은 프로세스" in capsys.readouterr().err


def test_child_that_leaves_soon_is_waited_for(store):
    """한 번 쓰고 꺼지는 빌드 JVM 은 명령이 돌아온 뒤 몇 초 더 산다 (2026-12-23 만식 앱 빌드)."""
    cmd = [sys.executable, "-c", "import subprocess,sys;subprocess.Popen([sys.executable,'-c','import time;time.sleep(1)'])"]
    assert scratch.run(store, "build", cmd) == 0
    assert not list(scratch.BASE.iterdir())


def test_build_daemons_are_off_and_existing_options_stay(store, monkeypatch):
    monkeypatch.setenv("GRADLE_OPTS", "-Xmx64m")
    cmd = [sys.executable, "-c", "import os,sys;o=os.environ['GRADLE_OPTS'].split();sys.exit('-Xmx64m' not in o or '-Dorg.gradle.daemon=false' not in o)"]
    assert scratch.run(store, "build", cmd) == 0


def test_replaced_directory_and_shared_file_survive(store):
    row = scratch.allocate(store, "test")
    data = Path(row["path"])/"data"
    data.rename(store.root/"original")
    data.mkdir()
    (data/"foreign").write_text("user")
    assert scratch.finish(row, True)["state"] == "unverified"
    assert (data/"foreign").read_text() == "user"
    item = scratch.allocate(store, "test")
    shared = Path(item["path"])/"data"/"shared"
    os.link(data/"foreign", shared)
    assert scratch.finish(item, True)["state"] == "unverified"
    assert shared.exists()


def test_links_that_stay_inside_the_space_are_not_shared(store):
    """빌드가 자기 산출물끼리 건 하드링크 — 공유 상대가 전부 이 폴더 안이면 회수한다 (2026-12-22 M176 빌드 폴더 셋)."""
    item = scratch.allocate(store, "build")
    data = Path(item["path"])/"data"
    (data/"obj").mkdir()
    (data/"obj"/"lib.so").write_bytes(b"abc")
    os.link(data/"obj"/"lib.so", data/"lib.so")
    report = scratch.finish(item, True)
    assert (report["state"], report["bytes"]) == ("reclaimed", 3)
    half = scratch.allocate(store, "build")
    data = Path(half["path"])/"data"
    (data/"a").write_bytes(b"abc")
    os.link(data/"a", data/"b")
    os.link(data/"a", store.root/"outside-copy")          # 이름 하나라도 밖에 있으면 남긴다
    assert scratch.finish(half, True)["state"] == "unverified"
    assert (data/"a").exists() and (data/"b").exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows sharing check")
def test_other_process_file_use_prevents_even_partial_cleanup(store):
    row = scratch.allocate(store, "build")
    data = Path(row["path"])/"data"
    (data/"a").write_bytes(b"evidence")
    with (data/"b").open("wb") as out:
        assert scratch.finish(row, True)["state"] == "unverified"
        assert (data/"a").exists()


def test_reclaim_takes_only_idle_leftovers_of_the_named_work(store, tmp_path):
    fail = [sys.executable, "-c", "import os,pathlib,sys; (pathlib.Path(os.environ['ASKEWLY_SCRATCH'])/'copy').write_bytes(b'abc'); sys.exit(7)"]
    assert scratch.run(store, "build", fail) == 7                       # mine: failed run, left behind
    kept = scratch.allocate(store, "build")                             # mine, but marked to keep
    (Path(kept["path"])/"data"/".keep").write_bytes(b"")
    fresh = scratch.allocate(store, "build")                            # mine, still being written
    (Path(fresh["path"])/"data"/"now").write_bytes(b"x")
    other = r.Store(tmp_path/"ledger.json", tmp_path, "codex:two", "other-work", psutil.Process())
    theirs = scratch.allocate(other, "build")                           # same repo, another work
    elsewhere = r.Store(tmp_path/"ledger.json", tmp_path/"repo2", "codex:one", "trial", psutil.Process())
    (tmp_path/"repo2").mkdir()
    foreign = scratch.allocate(elsewhere, "build")                      # same work name, another repo
    old = __import__("time").time() - 3600
    for path in scratch.BASE.glob("*/data/copy"):
        os.utime(path, (old, old))
        os.utime(path.parent, (old, old))
    report = scratch.reclaim(store.root, "trial", quiet_seconds=600)
    states = sorted(x["state"] for x in report)
    assert states == ["preserved", "preserved", "reclaimed"], report
    assert [x["bytes"] for x in report if x["state"] == "reclaimed"] == [3]
    assert not list(scratch.BASE.glob("*/data/copy"))
    for row in (kept, fresh, theirs, foreign):
        assert (Path(row["path"])/"data").is_dir()
    assert {x.get("reason") for x in report if x["state"] == "preserved"} == {".keep", "최근 변경"}
