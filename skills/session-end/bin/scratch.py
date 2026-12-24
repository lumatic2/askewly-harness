"""Only single-use directories created here are eligible. Unknown or interrupted runs stay."""
import argparse
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import time


BASE = Path("D:/askewly-scratch") if os.name == "nt" else Path.home()/".cache/askewly-scratch"
LINGER = 120    # seconds; one-shot build JVMs leave within 3 s, once about a minute on a loaded PC
# These daemons outlive the build by hours, so every Gradle build looked unfinished and left its folder (2026-12-23).
NO_DAEMONS = "-Dorg.gradle.daemon=false -Dkotlin.compiler.execution.strategy=in-process"


def checked(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024 or path.is_mount():
        raise ValueError(f"링크 또는 마운트 보존 {path}")
    return info


def allocate(store, kind):
    if not BASE.is_absolute():
        raise ValueError("임시 저장소 절대 경로 필요")
    BASE.mkdir(mode=0o700, parents=True, exist_ok=True)
    checked(BASE)
    if BASE.resolve() != BASE:
        raise ValueError("임시 저장소 경로 확인 필요")
    if os.name == "nt" and shutil.disk_usage(BASE).free < 10 * 2**30:
        raise OSError("D: 여유 10 GiB 미만, 대용량 임시 작업 보류")
    path = BASE / secrets.token_hex(16)
    path.mkdir(mode=0o700)
    info = checked(path)
    row = dict(path=str(path), dev=info.st_dev, ino=info.st_ino, kind=kind,
               root=str(store.root), session=store.session, work=store.work, time=time.time())
    data = path/"data"
    data.mkdir()
    row["data_ino"] = checked(data).st_ino
    (path/".owner.json").write_text(json.dumps(row), encoding="utf8")
    import usage
    usage.record(path/"data", 0, store.work, store.session)
    return row


def inspect(row):
    path = Path(row["path"])
    if path.parent != BASE or not re.fullmatch("[0-9a-f]{32}", path.name):
        raise ValueError("등록 경로 불일치")
    checked(BASE)
    info = checked(path)
    if (info.st_dev, info.st_ino) != (row["dev"], row["ino"]) or path.resolve() != path:
        raise ValueError("폴더 식별 불일치")
    marker = path/".owner.json"
    checked(marker)
    if json.loads(marker.read_text(encoding="utf8")) != row:
        raise ValueError("소유권 불일치")
    if {p.name for p in path.iterdir()} != {".owner.json", "data"}:
        raise ValueError("미등록 항목 보존")
    if checked(path/"data").st_ino != row.get("data_ino"):
        raise ValueError("데이터 폴더 교체 감지")
    return path


def fresh_avd(home, name, config):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("잘못된 전용 AVD 이름")
    text = config.read_text(encoding="utf8")
    target = re.search(r"(?m)^image\.sysdir\.1\s*=\s*system-images[\\/](android-\d+)[\\/]", text)
    if not target:
        raise ValueError("SDK 시스템 이미지 필요")
    data = home/(name+".avd")
    data.mkdir()
    (data/"config.ini").write_text(text, encoding="utf8")
    (home/(name+".ini")).write_text(
        f"avd.ini.encoding=UTF-8\npath={data}\ntarget={target[1]}\n", encoding="utf8")
    return data


def measure(folder, verify_idle=False, links=None):
    """Hard links count as shared only when some name lies outside the folder (builds link their own outputs)."""
    checked(folder)
    top, links = links is None, {} if links is None else links
    size = 0
    for p in folder.iterdir():
        info = p.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 1024:
            raise ValueError("연결된 항목 보존")
        if stat.S_ISDIR(info.st_mode):
            size += measure(p, verify_idle, links)
        elif stat.S_ISREG(info.st_mode):
            if verify_idle and os.name == "nt":
                import win32file
                import pywintypes
                try:
                    win32file.CreateFile(str(p), win32file.GENERIC_READ, 0, None,
                                         win32file.OPEN_EXISTING, 0, None).Close()
                except pywintypes.error as exc:
                    raise OSError(f"사용 여부 확인 실패 {p}") from exc
            if info.st_nlink > 1:
                inode = (info.st_dev, info.st_ino)
                links[inode] = links.get(inode, info.st_nlink) - 1
                if links[inode] < info.st_nlink - 1:
                    continue                    # another name of a file already counted
            size += info.st_size
        else:
            raise ValueError("특수 파일 보존")
    if top and any(links.values()):
        raise ValueError("폴더 밖과 공유하는 파일 보존")
    return size


def finish(row, verified):
    """Called only by the originating runner, or after Store.close confirmed shutdown."""
    import usage
    try:
        path = inspect(row)
        size = measure(path/"data", verified)
        if size >= 10 * 2**30:
            print(f"10 GiB 이상 {row['kind']} {row['work']} {row['session']} {path}", file=sys.stderr)
        usage.record(path/"data", size, row["work"], row["session"])
        if not verified or (path/"data"/".keep").exists():
            return dict(state="preserved", path=str(path), bytes=size)
        inspect(row)
        shutil.rmtree(path/"data")
        (path/".owner.json").unlink()
        path.rmdir()
        usage.record(path/"data", 0, row["work"], row["session"])
        return dict(state="reclaimed", path=str(path), bytes=size)
    except (OSError, ValueError, RecursionError) as e:
        return dict(state="unverified", path=row["path"], reason=str(e))


def leftovers(alive):
    end = time.monotonic() + LINGER
    while (pids := alive()) and time.monotonic() < end:
        time.sleep(0.2)
    return pids


def execute(command, env, root):
    # A detached worker must not lose its files when its launcher returns.
    if os.name == "nt":
        import win32job as job
        name = "scratch-" + secrets.token_hex(16)
        handle = job.CreateJobObject(None, name)
        helper = """
import subprocess, sys, win32api, win32job as job
h = job.OpenJobObject(job.JOB_OBJECT_ASSIGN_PROCESS, False, sys.argv[1])
job.AssignProcessToJobObject(h, win32api.GetCurrentProcess())
sys.exit(subprocess.call(sys.argv[2:]))
"""
        code = subprocess.call([sys.executable, "-c", helper, name, *command], env=env, cwd=root)
        return code, code == 0 and leftovers(
            lambda: job.QueryInformationJobObject(handle, job.JobObjectBasicProcessIdList))
    proc = subprocess.Popen(command, env=env, cwd=root, start_new_session=True)
    code = proc.wait()

    def alive():
        try:
            os.killpg(proc.pid, 0)
        except ProcessLookupError:
            return ()
        return (proc.pid,)
    return code, code == 0 and leftovers(alive)


def run(store, kind, command):
    row = allocate(store, kind)
    env = dict(os.environ, ASKEWLY_SCRATCH=str(Path(row["path"])/"data"),
               GRADLE_OPTS=f"{os.environ.get('GRADLE_OPTS', '')} {NO_DAEMONS}".strip())
    print("일회용 작업 공간", env["ASKEWLY_SCRATCH"], file=sys.stderr, flush=True)
    code, left = execute(command, env, store.root)
    report = finish(row, code == 0 and not left)
    if left:
        report["reason"] = f"명령은 끝났는데 남은 프로세스 {', '.join(map(str, left))}"
    print(json.dumps(report, ensure_ascii=False), file=sys.stderr)
    return code or (0 if report["state"] == "reclaimed" else 1)


def pending(root):
    if not BASE.exists():
        return
    checked(BASE)
    for path in BASE.iterdir():
        try:
            checked(path)
            checked(path/".owner.json")
            row = json.loads((path/".owner.json").read_text(encoding="utf8"))
            if row["root"] == str(root.resolve()):
                yield f"{row['work']} ({row['session']}, {row['kind']}) {path}"
        except (OSError, KeyError, TypeError, ValueError):
            yield f"소유 확인 필요 {path}"


def newest(folder):
    latest = folder.lstat().st_mtime
    for p in folder.iterdir():
        info = p.lstat()
        latest = max(latest, newest(p) if stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode)
                     and not getattr(info, "st_file_attributes", 0) & 1024 else info.st_mtime)
    return latest


def reclaim(root, work, quiet_seconds=600):
    """Leftovers of one work in one repo. Anything kept, recently written, in use or unverifiable stays."""
    reports = []
    if not BASE.exists():
        return reports
    checked(BASE)
    for path in sorted(BASE.iterdir()):
        try:
            checked(path)
            checked(path/".owner.json")
            row = json.loads((path/".owner.json").read_text(encoding="utf8"))
            if row["root"] != str(Path(root).resolve()) or row["work"] != work:
                continue
            if (path/"data"/".keep").exists():
                reports.append(dict(state="preserved", path=str(path), reason=".keep"))
            elif time.time() - newest(path/"data") < quiet_seconds:
                reports.append(dict(state="preserved", path=str(path), reason="최근 변경"))
            else:
                reports.append(finish(row, True))
        except (OSError, KeyError, TypeError, ValueError, RecursionError) as e:
            reports.append(dict(state="unverified", path=str(path), reason=str(e)))
    return reports


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--reclaim", metavar="WORK", help="이 작업이 남긴 유휴 공간만 회수한다")
    parser.add_argument("--quiet-minutes", type=float, default=10)
    args = parser.parse_args()
    if args.reclaim:
        rows = reclaim(args.root, args.reclaim, args.quiet_minutes * 60)
        for row in rows:
            if row["state"] != "reclaimed":
                print("남김", row["path"], row.get("reason", row["state"]))
        done = [r for r in rows if r["state"] == "reclaimed"]
        print(f"회수 {len(done)}개 {sum(r['bytes'] for r in done) / 2**30:.2f} GiB · 남김 {len(rows) - len(done)}개")
        sys.exit(0)
    for item in pending(args.root):
        print("사용 중 또는 미회수", item)
