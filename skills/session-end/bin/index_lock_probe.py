"""Git 잠금의 현재 보유자 증거만 수집한다. 잠금은 변경하지 않는다."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def _command(proc):
    # 고정된 Git 동사만 남긴다. 경로·-c 설정값·명령줄은 로그에 쓰지 않는다.
    args = iter(proc.cmdline()[1:])
    for arg in args:
        if arg in ("-c", "-C", "--git-dir", "--work-tree"):
            next(args, None)
        elif not arg.startswith("-"):
            return arg if arg in {"status", "commit", "add", "reset", "checkout", "restore",
                                  "switch", "merge", "rebase", "update-index", "read-tree"} else "other"
    return "unknown"


def owners(lock):
    try:
        import psutil
    except ImportError:
        return "psutil 없음"
    result = []
    for proc in psutil.process_iter(["name"]):
        if (proc.info["name"] or "").lower() not in {"git.exe", "git"}:
            continue
        row = {"pid": proc.pid, "holds_lock": None}
        try:
            row["started"] = proc.create_time()
            row["holds_lock"] = any(os.path.normcase(f.path) == os.path.normcase(str(lock))
                                    for f in proc.open_files())
            parent = proc.parent()
            if parent:
                row.update(parent_pid=parent.pid, parent=parent.name())
                if row["parent"].lower() in ("git.exe", "git") and hasattr(parent, "parent"):
                    caller = parent.parent()  # Git for Windows의 cmd/git.exe 실행기 너머
                    if caller:
                        row.update(caller_pid=caller.pid, caller=caller.name())
            if row["holds_lock"] and hasattr(proc, "cmdline"):
                row["git_command"] = _command(proc)
        except (psutil.Error, OSError):
            pass
        result.append(row)
    return result


def observe(repo, lock, log, event=None):
    stat = lock.stat()
    ts = datetime.now(timezone.utc).isoformat()
    procs = owners(lock)
    after = lock.stat()
    if (stat.st_ino, stat.st_mtime_ns, stat.st_size) != (after.st_ino, after.st_mtime_ns, after.st_size):
        procs = "관측 중 잠금 변경"
    record = dict(ts=ts, repo=repo, lock=str(lock),
                  lock_age_sec=int(time.time() - stat.st_mtime), git_procs=procs)
    if event:
        record.update(event=event, file_id=stat.st_ino, size=stat.st_size)
    log.parent.mkdir(exist_ok=True, parents=True)
    with log.open("a", encoding="utf-8") as out:
        out.write(json.dumps(record, ensure_ascii=False) + "\n")
    if not event:
        print(f"[handoff] index.lock 보존 · {log} 확인. 보유자 미검출은 삭제 근거가 아닙니다.", file=sys.stderr)


def watch(repo, seconds, log):
    # 선택 진단만 watchdog을 쓴다. 마감 경로에는 추가 의존성이나 상주 프로세스가 없다.
    from watchdog.events import FileSystemEventHandler
    from watchdog.observers import Observer

    lock = Path(subprocess.check_output(
        ["git", "-C", repo, "rev-parse", "--path-format=absolute", "--git-path", "index.lock"],
        text=True, encoding="utf-8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).strip()).resolve()

    class Handler(FileSystemEventHandler):
        def on_created(self, event):
            if not event.is_directory and Path(event.src_path) == lock:
                try:
                    observe(repo, lock, log, "created")
                except FileNotFoundError:
                    pass  # 보유자 확인 전에 사라졌으면 생성자를 추정하지 않는다.

    observer = Observer()
    observer.schedule(Handler(), str(lock.parent), recursive=False)
    observer.start()
    try:
        print(f"index.lock 관측 시작 · {seconds}초 · {lock}", flush=True)
        time.sleep(seconds)
    finally:
        observer.stop()
        observer.join()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--watch"]:
        parser = argparse.ArgumentParser()
        parser.add_argument("--watch", required=True, metavar="REPO")
        parser.add_argument("--seconds", type=int, default=120)
        parser.add_argument("--log", type=Path, default=Path.home() / ".claude/logs/git-index-lock.jsonl")
        args = parser.parse_args()
        if not 1 <= args.seconds <= 3600:
            parser.error("--seconds must be between 1 and 3600")
        watch(args.watch, args.seconds, args.log)
    else:
        observe(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
