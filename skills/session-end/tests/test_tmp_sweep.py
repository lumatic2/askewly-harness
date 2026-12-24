"""tmp_sweep — active milestone 없는 레포만, 7일 넘은 tmp 항목을 보고한다."""
import importlib.util
import os
import subprocess
import sys
import time
from pathlib import Path

BIN = Path(__file__).resolve().parents[1] / "bin"
spec = importlib.util.spec_from_file_location("tmp_sweep", BIN / "tmp_sweep.py")
ts = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ts
spec.loader.exec_module(ts)

DONE = '## M1\n<!-- harness:milestone id="M1" status="completed" -->\n'
ACTIVE = '## M2\n<!-- harness:milestone id="M2" status="active" -->\n'


def _repo(tmp_path, roadmap):
    root = tmp_path / "repo"
    (root / "tmp" / "old").mkdir(parents=True)
    (root / "tmp" / "old" / "a.bin").write_bytes(b"x" * 10)
    (root / "tmp" / "fresh").mkdir()
    (root / "tmp" / "fresh" / "b.txt").write_text("n", encoding="utf-8")
    (root / "tmp" / "tracked.md").write_text("t", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "-f", "tmp/tracked.md"], check=True)
    old = time.time() - 9 * 86400
    for p in (root / "tmp" / "old", root / "tmp" / "old" / "a.bin", root / "tmp" / "tracked.md"):
        os.utime(p, (old, old))
    if roadmap is not None:
        (root / "ROADMAP.md").write_text(roadmap, encoding="utf-8")
    return root


def test_no_active_reports_old_and_keeps_all(tmp_path):
    root = _repo(tmp_path, DONE)
    line = ts.run(root)
    assert line == "7일 지난 항목 1개 · 전체 보존 3개 (자동 삭제 안 함)"
    assert (root / "tmp" / "old" / "a.bin").exists()
    assert (root / "tmp" / "fresh" / "b.txt").exists()
    assert (root / "tmp" / "tracked.md").exists()


def test_sweep_reports_without_removing_old_directory_or_link(tmp_path):
    root = _repo(tmp_path, DONE)
    outside = tmp_path / "outside"
    outside.mkdir()
    link = root / "tmp" / "link"
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], check=True, capture_output=True)
    else:
        os.symlink(outside, link)
    line = ts.sweep_tmp(root, now=time.time() + 9 * 86400)
    assert line == "7일 지난 항목 3개 · 전체 보존 4개 (자동 삭제 안 함)"
    assert (root / "tmp" / "old" / "a.bin").read_bytes() == b"x" * 10
    assert link.exists()
    assert (root / "tmp" / "tracked.md").exists()


def test_active_milestone_leaves_tmp_alone(tmp_path):
    root = _repo(tmp_path, DONE + ACTIVE)
    assert ts.run(root) is None
    assert (root / "tmp" / "old" / "a.bin").exists()


def test_missing_roadmap_or_no_markers_is_uncertain(tmp_path):
    root = _repo(tmp_path, None)
    assert ts.run(root) is None
    assert (root / "tmp" / "old").exists()
    (root / "ROADMAP.md").write_text("# nothing here\n", encoding="utf-8")
    assert ts.run(root) is None
    assert (root / "tmp" / "old").exists()


def test_cli_prints_line_and_exits_zero(tmp_path):
    root = _repo(tmp_path, DONE)
    r = subprocess.run([sys.executable, str(BIN / "tmp_sweep.py"), "--root", str(root)], capture_output=True)
    assert r.returncode == 0
    assert r.stdout.decode("utf-8").strip() == "7일 지난 항목 1개 · 전체 보존 3개 (자동 삭제 안 함)"


def test_handoff_merge_prints_tmp_line(tmp_path, capsys):
    spec2 = importlib.util.spec_from_file_location("hm_sweep", BIN / "handoff_merge.py")
    hm = importlib.util.module_from_spec(spec2)
    sys.modules[spec2.name] = hm
    spec2.loader.exec_module(hm)
    root = _repo(tmp_path, DONE)
    hm._tmp_sweep_line(root)
    assert "[tmp] 7일 지난 항목 1개 · 전체 보존 3개 (자동 삭제 안 함)" in capsys.readouterr().out
    root2 = _repo(tmp_path / "b", DONE + ACTIVE)
    hm._tmp_sweep_line(root2)
    assert capsys.readouterr().out == ""
