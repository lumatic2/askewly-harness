#!/usr/bin/env python3
"""마감 닫기 한 번에 — report_close → ROADMAP complete → 계획서 archive 이동 → 포인터 수리 → (150줄 초과면) compact.

harness-done 5·6단계를 명령 4~5개로 따로 부르던 것을 묶는다(2026-11-16). 각 단계는 원래 스크립트를
그대로 부르고, 실패하면 그 자리에서 멈춰 어느 단계인지 찍는다. 이미 끝난 단계(계획서가 이미 archive 에
있음)는 건너뛴다. 검사 규칙은 각 스크립트가 소유한다 — 여기서 새로 판정하지 않는다.

Usage:
  close_milestone.py --root <레포> --report <완료 노트> --task-id <work-id> --milestone <M-id>
                     --summary "<사용자용 한 문장>" [--plan <계획서>] [--roadmap-summary "<한 줄>"]
  갈래 닫기: ... --branch --agreed "<사용자가 마감·합치자 류로 한 말 원문>"   (원문 없이는 거부 — exit 2)

exit: 0 = 전부 끝 / 1 = 어느 단계가 실패(출력에 단계 이름) / 2 = 사용법 오류
"""

from __future__ import annotations

import argparse
import hashlib
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parents[1] / "harness-run" / "scripts"
MAX_LINES = 150
BRANCH_FILE = ".harness/fanout/branch.json"


def run(step: str, cmd: list[str], cwd: Path) -> bool:
    print(f"[close] {step}: {' '.join(cmd[1:])}")
    out = subprocess.run(cmd, cwd=str(cwd), text=True, encoding="utf-8", errors="replace",
                         capture_output=True)
    for stream in (out.stdout, out.stderr):
        if stream.strip():
            print(stream.rstrip())
    if out.returncode != 0:
        print(f"[close] 실패 — {step} (exit {out.returncode}). 고친 뒤 같은 명령을 다시 돌린다 — 끝난 단계는 건너뛴다.",
              file=sys.stderr)
        return False
    return True


def repair_ok(returncode: int, stdout: str, stderr: str) -> bool:
    """repair-plan-pointers 결과가 마감을 멈출 만한가. 「판정 불가」만 남은 exit 1 은 경고로 넘어간다 —
    고칠 수 없는 포인터는 보류된 다른 milestone 것일 수 있다. 예외로 죽은 경우 등은 멈춘다."""
    if returncode == 0:
        return True
    return returncode == 1 and "판정 불가" in stdout and "Traceback" not in stderr


def repair_pointers(py: str, root: Path) -> bool:
    cmd = [py, str(SCRIPTS / "roadmap_sync.py"), "repair-plan-pointers"]
    print(f"[close] repair-plan-pointers: {' '.join(cmd[1:])}")
    out = subprocess.run(cmd, cwd=str(root), text=True, encoding="utf-8", errors="replace", capture_output=True)
    for stream in (out.stdout, out.stderr):
        if stream.strip():
            print(stream.rstrip())
    if not repair_ok(out.returncode, out.stdout, out.stderr):
        print(f"[close] 실패 — repair-plan-pointers (exit {out.returncode}). 고친 뒤 같은 명령을 다시 돌린다 — 끝난 단계는 건너뛴다.",
              file=sys.stderr)
        return False
    if out.returncode != 0:
        print("[close] 경고 — 위 포인터는 판정 불가라 그대로 둔다(마감은 계속). 다른 milestone 의 것이면 무시해도 된다.")
    return True


def tracked(root: Path, rel: str) -> bool:
    out = subprocess.run(["git", "-C", str(root), "ls-files", "--", rel], capture_output=True, text=True)
    return out.returncode == 0 and bool(out.stdout.strip())


def status_entries(root: Path) -> dict[str, tuple[str, str | None]] | None:
    """`git status` 를 파일 단위로 읽는다: 경로 → (XY 두 글자, 이름이 바뀐 경우 옛 경로). git 을 못 읽으면 None."""
    out = subprocess.run(["git", "--no-optional-locks", "-C", str(root), "status", "--porcelain=v1", "-z", "--untracked-files=all"],
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    if out.returncode != 0:
        return None
    entries: dict[str, tuple[str, str | None]] = {}
    parts = iter(out.stdout.split("\0"))
    for part in parts:
        if len(part) < 4:
            continue
        xy, path = part[:2], part[3:]
        entries[path] = (xy, next(parts, None) if xy[0] in "RC" else None)
    return entries


def digests(root: Path, entries: dict[str, tuple[str, str | None]] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for rel in entries or {}:
        try:
            out[rel] = hashlib.sha1((root / rel).read_bytes()).hexdigest()
        except OSError:
            out[rel] = "gone"
    return out


def ignored(root: Path, rel: str) -> bool:
    return subprocess.run(["git", "-C", str(root), "check-ignore", "-q", "--", rel],
                          capture_output=True).returncode == 0


def print_commit_commands(root: Path, milestone: str, before: dict[str, str], fixed: list[str]) -> None:
    """이 마감에서 스크립트가 바꾼 파일 중 `git add` 가 필요한 것만 골라 그대로 실행되는 명령을 찍는다.

    에이전트가 경로를 손으로 적다가 이미 없는 옛 `plans/<파일>` 이나 gitignore 된 경로를 넣어 `git add` 가
    통째로 실패하던 것을 막는다(2026-11-17 이후 마감 10건 중 6건). 스스로 커밋하지는 않는다."""
    after = status_entries(root)
    if after is None:
        print("[close] 끝 — git 상태를 읽지 못해 경로 목록을 만들지 못했다. 노트·ROADMAP·계획서 이동을 pathspec 커밋한다")
        return
    now = digests(root, after)
    # 고정 후보(노트·ROADMAP·BACKLOG·옮긴 계획서) + 이 실행 동안 내용이 바뀐 파일(포인터 수리 등). 하네스 상태는 뺀다
    cands = {c for c in fixed if c} | {p for p, d in now.items() if before.get(p) != d}
    cands = {c for c in cands if c != ".harness" and not c.startswith(".harness/")}
    to_add, commit_paths, moves, not_trackable = [], [], [], []
    for rel in sorted(cands):
        if rel in after:
            xy, orig = after[rel]
            if xy[0] in "RC" and orig:
                moves.append((orig, rel))
                commit_paths.append(orig)
            if xy[1] != " ":  # 작업 트리에 스테이징 안 된 변경이 있다 = add 가 필요하다
                to_add.append(rel)
            commit_paths.append(rel)
        elif (root / rel).exists() and ignored(root, rel):
            not_trackable.append(rel)
    print("[close] 끝 — 아래 명령을 그대로 실행해 마감 커밋을 만든다 (push 는 따로)")
    for old, new in moves:
        print(f"[close] 이동은 이미 스테이징됨: {old} → {new} (add 목록에 넣지 않는다)")
    if not_trackable:
        print("[close] gitignore 대상이라 추적할 수 없어 커밋에서 뺀다: " + ", ".join(not_trackable))
    if not commit_paths:
        print("[close] 커밋할 변경이 없다")
        return
    if to_add:
        print("git add -- " + " ".join(shlex.quote(p) for p in to_add))
    print(f"git commit -m {shlex.quote(f'chore(roadmap): {milestone} 완료')} -- "
          + " ".join(shlex.quote(p) for p in sorted(set(commit_paths))))


def record_agreed(report: Path, agreed: str) -> None:
    """합의 원문을 노트 §1 끝에 `합의: <원문>` 한 줄로 남긴다. 이미 있으면 그대로 둔다(다시 돌려도 한 줄).

    §1(`## 1.` 절)이 있으면 그 절의 끝에, 없으면(세 줄 노트) `확인 방법:` 줄 바로 아래에, 그것도 없으면 맨 끝에 넣는다."""
    line = f"합의: {agreed}"
    text = report.read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    if line in lines:
        return
    at = None
    start = next((i for i, ln in enumerate(lines) if re.match(r"^##\s+1\.", ln)), None)
    if start is not None:
        end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
        at = end
        while at > start + 1 and not lines[at - 1].strip():
            at -= 1
    else:
        how = next((i for i, ln in enumerate(lines) if ln.strip().startswith("확인 방법:")), None)
        at = how + 1 if how is not None else len(lines)
    lines.insert(at, line)
    report.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def ledger_has_completion(root: Path, task_id: str) -> bool:
    ledger = root / ".harness" / "execution-ledger.jsonl"
    try:
        text = ledger.read_text(encoding="utf-8")
    except OSError:
        return False
    return any('"task_completed"' in ln and f'"{task_id}"' in ln for ln in text.splitlines())


def move_plan(root: Path, plan: Path) -> tuple[bool, Path]:
    plan = plan if plan.is_absolute() else root / plan
    dest = root / "archive" / "plans" / plan.name
    if not plan.exists() and dest.exists():
        print(f"[close] 계획서 이동: 이미 archive 에 있다 — {dest.relative_to(root).as_posix()}")
        return True, dest
    if not plan.exists():
        print(f"[close] 실패 — 계획서가 없다: {plan}", file=sys.stderr)
        return False, dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    rel = plan.relative_to(root).as_posix()
    if tracked(root, rel):
        ok = subprocess.run(["git", "-C", str(root), "mv", rel, dest.relative_to(root).as_posix()]).returncode == 0
        if not ok:
            print(f"[close] 실패 — git mv {rel}", file=sys.stderr)
            return False, dest
    else:
        shutil.move(str(plan), str(dest))
    print(f"[close] 계획서 이동: {rel} → {dest.relative_to(root).as_posix()}")
    return True, dest


TMP_KEEP_RECENT_SEC = 2 * 3600  # 이 안에 고친 것은 다른 세션이 쓰는 중일 수 있어 남긴다


def _is_link(path: Path) -> bool:
    try:
        return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())
    except OSError:
        return True


def _newest_mtime(path: Path) -> float:
    """항목과 바로 아래 자식의 최근 수정 시각(깊게 걷지 않는다 — 큰 tmp 에서 마감을 붙잡지 않게)."""
    newest = path.lstat().st_mtime
    if path.is_dir() and not _is_link(path):
        try:
            for child in path.iterdir():
                if _is_link(child):  # 정션·링크의 시각은 쓰임의 신호가 아니다
                    continue
                try:
                    newest = max(newest, child.lstat().st_mtime)
                except OSError:
                    continue
        except OSError:
            pass
    return newest


def empty_tmp(root: Path, now: float | None = None) -> str | None:
    """milestone 마감 때 오래된 tmp 항목을 보고하며 삭제하지 않는다."""
    import time
    tmp = root / "tmp"
    if not tmp.is_dir() or _is_link(tmp):
        return None
    now = time.time() if now is None else now
    tracked_out = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", "tmp"], capture_output=True)
    tracked = {t for t in tracked_out.stdout.decode("utf-8", "replace").split("\0") if t}
    old, total, failed = 0, 0, []
    for entry in sorted(tmp.iterdir()):
        total += 1
        rel = entry.relative_to(root).as_posix()
        if rel in tracked or any(t.startswith(rel + "/") for t in tracked):
            continue
        try:
            if now - _newest_mtime(entry) < TMP_KEEP_RECENT_SEC:
                continue
            old += 1
        except OSError as exc:
            failed.append(f"{entry.name}({type(exc).__name__})")
    line = f"tmp 확인 — 오래된 항목 {old}개 · 보존 {total}개 (자동 삭제 안 함)"
    if failed:
        line += " · 확인 실패 " + ", ".join(failed[:5])
    return line


MSYS_MANGLED = re.compile(r"(?:^|\s)[A-Za-z]:[/\\](?:Program Files[/\\])?Git[/\\]")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--root", type=Path, default=Path("."))
    p.add_argument("--report", type=Path, required=True)
    p.add_argument("--task-id", required=True)
    p.add_argument("--session", help="continuation owner runtime:UUID")
    p.add_argument("--milestone", required=True)
    p.add_argument("--summary", required=True)
    p.add_argument("--plan", type=Path)
    p.add_argument("--roadmap-summary", default=None, help="ROADMAP 한 줄 (기본 = --summary)")
    p.add_argument("--branch", action="store_true",
                   help="팬아웃 갈래 닫기 — report_close 만 돌리고 ROADMAP·계획서·compact 는 건드리지 않는다")
    p.add_argument("--agreed", default=None,
                   help="--branch 전용 — 사용자가 마감·합치자 류로 한 말의 원문. 갈래는 DoD 를 채워도 스스로 닫지 않는다. "
                        "노트 §1 끝에 `합의: <원문>` 으로 남는다")
    p.add_argument("--force-roadmap", action="store_true",
                   help="ROADMAP 마커가 active 가 아닌(계획 승인 없이 pending·blocked 로 남은) milestone 을 닫는다 — "
                        "roadmap_sync complete --force. 사용자가 이 milestone 마감을 승인했을 때만 쓴다")
    p.add_argument("--keep-tmp", action="store_true", help="tmp/ 확인을 건너뛴다")
    a = p.parse_args(argv)
    # Git Bash(MSYS) 는 `/sites` 로 시작하는 인자를 `C:/Program Files/Git/sites` 로 바꿔 넘긴다 — 원장 요약이
    # 조용히 깨졌다(2026-11-23 example-site m214-lean-storage). 셸 단계라 복원할 수 없으니 거부한다.
    for flag, val in (("--summary", a.summary), ("--roadmap-summary", a.roadmap_summary)):
        if val and MSYS_MANGLED.search(val):
            print(f"[close] 거부 — {flag} 가 MSYS 경로 변환으로 망가져 도착했다: {val[:60]!r} — "
                  "다시 돌리는 법: 같은 명령 앞에 `MSYS_NO_PATHCONV=1 ` 을 붙이거나, `/` 로 시작하지 않게 고쳐 쓰거나(예: `sites/`), PowerShell 에서 부른다", file=sys.stderr)
            return 2
    root = a.root.resolve()
    py = sys.executable
    report = a.report if a.report.is_absolute() else root / a.report
    has_deliverable = (root / BRANCH_FILE).is_file()
    if a.branch and not has_deliverable:
        print(f"[close] 거부 — --branch 는 갈래 전달물({BRANCH_FILE})이 있는 워크트리에서만 쓴다", file=sys.stderr)
        return 2
    if has_deliverable and not a.branch:
        print(f"[close] 거부 — 갈래 워크트리({BRANCH_FILE} 있음)에서는 --branch 로 닫는다. "
              "ROADMAP·계획서는 메인이 닫는다", file=sys.stderr)
        return 2
    agreed = " ".join((a.agreed or "").split())
    if a.branch and not agreed:
        print("[close] 거부 — 갈래 닫기는 사용자 합의 원문이 필요하다(--agreed \"<원문>\"). 갈래는 DoD 를 채워도 스스로 닫지 않는다 — "
              "보고하고 기다리다가, 사용자가 이 탭에서 마감·합치자 류로 말하면 그 말을 그대로 넘긴다", file=sys.stderr)
        return 2
    evidence = report.relative_to(root).as_posix() if report.is_relative_to(root) else str(report)
    before = digests(root, status_entries(root))  # 끝에서 이 실행이 바꾼 파일을 가려내는 기준
    fixed = [evidence if report.is_relative_to(root) else "", "ROADMAP.md"]

    sys.path.insert(0, str(SCRIPTS))
    try:
        import site_completion
        problem = site_completion.check(root, a.task_id)
    finally:
        sys.path.pop(0)
    if problem:
        print(problem, file=sys.stderr)
        return 1
    if a.branch:
        try:
            record_agreed(report, agreed)
        except OSError as error:
            print(f"[close] 실패 — 합의 줄을 노트에 쓰지 못했다: {report} ({error})", file=sys.stderr)
            return 1

    if ledger_has_completion(root, a.task_id):
        print(f"[close] report_close: 이미 닫혔다({a.task_id}) — 건너뛴다")
    elif not run("report_close", [py, str(SCRIPTS / "report_close.py"), str(report), "--task-id", a.task_id,
                                  "--root", str(root), "--summary", a.summary,
                                  *(["--session", a.session] if a.session else [])], root):
        return 1

    if a.branch:
        note = str(report)
        print("[close] 갈래 닫기 — roadmap·계획서·compact 건너뜀. 아래 명령으로 메인에 완료를 알린다(직접 실행)")
        print(f"python {SCRIPTS / 'fanout.py'} ready --root {shlex.quote(str(root))} --note {shlex.quote(note)}")
        return 0

    roadmap = root / "ROADMAP.md"
    if roadmap.exists():
        if not run("roadmap complete", [py, str(SCRIPTS / "roadmap_sync.py"), "complete", "--milestone", a.milestone,
                                        "--evidence", evidence, "--summary", a.roadmap_summary or a.summary]
                                       + (["--force"] if a.force_roadmap else []), root):
            return 1
    else:
        print("[close] ROADMAP.md 없음 — complete·compact 건너뜀")

    if a.plan is not None:
        ok, dest = move_plan(root, a.plan)
        if not ok:
            return 1
        fixed.append(dest.relative_to(root).as_posix())
        if roadmap.exists() and not repair_pointers(py, root):
            return 1

    if roadmap.exists():
        lines = len(roadmap.read_text(encoding="utf-8").splitlines())
        if lines > MAX_LINES:
            if not run("compact", [py, str(SCRIPTS / "roadmap_sync.py"), "compact", "--max-lines", str(MAX_LINES),
                                   "--backlog", "docs/BACKLOG.md"], root):
                return 1
            fixed.append("docs/BACKLOG.md")
        else:
            print(f"[close] compact: ROADMAP {lines}줄 ≤ {MAX_LINES} — 건너뜀")
    if not a.keep_tmp:
        tmp_line = empty_tmp(root)
        if tmp_line:
            print(f"[close] {tmp_line}")
    print_commit_commands(root, a.milestone, before, fixed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
