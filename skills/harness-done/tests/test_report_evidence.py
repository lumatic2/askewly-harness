"""report_evidence.py(§3 자동 블록 생성)와 report_close.py(블록 HEAD 대조)가 함께 도는지 본다."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PROMOTED = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROMOTED / "harness-done" / "bin"))
sys.path.insert(0, str(PROMOTED / "harness-run" / "scripts"))

import report_close  # noqa: E402
import report_evidence  # noqa: E402

NOTE = """# 완료

## 1. 결과
됐다.

## 2. 이슈와 해결
없음.

## 3. 증거
- 한 것: 내부 스크립트를 고쳤다
- 못 한 것: 없음
- 확인 방법: python a.py
"""

PLAN = """# 계획

- [x] **step-1 — 첫째**
  - Artifact: a.py
  - Files: `a.py`, `tests/test_a.py::test_x`
- [x] **step-2 — 둘째**
  - Files: missing.py · docs/b.md
- [ ] **step-3 — 아직**
  - Files: `later.py`
"""


def git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        check=True, capture_output=True, text=True,
    ).stdout


def commit(root: Path, name: str, body: str = "x") -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    git(root, "add", name)
    git(root, "commit", "-qm", name)


def make_repo(tmp_path: Path) -> tuple[Path, str]:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    (root / ".gitignore").write_text(".harness/\n", encoding="utf-8")
    commit(root, ".gitignore", ".harness/\n")
    base = git(root, "rev-parse", "HEAD").strip()
    commit(root, "a.py")
    commit(root, "tests/test_a.py")
    commit(root, "changesets/20261116-x/README.md")
    return root, base


def test_block_states_head_range_count_and_tracking(tmp_path):
    root, base = make_repo(tmp_path)
    (root / "plan.md").write_text(PLAN, encoding="utf-8")
    git(root, "add", "plan.md")
    git(root, "commit", "-qm", "plan")
    block, warnings = report_evidence.build(root, base, root / "plan.md", ["changesets/20261116-x"], None)
    head = git(root, "rev-parse", "HEAD").strip()
    assert f"- 기준 HEAD: `{head[:9]}`" in block
    assert "커밋 4개" in block
    assert "트리: 깨끗" in block
    assert "changeset" not in block  # M33 step-3: changeset 추적 검사 없음
    # 완료 step 2개, Files 4개(a.py · tests/test_a.py · missing.py · docs/b.md), 미완 step 은 안 본다
    assert "완료 step 2개의 Files 4개 중 git 추적 2개" in block
    assert "이 레포에 없음 2개" in block and "`missing.py`" in block and "later.py" not in block
    assert warnings == []  # 없는 파일은 교차 레포일 수 있어 안내만 한다

    (root / "docs").mkdir()
    (root / "docs" / "b.md").write_text("b", encoding="utf-8")
    block, warnings = report_evidence.build(root, base, root / "plan.md", [], None)
    assert "있는데 추적 안 됨 1개 — `docs/b.md`" in block
    assert "미커밋 변경" in warnings and "산출물 추적" in warnings


def test_dirty_tree_is_warned(tmp_path):
    root, base = make_repo(tmp_path)
    commit(root, "late.py")
    (root / "a.py").write_text("changed", encoding="utf-8")
    block, warnings = report_evidence.build(root, base, None, [], None)
    assert "미커밋 1개 (`a.py`)" in block
    assert warnings == ["미커밋 변경"]


def test_block_has_no_suite_line(tmp_path):
    """M33 step-1: 스위트 기록은 닫기 요건이 아니다 — 기록이 없어도 블록에 스위트 줄·경고가 없다."""
    root, base = make_repo(tmp_path)
    assert not (root / ".harness" / "suite-gate.json").exists()
    block, warnings = report_evidence.build(root, base, None, [], None)
    assert "스위트 기록" not in block
    assert "스위트" not in block
    assert warnings == []
    assert report_evidence.main(["--root", str(root), "--base", base]) == 0
    lines = block.splitlines()
    assert len(lines) == 4  # 시작 표식 · 기준 HEAD · 트리 · 끝 표식
    assert lines[2] == "- 트리: 깨끗 (노트 파일 제외)"


def test_write_inserts_then_replaces_block_and_ignores_note_itself(tmp_path):
    root, base = make_repo(tmp_path)
    note = root / "note.md"
    note.write_text(NOTE, encoding="utf-8")
    assert report_evidence.main(["--root", str(root), "--base", base, "--write", str(note)]) == 0
    first = note.read_text(encoding="utf-8")
    assert first.index("## 3. 증거") < first.index(report_evidence.START) < first.index("- 한 것:")
    assert "트리: 깨끗" in first  # 아직 커밋 안 된 노트 자신은 미커밋으로 세지 않는다

    commit(root, "late.py")
    assert report_evidence.main(["--root", str(root), "--base", base, "--write", str(note)]) == 0
    second = note.read_text(encoding="utf-8")
    assert second.count(report_evidence.START) == 1
    assert "커밋 4개" in second and "커밋 3개" not in second


def test_close_refuses_missing_then_stale_block_and_accepts_fresh(tmp_path, capsys):
    root, base = make_repo(tmp_path)
    note = root / "note.md"
    note.write_text(NOTE, encoding="utf-8")
    args = [str(note), "--task-id", "T1", "--root", str(root)]

    assert report_close.main(args) == 1
    assert "자동 증거 블록이 없다" in capsys.readouterr().err

    report_evidence.main(["--root", str(root), "--base", base, "--write", str(note)])
    commit(root, "late.py")
    capsys.readouterr()
    assert report_close.main(args) == 1
    assert "다른 커밋 기준" in capsys.readouterr().err

    report_evidence.main(["--root", str(root), "--base", base, "--write", str(note)])
    assert report_close.main(args) == 0


def test_unknown_base_is_usage_error(tmp_path):
    root, _ = make_repo(tmp_path)
    assert report_evidence.main(["--root", str(root), "--base", "nope123"]) == 2


def make_repo_harness_visible(tmp_path: Path) -> tuple[Path, str]:
    """`.harness/` 가 gitignore 되지 않은 레포 — 하네스 상태 파일이 미추적으로 보이는 실제 사례."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    commit(root, "README.md")
    base = git(root, "rev-parse", "HEAD").strip()
    commit(root, "a.py")
    return root, base


def test_note_in_untracked_new_folder_is_not_counted_as_dirty(tmp_path):
    # `git status --porcelain` 은 추적 안 된 새 폴더를 `archive/` 한 줄로 접는다 — 노트 자신이 빠지지 않던 사례
    root, base = make_repo(tmp_path)
    note = root / "archive" / "reports" / "n.md"
    note.parent.mkdir(parents=True)
    note.write_text(NOTE, encoding="utf-8")
    assert report_evidence.main(["--root", str(root), "--base", base, "--write", str(note)]) == 0
    assert "트리: 깨끗" in note.read_text(encoding="utf-8")

    # 같은 새 폴더에 노트 말고 진짜 미커밋 파일이 있으면 그 파일만 센다
    (root / "archive" / "reports" / "other.md").write_text("o", encoding="utf-8")
    block, warnings = report_evidence.build(root, base, None, [], note)
    assert "미커밋 1개 (`archive/reports/other.md`)" in block
    assert "미커밋 변경" in warnings


def test_harness_state_paths_are_not_dirty_but_real_changes_still_are(tmp_path):
    root, base = make_repo_harness_visible(tmp_path)
    (root / ".harness").mkdir(exist_ok=True)
    (root / ".harness" / "work.json").write_text("{}", encoding="utf-8")
    (root / ".harness" / "handoff").mkdir()
    (root / ".harness" / "handoff" / "h.md").write_text("h", encoding="utf-8")
    block, warnings = report_evidence.build(root, base, None, [], None)
    assert "트리: 깨끗" in block
    assert "미커밋 변경" not in warnings
    assert report_evidence.main(["--root", str(root), "--base", base]) == 0

    (root / "a.py").write_text("changed", encoding="utf-8")
    block, warnings = report_evidence.build(root, base, None, [], None)
    assert "미커밋 1개 (`a.py`)" in block and ".harness" not in block
    assert "미커밋 변경" in warnings
    assert report_evidence.main(["--root", str(root), "--base", base]) == 1


def test_gitignored_files_entries_are_info_only_real_untracked_still_warns(tmp_path, capsys):
    root, base = make_repo(tmp_path)
    commit(root, ".gitignore", ".harness/\nCLAUDE.local.md\ntmp/\n")
    (root / "CLAUDE.local.md").write_text("x", encoding="utf-8")
    (root / "tmp" / "m1").mkdir(parents=True)
    (root / "tmp" / "m1" / "index.html").write_text("x", encoding="utf-8")
    plan = root / "plan.md"
    plan.write_text("# 계획\n\n- [x] **step-1 — 첫째**\n"
                    "  - Files: `a.py`, `CLAUDE.local.md`, `tmp/m1/index.html`\n", encoding="utf-8")
    commit(root, "plan.md", plan.read_text(encoding="utf-8"))
    block, warnings = report_evidence.build(root, base, plan, [], None)
    assert "Files 3개 중 git 추적 1개" in block
    assert "gitignore 대상 2개" in block and "`CLAUDE.local.md`" in block
    assert "있는데 추적 안 됨" not in block
    assert "산출물 추적" not in warnings
    assert report_evidence.main(["--root", str(root), "--base", base, "--plan", str(plan)]) == 0

    # 진짜 미추적 산출물은 그대로 경고 + exit 1
    plan.write_text(plan.read_text(encoding="utf-8").rstrip("\n") + ", `docs/b.md`\n", encoding="utf-8")
    commit(root, "plan.md", plan.read_text(encoding="utf-8"))
    (root / "docs").mkdir()
    (root / "docs" / "b.md").write_text("b", encoding="utf-8")
    capsys.readouterr()
    assert report_evidence.main(["--root", str(root), "--base", base, "--plan", str(plan)]) == 1
    out = capsys.readouterr()
    assert "있는데 추적 안 됨 1개 — `docs/b.md`" in out.out
    assert "gitignore 대상 2개" in out.out
    assert "산출물 추적" in out.err


# M33 step-3: changeset 추적 검사는 없다 — 경로가 없든 추적 안 되든 경고·exit 1 이 없고 블록에 줄도 없다.
# (구 마찰 122 test_local_records_marker_turns_untracked_changeset_into_info 는 검사 자체가 사라져 이 테스트로 대체)
def test_no_changeset_check(tmp_path, capsys):
    root, base = make_repo(tmp_path)
    (root / ".gitignore").write_text(".harness/\n/changesets-local/\n", encoding="utf-8")
    cs = root / "changesets-local" / "x.md"
    cs.parent.mkdir()
    cs.write_text("x", encoding="utf-8")
    commit(root, ".gitignore", ".harness/\n/changesets-local/\n")
    for paths in (["changesets/없는-경로"], ["changesets-local/x.md"], ["changesets/20261116-x"]):
        block, warnings = report_evidence.build(root, base, None, paths, None)
        assert warnings == [], paths
        assert "changeset" not in block, paths
        args = ["--root", str(root), "--base", base] + [a for p in paths for a in ("--changeset", p)]
        assert report_evidence.main(args) == 0, paths
    capsys.readouterr()
    assert report_evidence.main(["--root", str(root), "--base", base, "--changeset", "changesets/없는-경로"]) == 0
    assert "경고" not in capsys.readouterr().err

def test_sibling_tracked_file(tmp_path):
    project, sibling = tmp_path / "project", tmp_path / "docs"
    for path in (project, sibling):
        path.mkdir()
        git(path, "init")
    (sibling / "note.md").write_text("tracked")
    (sibling / "other.md").write_text("untracked")
    git(sibling, "add", "note.md")
    assert report_evidence.tracked(project, "../docs/note.md")
    assert not report_evidence.tracked(project, "../docs/other.md")
