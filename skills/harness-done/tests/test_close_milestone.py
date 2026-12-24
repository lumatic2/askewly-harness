"""close_milestone.py — report_close → ROADMAP complete → 계획서 archive 이동 → 포인터 수리를 한 번에."""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
from pathlib import Path

PROMOTED = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROMOTED / "harness-done" / "bin"))

import close_milestone  # noqa: E402
import report_evidence  # noqa: E402

ROADMAP = """# ROADMAP

## Active Milestones

<!-- harness:milestone id="M1" status="active" priority="P0" -->
### M1 - first proof
- DoD: run passes
- Evidence: evidence/run.json
- Gap: none
- Plan: plans/2026-11-16-M1-x.md
- Status: [ ]

## Completed
"""

NOTE = """# 완료 — M1

## 1. 결과
됐다.

## 2. 이슈와 해결
없음.

## 3. 증거
- 한 것: 내부 스크립트를 고쳤다
- 못 한 것: 없음
- 확인 방법: python -m pytest → 3 passed
"""


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        check=True, capture_output=True, text=True,
    ).stdout


def make_repo(tmp_path: Path, *, note_text: str = NOTE, ignore: str = "") -> tuple[Path, list[str]]:
    root = tmp_path / "repo"
    (root / "plans").mkdir(parents=True)
    git(root, "init", "-q")
    (root / ".gitignore").write_text(".harness/\n" + ignore, encoding="utf-8")
    (root / "ROADMAP.md").write_text(ROADMAP, encoding="utf-8")
    (root / "plans" / "2026-11-16-M1-x.md").write_text("# plan\n- [x] **step-1 — a**\n", encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-qm", "init")
    note = root / "archive" / "reports" / "2026-11-16-M1-x.md"
    note.parent.mkdir(parents=True)
    note.write_text(note_text, encoding="utf-8")
    report_evidence.main(["--root", str(root), "--base", "HEAD", "--write", str(note)])
    args = ["--root", str(root), "--report", "archive/reports/2026-11-16-M1-x.md", "--task-id", "T1",
            "--milestone", "M1", "--summary", "첫 증명 완료", "--plan", "plans/2026-11-16-M1-x.md"]
    return root, args


def test_closes_moves_plan_and_is_rerunnable(tmp_path, capsys):
    root, args = make_repo(tmp_path)
    assert close_milestone.main(args) == 0
    ledger = (root / ".harness" / "execution-ledger.jsonl").read_text(encoding="utf-8")
    assert '"task_completed"' in ledger
    roadmap = (root / "ROADMAP.md").read_text(encoding="utf-8")
    assert 'id="M1" status="completed"' in roadmap
    assert (root / "archive" / "plans" / "2026-11-16-M1-x.md").exists()
    assert not (root / "plans" / "2026-11-16-M1-x.md").exists()
    assert "compact: ROADMAP" in capsys.readouterr().out  # 150줄 이하면 건너뛴다

    # 다시 돌려도 이미 끝난 단계는 건너뛰고 원장에 완료가 두 번 쌓이지 않는다
    assert close_milestone.main(args) == 0
    again = (root / ".harness" / "execution-ledger.jsonl").read_text(encoding="utf-8")
    assert again.count('"task_completed"') == 1
    assert "이미 닫혔다" in capsys.readouterr().out


def test_closes_without_suite_record(tmp_path, capfd):
    """M33 step-1: 스위트 기록 없이 닫히고, 스위트를 부르거나 안내하지 않는다(capfd — report_close 자식 출력까지)."""
    root, args = make_repo(tmp_path)
    assert not (root / ".harness" / "suite-gate.json").exists()
    assert close_milestone.main(args) == 0
    out = capfd.readouterr()
    assert "스위트" not in out.out and "스위트" not in out.err
    assert "suite_gate" not in out.out and "suite_gate" not in out.err
    assert not (root / ".harness" / "suite-gate.json").exists()
    assert 'id="M1" status="completed"' in (root / "ROADMAP.md").read_text(encoding="utf-8")


def test_stops_at_failed_step_without_touching_roadmap(tmp_path, capfd):
    # 세 줄(한 것·못 한 것·확인 방법) 중 `한 것:` 줄이 없는 노트는 report_close 가 거부한다
    root, args = make_repo(tmp_path, note_text=NOTE.replace("- 한 것: 내부 스크립트를 고쳤다\n", ""))
    assert close_milestone.main(args) == 1
    out = capfd.readouterr()
    assert "실패 — report_close" in out.err
    assert "`한 것:` 줄이 필요하다" in out.out  # report_close 의 거부 사유는 close 가 stdout 으로 옮겨 찍는다
    assert 'id="M1" status="active"' in (root / "ROADMAP.md").read_text(encoding="utf-8")
    assert (root / "plans" / "2026-11-16-M1-x.md").exists()


def printed_commands(out: str) -> dict[str, list[str]]:
    """스크립트가 끝에서 찍은 `git add`·`git commit` 줄을 셸 규칙대로 쪼갠다 — 그대로 실행되는지 보려고."""
    cmds: dict[str, list[str]] = {}
    for ln in out.splitlines():
        if ln.startswith("git add ") or ln.startswith("git commit "):
            words = shlex.split(ln)
            cmds[words[1]] = words
    return cmds


def run_printed(root: Path, words: list[str]) -> None:
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *words[1:]],
                   check=True, capture_output=True, text=True)


def test_prints_runnable_add_and_commit_without_moved_or_stale_paths(tmp_path, capsys):
    root, args = make_repo(tmp_path)
    assert close_milestone.main(args) == 0
    out = capsys.readouterr().out
    cmds = printed_commands(out)
    # 이미 `git mv` 로 스테이징된 이동은 add 목록에 없고, 이미 없는 옛 plans/ 경로도 없다
    assert cmds["add"] == ["git", "add", "--", "ROADMAP.md", "archive/reports/2026-11-16-M1-x.md"]
    assert "이동은 이미 스테이징됨: plans/2026-11-16-M1-x.md" in out
    assert "archive/plans/2026-11-16-M1-x.md" in out

    # 다시 돌려도(끝난 단계는 건너뜀) 같은 목록이 나온다
    assert close_milestone.main(args) == 0
    assert printed_commands(capsys.readouterr().out)["add"] == cmds["add"]

    # 찍힌 명령을 그대로 실행하면 add 가 통째로 실패하지 않고 마감 커밋에 이동·노트·ROADMAP 이 다 담긴다
    run_printed(root, cmds["add"])
    run_printed(root, cmds["commit"])
    assert git(root, "status", "--porcelain").strip() == ""
    shown = git(root, "show", "--name-status", "--format=", "HEAD")
    assert "ROADMAP.md" in shown and "archive/reports/2026-11-16-M1-x.md" in shown
    assert "archive/plans/2026-11-16-M1-x.md" in shown and "plans/2026-11-16-M1-x.md" in shown


def test_gitignored_paths_are_not_in_add_list_and_are_announced(tmp_path, capsys):
    # 추적 안 된 계획서를 gitignore 된 `archive/plans/` 로 옮기면 그 경로는 add 할 수 없다 (실제 add 통째 실패 사례)
    root, args = make_repo(tmp_path, ignore="archive/plans/\n")
    (root / "plans" / "2026-11-16-M1-y.md").write_text("# plan y\n", encoding="utf-8")
    args = [*args[:-1], "plans/2026-11-16-M1-y.md"]
    assert close_milestone.main(args) == 0
    out = capsys.readouterr().out
    cmds = printed_commands(out)
    assert cmds["add"] == ["git", "add", "--", "ROADMAP.md", "archive/reports/2026-11-16-M1-x.md"]
    assert "archive/plans/2026-11-16-M1-y.md" not in " ".join(cmds["commit"])
    assert "gitignore 대상이라 추적할 수 없어" in out and "archive/plans/2026-11-16-M1-y.md" in out
    run_printed(root, cmds["add"])  # ignored 경로가 없으니 add 가 실패하지 않는다
    run_printed(root, cmds["commit"])


def test_untracked_plan_moved_by_plain_move_is_added(tmp_path, capsys):
    root, args = make_repo(tmp_path)
    (root / "plans" / "2026-11-16-M1-y.md").write_text("# plan y\n", encoding="utf-8")  # 추적 안 된 계획서
    args = [*args[:-1], "plans/2026-11-16-M1-y.md"]
    assert close_milestone.main(args) == 0
    cmds = printed_commands(capsys.readouterr().out)
    assert cmds["add"] == ["git", "add", "--", "ROADMAP.md", "archive/plans/2026-11-16-M1-y.md",
                           "archive/reports/2026-11-16-M1-x.md"]
    assert "plans/2026-11-16-M1-y.md" not in cmds["add"]


def add_branch_deliverable(root: Path) -> None:
    d = root / ".harness" / "fanout"
    d.mkdir(parents=True, exist_ok=True)
    (d / "branch.json").write_text(json.dumps({
        "main_work_id": "W1", "main_root": str(root.parent / "main"), "milestone_id": "M1", "branch_id": "b1",
        "title": "t", "dod": "d", "owns": ["a.py"], "base_branch": "master"}), encoding="utf-8")


def tree_bytes(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for sub in ("plans", "archive/plans") if (root / sub).exists()
            for p in (root / sub).rglob("*") if p.is_file()} | {"ROADMAP.md": (root / "ROADMAP.md").read_bytes()}


AGREED = "다 됐네, 마감하고 합치자"


def test_branch_close_skips_roadmap(tmp_path, capsys):
    root, args = make_repo(tmp_path)
    add_branch_deliverable(root)
    before = tree_bytes(root)
    assert close_milestone.main([*args, "--branch", "--agreed", AGREED]) == 0
    assert tree_bytes(root) == before  # ROADMAP.md·plans/ 바이트 그대로, 계획서 이동 없음
    ledger = (root / ".harness" / "execution-ledger.jsonl").read_text(encoding="utf-8")
    assert '"task_completed"' in ledger
    out = capsys.readouterr().out
    assert "fanout.py" in out and " ready " in out and "--note" in out and "--root" in out
    assert "git commit" not in out
    assert "push" not in out  # 갈래 닫기는 push 를 안내하지 않는다(메인이 합친다)


def test_branch_close_requires_agreed(tmp_path, capfd):
    """갈래 닫기는 사용자 합의 원문 없이는 거부된다(M33 갈래-5) — 아무것도 쓰지 않는다."""
    root, args = make_repo(tmp_path)
    add_branch_deliverable(root)
    note = root / "archive" / "reports" / "2026-11-16-M1-x.md"
    note_before = note.read_bytes()
    for extra in ([], ["--agreed", ""], ["--agreed", "   "]):
        assert close_milestone.main([*args, "--branch", *extra]) == 2, extra
        out = capfd.readouterr()
        assert "합의" in out.err, extra
        assert "push" not in out.out + out.err, extra
        assert not (root / ".harness" / "execution-ledger.jsonl").exists()
        assert note.read_bytes() == note_before


def test_branch_close_writes_agreed_line(tmp_path, capsys):
    """받은 원문이 노트 §1 끝에 `합의: <원문>` 줄로 남는다 — 다시 돌려도 한 줄뿐이다."""
    root, args = make_repo(tmp_path)
    add_branch_deliverable(root)
    note = root / "archive" / "reports" / "2026-11-16-M1-x.md"
    assert close_milestone.main([*args, "--branch", "--agreed", AGREED]) == 0
    lines = note.read_text(encoding="utf-8").splitlines()
    assert lines.count(f"합의: {AGREED}") == 1
    sec1 = lines[:next(i for i, ln in enumerate(lines) if ln.startswith("## 2."))]
    while sec1 and not sec1[-1].strip():
        sec1.pop()
    assert sec1[-2:] == ["됐다.", f"합의: {AGREED}"]  # §1 의 마지막 줄
    assert '"task_completed"' in (root / ".harness" / "execution-ledger.jsonl").read_text(encoding="utf-8")
    capsys.readouterr()
    assert close_milestone.main([*args, "--branch", "--agreed", AGREED]) == 0
    assert note.read_text(encoding="utf-8").splitlines().count(f"합의: {AGREED}") == 1


def test_single_close_needs_no_agreed(tmp_path, capsys):
    """실패 탐침: 단일 milestone(--branch 없음)은 --agreed 없이 닫히고 노트에 합의 줄을 쓰지 않는다."""
    root, args = make_repo(tmp_path)
    assert close_milestone.main(args) == 0
    assert "합의:" not in (root / "archive" / "reports" / "2026-11-16-M1-x.md").read_text(encoding="utf-8")


def test_branch_flag_refused_outside_fanout_worktree(tmp_path, capsys):
    root, args = make_repo(tmp_path)
    assert close_milestone.main([*args, "--branch"]) != 0
    assert not (root / ".harness" / "execution-ledger.jsonl").exists()
    assert 'id="M1" status="active"' in (root / "ROADMAP.md").read_text(encoding="utf-8")


def test_full_close_refused_inside_fanout_worktree(tmp_path, capsys):
    root, args = make_repo(tmp_path)
    add_branch_deliverable(root)
    assert close_milestone.main(args) != 0
    assert not (root / ".harness" / "execution-ledger.jsonl").exists()
    assert 'id="M1" status="active"' in (root / "ROADMAP.md").read_text(encoding="utf-8")
    assert (root / "plans" / "2026-11-16-M1-x.md").exists()


def test_pending_milestone_needs_force_roadmap(tmp_path, capsys):
    """계획 승인 없이 pending 으로 남은 milestone — 기본은 거부, --force-roadmap 이면 닫는다(2026-11-19 M27)."""
    root, args = make_repo(tmp_path)
    text = (root / "ROADMAP.md").read_text(encoding="utf-8")
    (root / "ROADMAP.md").write_text(text.replace('status="active"', 'status="pending"'), encoding="utf-8")
    git(root, "commit", "-qam", "pending")
    note = root / "archive" / "reports" / "2026-11-16-M1-x.md"
    report_evidence.main(["--root", str(root), "--base", "HEAD", "--write", str(note)])
    assert close_milestone.main(args) == 1
    assert "roadmap complete" in capsys.readouterr().out
    assert 'status="pending"' in (root / "ROADMAP.md").read_text(encoding="utf-8")
    assert close_milestone.main(args + ["--force-roadmap"]) == 0
    assert 'id="M1" status="completed"' in (root / "ROADMAP.md").read_text(encoding="utf-8")


def test_empty_tmp_preserves_all_including_link_targets(tmp_path):
    """milestone 마감 = tmp 비우기(2026-11-22 사용자 「tmp 는 임시 장소」). 정션·링크는 링크만 떼고 대상은 남긴다,
    최근 2시간 안 것(다른 세션이 쓰는 중일 수 있음)·git 추적 파일은 남긴다."""
    import os
    import time
    root = tmp_path / "repo"
    (root / "tmp" / "M1-old").mkdir(parents=True)
    (root / "tmp" / "M1-old" / "big.bin").write_bytes(b"x" * 2048)
    (root / "tmp" / "fresh").mkdir()
    (root / "tmp" / "fresh" / "a.txt").write_text("now", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("target", encoding="utf-8")
    link = root / "tmp" / "M1-old" / "node_modules"
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], check=True, capture_output=True)
    else:
        os.symlink(outside, link)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "tmp" / "tracked.md").write_text("t", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "-f", "tmp/tracked.md"], check=True)
    old = time.time() - 3 * 3600
    for p in (root / "tmp" / "M1-old", root / "tmp" / "M1-old" / "big.bin", root / "tmp" / "tracked.md"):
        os.utime(p, (old, old))
    line = close_milestone.empty_tmp(root)
    assert link.exists() and (root / "tmp" / "M1-old" / "big.bin").exists()
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "target"
    assert (root / "tmp" / "fresh" / "a.txt").exists()
    assert (root / "tmp" / "tracked.md").exists()
    assert "오래된 항목 1개" in line and "보존 3개" in line


def test_empty_tmp_reports_without_removing_old_directory_or_link(tmp_path):
    import os
    import time
    root = tmp_path / "repo"
    old = root / "tmp" / "old"
    old.mkdir(parents=True)
    (old / "data.txt").write_text("keep", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    link = root / "tmp" / "link"
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], check=True, capture_output=True)
    else:
        os.symlink(outside, link)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    past = time.time() - 4 * 3600
    os.utime(old / "data.txt", (past, past))
    os.utime(old, (past, past))
    line = close_milestone.empty_tmp(root, now=time.time() + 4 * 3600)
    assert line == "tmp 확인 — 오래된 항목 2개 · 보존 2개 (자동 삭제 안 함)"
    assert (old / "data.txt").read_text(encoding="utf-8") == "keep"
    assert link.exists()


def test_refuses_msys_mangled_summary(tmp_path, capfd):
    # 2026-11-23 example-site m214-lean-storage — Git Bash 가 "/sites" 를 C:/Program Files/Git/sites 로 바꿨다
    rc = close_milestone.main(["--root", str(tmp_path), "--report", "r.md", "--task-id", "t", "--milestone", "M1",
                               "--summary", "C:/Program Files/Git/sites 정리"])
    assert rc == 2
    assert "MSYS" in capfd.readouterr().err


def test_unresolvable_pointer_of_other_milestone_does_not_stop_close(tmp_path, capfd):
    # 보류된 다른 milestone 의 끊긴 포인터(판정 불가)는 마감을 멈추지 않고 경고로만 보인다 (adofai M14 마찰)
    root, args = make_repo(tmp_path)
    rm = root / "ROADMAP.md"
    rm.write_text(rm.read_text(encoding="utf-8") + "\n- Plan: plans/gone-elsewhere.md\n", encoding="utf-8")
    assert close_milestone.main(args) == 0
    out = capfd.readouterr()
    assert "판정 불가" in out.out
    assert "경고" in out.out
    assert 'id="M1" status="completed"' in rm.read_text(encoding="utf-8")


def test_repair_crash_still_stops_close(tmp_path):
    ok = close_milestone.repair_ok(1, "Traceback...", "Traceback (most recent call last):\nboom")
    assert ok is False
    assert close_milestone.repair_ok(1, "판정 불가 1건 — 아카이브 사본이 없다\n- ROADMAP.md: plans/g.md", "") is True
    assert close_milestone.repair_ok(0, "", "") is True
