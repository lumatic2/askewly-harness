#!/usr/bin/env python3
"""마감 시 폴더 사용량을 기록하고 큰 폴더를 알린다. 삭제하지 않는다."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path

HISTORY = Path.home() / '.local' / 'state' / 'askewly-storage' / 'usage.jsonl'
BUDGET = 15.0
BIG = 10 * 1024 ** 3


@contextmanager
def _lock(path):
    with open(path, 'a+b') as lock:
        if os.name == 'nt':
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == 'nt':
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock, fcntl.LOCK_UN)


def record(path, size, work, owner):
    """완료된 측정 한 건을 프로세스 간 잠금으로 기록한다."""
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    row = {'time': int(time.time()), 'path': str(Path(path).resolve()),
           'bytes': int(size), 'work': work, 'owner': owner}
    with _lock(HISTORY.with_suffix('.lock')):
        with open(HISTORY, 'a', encoding='utf-8', newline='\n') as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + '\n')


def _link(path):
    try:
        return path.is_symlink() or (hasattr(path, 'is_junction') and path.is_junction())
    except OSError:
        return True


def _measure(path, deadline):
    size, newest, complete = 0, 0, True
    stack = [path]
    while stack:
        if time.monotonic() >= deadline:
            return size, False, newest
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if time.monotonic() >= deadline:
                        return size, False, newest
                    try:
                        stat = entry.stat(follow_symlinks=False)
                        if entry.is_symlink() or getattr(stat, "st_file_attributes", 0) & 1024:
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            newest = max(newest, stat.st_atime, stat.st_mtime)
                            size += stat.st_size
                    except OSError:
                        complete = False
        except OSError:
            complete = False
    return size, complete, newest


def _build_idle():
    # 열거 실패나 프로세스 정보 접근 실패는 안전하게 미확인으로 취급한다.
    try:
        import psutil
        for process in psutil.process_iter(['name']):
            name = process.info['name']
            if name is None:
                return False
            if name.lower().removesuffix('.exe') in ('cargo', 'rustc'):
                return False
        return True
    except Exception:  # 프로세스 열거가 불가능하면 제안하지 않는다
        return False


def scan(root, work, owner):
    root = Path(root).resolve()
    deadline = time.monotonic() + BUDGET
    try:
        candidates = [p for p in sorted(root.iterdir()) if p.name != '.git' and not _link(p) and p.is_dir()]
    except OSError as exc:
        print(f'사용량 일부: {root} 읽기 실패 ({exc})')
        return
    special = root / 'tauri-poc' / 'src-tauri' / 'target'
    scratch = os.environ.get('ASKEWLY_SCRATCH')
    if scratch:
        p = Path(scratch)
        if p.is_absolute() and p.is_relative_to(root):
            candidates.append(p)
    if root.name == 'example-project':
        candidates.append(special)
    # Separate temporary, build and cache observations so one old tree cannot
    # consume the full budget before the active output is seen.
    priority = {'tmp': 0, 'target': 1, 'build': 2}
    candidates.sort(key=lambda p: (priority.get(p.name, 3), str(p)))
    seen = set()
    for path in candidates:
        if time.monotonic() >= deadline:
            print('사용량 일부 측정 — 남은 폴더는 시간 제한으로 제외')
            break
        if path in seen or _link(path) or not path.is_dir():
            continue
        # 부모 경로에 정션이 있는 특수 경로도 건너뛴다.
        if any(_link(p) for p in path.parents if p != root and root in p.parents):
            continue
        seen.add(path)
        end = min(deadline, time.monotonic() + BUDGET / 3) if path.name in priority else deadline
        size, complete, newest = _measure(path, end)
        if complete:
            try:
                record(path, size, work, owner)
            except OSError as exc:
                print(f'사용량 기록 실패: {path} ({exc})')
        if not complete or size >= BIG:
            print(f'사용량 {path}: {size / 1024**3:.2f} GiB' + (' (일부 측정, 이력 제외)' if not complete else '') +
                  (f' ⚠ 10 GiB 이상 — 측정 세션 {owner}, 작업 {work}. 용도와 실제 소유 확인' if size >= BIG else ''))
        if complete and size >= BIG and path.name == 'target' and (path.parent / 'Cargo.toml').is_file() and newest and time.time() - newest >= 30 * 86400 and _build_idle():
            print(f'Rust 캐시 {path}: 30일 이상 미사용, 빌드 미실행 — {path.parent}에서 cargo clean --profile dev 검토')


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', required=True)
    parser.add_argument('--work', required=True)
    parser.add_argument('--owner', required=True)
    args = parser.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except (AttributeError, ValueError):
        pass
    scan(args.root, args.work, args.owner)
    return 0


if __name__ == '__main__':
    sys.exit(main())
