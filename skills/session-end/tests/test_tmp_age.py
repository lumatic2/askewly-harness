"""tmp_age — 7일 넘은 tmp 하위 폴더만, 크기와 함께 한 줄로. 지우지 않는다."""
import importlib.util
import os
import sys
import time
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "bin" / "tmp_age.py"
spec = importlib.util.spec_from_file_location("tmp_age", SCRIPT)
ta = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ta
spec.loader.exec_module(ta)


def test_reports_only_old_folders_and_deletes_nothing(tmp_path):
    old = tmp_path / "tmp" / "M1-old"
    new = tmp_path / "tmp" / "M2-new"
    old.mkdir(parents=True)
    new.mkdir()
    (old / "a.bin").write_bytes(b"x" * 3 * 1024 * 1024)
    (new / "b.bin").write_bytes(b"y" * 1024)
    t = time.time() - 9 * 86400
    os.utime(old, (t, t))
    line = ta.report(tmp_path)
    assert line.startswith("tmp 7일 넘은 폴더 1개 · 3MB")
    assert "M1-old 3MB(9일)" in line and "M2-new" not in line
    assert old.is_dir() and new.is_dir()


def test_no_tmp_prints_nothing(tmp_path):
    assert ta.report(tmp_path) is None
