#!/usr/bin/env python3
"""tmp_age.py — 레포 `tmp/` 의 7일 넘은 하위 폴더와 크기를 한 줄로 알린다(지우지 않는다).

example-site 요청 D(2026-11-22): 레포 224GB 중 tmp 103GB 가 회차 폴더·회수 백업으로 쌓였다.
마감 때 보이기만 한다 — 정리는 사람·그 레포 세션 몫. 정션·심볼릭 링크는 따라가지 않고, 시간 상한을 넘기면 「일부」로 적는다.
기준 the-orchestration-repo `memory/storage-layout.md` 규칙 1(레포 안 폴더 10GB 초과 → D:+정션).

  python tmp_age.py --root <레포> [--days 7]      # 출력 없음 = 알릴 것 없음, 항상 exit 0
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

BUDGET = 15.0  # 초 — 마감을 붙잡지 않는다
BIG = 10 * 1024**3


def _is_link(entry) -> bool:
    try:
        return entry.is_symlink() or (hasattr(entry, "is_junction") and entry.is_junction())
    except OSError:
        return True


def folder_size(path: Path, deadline: float) -> tuple[int, bool]:
    """(바이트, 끝까지 셌나). 링크·정션은 건너뛴다."""
    total, stack = 0, [str(path)]
    while stack:
        if time.monotonic() > deadline:
            return total, False
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    if _is_link(e):
                        continue
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total, True


def _fmt(n: int) -> str:
    return f"{n / 1024**3:.1f}GB" if n >= 1024**3 else f"{n / 1024**2:.0f}MB"


def report(root: Path, days: int = 7, now: float | None = None) -> str | None:
    tmp = root / "tmp"
    if not tmp.is_dir():
        return None
    now = time.time() if now is None else now
    deadline = time.monotonic() + BUDGET
    old = []
    for e in sorted(os.scandir(tmp), key=lambda x: x.name):
        if not e.is_dir(follow_symlinks=False) or _is_link(e):
            continue
        try:
            age = (now - e.stat(follow_symlinks=False).st_mtime) / 86400
        except OSError:
            continue
        if age < days:
            continue
        size, full = folder_size(Path(e.path), deadline)
        old.append((e.name, size, full, int(age)))
    if not old:
        return None
    total = sum(s for _, s, _, _ in old)
    partial = any(not f for _, _, f, _ in old)
    items = " · ".join(f"{n} {_fmt(s)}{'+' if not f else ''}({a}일)" for n, s, f, a in sorted(old, key=lambda x: -x[1])[:5])
    more = f" 외 {len(old) - 5}개" if len(old) > 5 else ""
    warn = " ⚠ 10GB 넘음 — D:+정션 또는 정리(storage-layout 규칙 1)" if total >= BIG else ""
    return f"tmp {days}일 넘은 폴더 {len(old)}개 · {_fmt(total)}{'(일부만 셈)' if partial else ''} — {items}{more}{warn}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=".")
    ap.add_argument("--days", type=int, default=7)
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    line = report(Path(a.root), a.days)
    if line:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
