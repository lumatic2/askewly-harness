"""claude_md_check 회귀 — 삭제·이동된 경로를 CLAUDE.md 백틱 경로와 대조한다."""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import claude_md_check as cmc  # noqa: E402


def g(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                   check=True, capture_output=True)


def make(tmp_path: Path) -> Path:
    root = tmp_path / "r"
    (root / "scripts").mkdir(parents=True)
    (root / "CLAUDE.md").write_text("실행은 `scripts/run.py`, 설정은 `docs/setup.md`, 단어 `ruff`.\n", encoding="utf-8")
    (root / "scripts" / "run.py").write_text("x = 1\n", encoding="utf-8")
    (root / "scripts" / "other.py").write_text("y = 1\n", encoding="utf-8")
    (root / "HANDOFF.md").write_text("# h\n", encoding="utf-8")
    g(root, "init", "-q")
    g(root, "add", "-A")
    g(root, "commit", "-qm", "base")
    return root


def test_nothing_touched(tmp_path):
    root = make(tmp_path)
    g(root, "rm", "-q", "scripts/other.py")
    g(root, "commit", "-qm", "rm other")
    out = cmc.check(root)
    assert out[0].startswith("CLAUDE.md 점검: 닿는 것 없음 (삭제·이동 1건")


def test_deleted_and_moved_paths_are_reported(tmp_path):
    root = make(tmp_path)
    (root / "tools").mkdir()
    g(root, "mv", "scripts/run.py", "tools/run.py")
    g(root, "commit", "-qm", "mv")
    out = "\n".join(cmc.check(root))
    assert "`scripts/run.py`" in out and "tools/run.py 로 옮겨졌다" in out
    g(root, "rm", "-q", "tools/run.py")
    g(root, "commit", "-qm", "rm")
    assert "삭제됐다" in "\n".join(cmc.check(root))


def test_new_files_line_and_no_history(tmp_path):
    root = make(tmp_path)
    (root / "scripts" / "new_tool.py").write_text("z = 1\n", encoding="utf-8")
    g(root, "add", "-A")
    g(root, "commit", "-qm", "add")
    assert "새 파일 1개(스크립트 1개)" in "\n".join(cmc.check(root))
    bare = tmp_path / "b"
    bare.mkdir()
    (bare / "CLAUDE.md").write_text("x\n", encoding="utf-8")
    assert "기준 커밋 없음" in cmc.check(bare)[0]


def test_bare_filename_does_not_match_nested_files():
    assert not cmc.touches("SKILL.md", "deprecated/book/SKILL.md")
    assert cmc.touches("SKILL.md", "SKILL.md")
    assert cmc.touches("scripts/run.py", "a/scripts/run.py") and cmc.touches("docs", "docs/x.md") is False


def pointing_at_folders(tmp_path: Path) -> Path:
    root = make(tmp_path)
    (root / "docs" / "map").mkdir(parents=True)
    (root / ".ci").mkdir()
    for name in ("docs/map/a.md", "docs/map/b.md", ".ci/run.yml"):
        (root / name).write_text("x\n", encoding="utf-8")
    (root / "CLAUDE.md").write_text("지도는 `docs/map/`, 자동 검사는 `./.ci/run.yml`.\n", encoding="utf-8")
    g(root, "add", "-A")
    g(root, "commit", "-qm", "folders")
    (root / "HANDOFF.md").write_text("# h2\n", encoding="utf-8")
    g(root, "commit", "-qam", "handoff")
    return root


def test_folder_pointer_is_alive_while_the_folder_remains(tmp_path):
    root = pointing_at_folders(tmp_path)
    g(root, "rm", "-q", "docs/map/a.md")
    g(root, "commit", "-qm", "rm a")
    assert "닿는 것 없음 (삭제·이동 1건" in cmc.check(root)[0]


def test_removed_folder_is_one_line(tmp_path):
    root = pointing_at_folders(tmp_path)
    g(root, "rm", "-q", "-r", "docs/map")
    g(root, "commit", "-qm", "rm folder")
    assert cmc.check(root) == ["CLAUDE.md 점검: `docs/map` 가 가리키는 docs/map/a.md 가 삭제됐다 (외 1개)"]


def test_pointer_into_a_dot_folder_is_seen(tmp_path):
    root = pointing_at_folders(tmp_path)
    g(root, "rm", "-q", ".ci/run.yml")
    g(root, "commit", "-qm", "rm ci")
    assert cmc.check(root) == ["CLAUDE.md 점검: `.ci/run.yml` 가 가리키는 .ci/run.yml 가 삭제됐다"]


def test_deleted_copy_does_not_kill_the_pointer_but_a_move_does(tmp_path):
    root = make(tmp_path)
    for name in ("docs/guide/a.md", "site/guide/a.md", "plans/x.md"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(f"{name}\n" * 5, encoding="utf-8")
    (root / "CLAUDE.md").write_text("안내는 `guide/a.md`, 계획은 `plans/x.md`.\n", encoding="utf-8")
    g(root, "add", "-A")
    g(root, "commit", "-qm", "files")
    (root / "HANDOFF.md").write_text("# h2\n", encoding="utf-8")
    g(root, "commit", "-qam", "handoff")
    g(root, "rm", "-q", "site/guide/a.md")
    (root / "archive" / "plans").mkdir(parents=True)
    g(root, "mv", "plans/x.md", "archive/plans/x.md")
    g(root, "commit", "-qm", "rm copy, move plan")
    assert cmc.check(root) == ["CLAUDE.md 점검: `plans/x.md` 가 가리키는 plans/x.md 가 archive/plans/x.md 로 옮겨졌다"]
