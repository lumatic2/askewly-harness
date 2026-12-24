#!/usr/bin/env python3
"""tmp_sweep.py — milestone 을 안 여는 레포의 오래된 `tmp/` 항목을 보고한다.

`harness-done/bin/close_milestone.py` 의 `empty_tmp()` 는 milestone 마감 때만 돈다 — ROADMAP 에 active 마커가
없는 레포의 오래된 항목을 확인한다. 항목과 정션·링크는 모두 보존하며,
**ROADMAP 에 active 가 하나도 없다고 확실할 때만** 보고한다.

판정이 불확실하면(ROADMAP 없음·읽기 실패·마커 0개·status 없는 마커·active/in_progress/blocked 존재) 비우지 않는다.

  python tmp_sweep.py --root <레포> [--days 7]    # 항상 exit 0
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

PARSER = Path(__file__).resolve().parent / "roadmap_parse.py"
# active 계열 + blocked(진행 중이지만 막힘) — 하나라도 있으면 milestone 이 열린 레포로 본다.
OPEN_STATUSES = {"active", "in_progress", "blocked"}


def _is_link(path: Path) -> bool:
    try:
        return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())
    except OSError:
        return True


def _newest_mtime(path: Path) -> float:
    newest = path.lstat().st_mtime
    if path.is_dir() and not _is_link(path):
        try:
            for child in path.iterdir():
                if _is_link(child):
                    continue
                try:
                    newest = max(newest, child.lstat().st_mtime)
                except OSError:
                    continue
        except OSError:
            pass
    return newest


def _remove(path: Path) -> int:
    if _is_link(path):
        try:
            os.unlink(path)
        except OSError:
            os.rmdir(path)
        return 0
    if path.is_dir():
        total = 0
        for child in list(path.iterdir()):
            total += _remove(child)
        os.rmdir(path)
        return total
    size = path.lstat().st_size
    try:
        os.remove(path)
    except PermissionError:
        os.chmod(path, stat.S_IWRITE)
        os.remove(path)
    return size


def no_active_milestone(root: Path) -> bool:
    """ROADMAP.md 에 열린 milestone 이 없다고 확실할 때만 True. 그 밖엔 전부 False."""
    path = Path(root) / "ROADMAP.md"
    if not path.is_file():
        return False
    try:
        spec = importlib.util.spec_from_file_location("_roadmap_parse_sweep", PARSER)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _goal, milestones, _parked = mod.parse_roadmap(path)
    except Exception:  # noqa: BLE001 — 불확실 = 안 비움
        return False
    if not milestones:
        return False
    for ms in milestones:
        status = (ms.get("status") or "").strip().lower()
        if not status or status in OPEN_STATUSES:
            return False
    return True


def sweep_tmp(root: Path, days: float = 7, now: float | None = None) -> str | None:
    """tmp/ 에서 `days` 일 넘게 안 고친 항목을 보고한다. 삭제하지 않는다."""
    root = Path(root)
    tmp = root / "tmp"
    if not tmp.is_dir() or _is_link(tmp):
        return None
    now = time.time() if now is None else now
    limit = days * 86400
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", "tmp"], capture_output=True)
    tracked = {t for t in out.stdout.decode("utf-8", "replace").split("\0") if t}
    old, total, failed = 0, 0, []
    for entry in sorted(tmp.iterdir()):
        total += 1
        rel = entry.relative_to(root).as_posix()
        if rel in tracked or any(t.startswith(rel + "/") for t in tracked):
            continue
        try:
            if now - _newest_mtime(entry) < limit:
                continue
            old += 1
        except OSError as exc:
            failed.append(f"{entry.name}({type(exc).__name__})")
    day = int(days) if float(days).is_integer() else days
    line = f"{day}일 지난 항목 {old}개 · 전체 보존 {total}개 (자동 삭제 안 함)"
    if failed:
        line += " · 확인 실패 " + ", ".join(failed[:5])
    return line


def run(root: Path, days: float = 7) -> str | None:
    """active milestone 이 없는 레포에서만 sweep. 아니면 None(출력 없음)."""
    if not no_active_milestone(root):
        return None
    return sweep_tmp(root, days)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=".")
    ap.add_argument("--days", type=float, default=7)
    a = ap.parse_args(argv)
    try:
        line = run(Path(a.root), a.days)
    except Exception as exc:  # noqa: BLE001
        line = f"실패({type(exc).__name__})"
    if line:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
