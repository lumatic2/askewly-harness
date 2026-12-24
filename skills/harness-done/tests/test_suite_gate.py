"""suite_gate.py — 레포 검사 명령을 돌려 exit code·걸린 시간만 내는 단순 실행기(M33). 기록 파일은 쓰지 않는다."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

PROMOTED = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROMOTED / "harness-done" / "bin"))

import suite_gate  # noqa: E402

SCRIPT = PROMOTED / "harness-done" / "bin" / "suite_gate.py"
PASS = f'"{sys.executable}" -c "raise SystemExit(0)"'
FAIL = f'"{sys.executable}" -c "raise SystemExit(3)"'


def make_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.txt").write_text("a", encoding="utf-8")
    return root


def run_cli(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), "--root", str(root), *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def test_runs_command_and_reports_exit(tmp_path):
    root = make_repo(tmp_path)
    proc = run_cli(root, "--command", f'"{sys.executable}" -c "import sys; sys.exit(3)"')
    assert proc.returncode == 3, proc.stdout + proc.stderr
    assert "exit 3" in proc.stdout
    assert not (root / ".harness" / "suite-gate.json").exists()
    assert not (root / ".harness").exists()


def test_passing_command_exits_zero_with_elapsed(tmp_path, capsys):
    root = make_repo(tmp_path)
    assert suite_gate.main(["--root", str(root), "--command", PASS]) == 0
    out = capsys.readouterr().out
    assert "suite-gate: pass" in out and "exit 0" in out and "초" in out
    assert not (root / ".harness").exists()


def test_failing_command_never_exits_zero(tmp_path, capsys):
    """Failure probe: 실패하는 명령이 exit 0 이면 안 된다."""
    root = make_repo(tmp_path)
    assert suite_gate.main(["--root", str(root), "--command", FAIL]) == 3
    assert "suite-gate: fail" in capsys.readouterr().out


def test_check_flag_removed(tmp_path):
    root = make_repo(tmp_path)
    assert run_cli(root, "--check").returncode == 2


@pytest.mark.parametrize("flag", [["--strict-clean"], ["--base", "abc"], ["--head", "abc"], ["--waive", "사유"]])
def test_other_removed_flags_are_usage_errors(tmp_path, flag):
    root = make_repo(tmp_path)
    assert run_cli(root, "--command", PASS, *flag).returncode == 2


def test_record_machinery_is_gone():
    for name in ("RECORD", "RECORD_ONLY_PATHS", "record_scope", "record_covers", "known_failures_cover",
                 "base_covers", "write_record", "tree_fingerprint", "load_known_failures"):
        assert not hasattr(suite_gate, name), name


def test_timeout_fails(tmp_path, capsys):
    root = make_repo(tmp_path)
    slow = f'"{sys.executable}" -c "import time; time.sleep(60)"'
    assert suite_gate.main(["--root", str(root), "--command", slow, "--timeout", "1"]) == 1
    assert "시간 초과(1초)" in capsys.readouterr().out


def test_no_tests_detected_is_none_exit_zero(tmp_path, capsys):
    root = make_repo(tmp_path)
    assert suite_gate.main(["--root", str(root)]) == 0
    assert "suite-gate: none" in capsys.readouterr().out


def test_pytest_collecting_nothing_is_none_not_fail(tmp_path, capsys):
    root = make_repo(tmp_path)
    (root / "tests").mkdir()
    code = suite_gate.main(["--root", str(root), "--command", f'"{sys.executable}" -m pytest -q -p no:cacheprovider tests'])
    assert code == 0
    assert "suite-gate: none" in capsys.readouterr().out


def test_detection(tmp_path):
    assert suite_gate.detect_commands(tmp_path) == []

    (tmp_path / "package.json").write_text(
        '{"scripts": {"test": "echo \\"Error: no test specified\\" && exit 1"}}', encoding="utf-8")
    assert suite_gate.detect_commands(tmp_path) == []

    (tmp_path / "package.json").write_text('{"scripts": {"test": "vitest run"}}', encoding="utf-8")
    assert suite_gate.detect_commands(tmp_path) == ["npm test"]

    (tmp_path / "pyproject.toml").write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    commands = suite_gate.detect_commands(tmp_path)
    assert len(commands) == 2
    assert "-m pytest -q" in commands[0]
    assert commands[1] == "npm test"


def test_pyproject_without_pytest_section_is_not_detected(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    assert suite_gate.detect_commands(tmp_path) == []


def test_failure_prints_tail_80(tmp_path, capsys):
    root = make_repo(tmp_path)
    noisy = f'"{sys.executable}" -c "[print(\'line\' + str(i)) for i in range(200)]; raise SystemExit(3)"'
    assert suite_gate.main(["--root", str(root), "--command", noisy]) == 3
    out = capsys.readouterr().out
    assert "line199" in out and "line120" in out
    assert "line119" not in out  # 끝 80줄만


def test_default_timeout_is_3600_and_env_overrides(monkeypatch):
    assert suite_gate.DEFAULT_TIMEOUT == 3600
    monkeypatch.setenv("SUITE_GATE_TIMEOUT", "77")
    assert suite_gate.default_timeout() == 77


def test_multiple_detected_commands_stop_at_first_failure(tmp_path, monkeypatch, capsys):
    root = make_repo(tmp_path)
    monkeypatch.setattr(suite_gate, "detect_commands", lambda root: [FAIL, f'"{sys.executable}" -c "print(\'second-marker\')"'])
    assert suite_gate.main(["--root", str(root)]) == 3
    assert "second-marker" not in capsys.readouterr().out


def test_nonpositive_timeout_is_usage_error(tmp_path):
    root = make_repo(tmp_path)
    assert suite_gate.main(["--root", str(root), "--command", PASS, "--timeout", "0"]) == 2
    assert suite_gate.main(["--root", str(root), "--command", PASS, "--timeout", "-1"]) == 2


def test_shell_bash_runs_subshell_compound(tmp_path, capsys):
    root = make_repo(tmp_path)
    (root / "one").mkdir()
    (root / "two").mkdir()
    command = "(cd one && true) && (cd two && echo two-ran)"
    assert suite_gate.main(["--root", str(root), "--command", command, "--shell", "bash", "--stream"]) == 0
    assert "two-ran" in capsys.readouterr().out


def test_shell_bash_missing_is_usage_error(tmp_path, monkeypatch, capsys):
    root = make_repo(tmp_path)
    monkeypatch.setattr(suite_gate.shutil, "which", lambda name: None)
    assert suite_gate.main(["--root", str(root), "--command", PASS, "--shell", "bash"]) == 2
    assert "bash" in capsys.readouterr().err


def test_shell_bash_timeout_kills_tree(tmp_path):
    root = make_repo(tmp_path)
    began = time.monotonic()
    assert suite_gate.main(["--root", str(root), "--command", "sleep 60 && true", "--shell", "bash", "--timeout", "1"]) == 1
    assert time.monotonic() - began < 30


def _echo_cmd(code: int) -> str:
    return f'"{sys.executable}" -c "print(\'hello-\' + \'stream-line\'); raise SystemExit({code})"'


def test_stream_echoes_output(tmp_path, capsys):
    root = make_repo(tmp_path)
    assert suite_gate.main(["--root", str(root), "--command", _echo_cmd(0), "--stream"]) == 0
    assert "hello-stream-line" in capsys.readouterr().out


def test_without_stream_success_hides_command_output(tmp_path, capsys):
    root = make_repo(tmp_path)
    assert suite_gate.main(["--root", str(root), "--command", _echo_cmd(0)]) == 0
    assert "hello-stream-line" not in capsys.readouterr().out


def test_stream_is_line_by_line_live(tmp_path):
    """끝난 뒤 한꺼번에가 아니다 — 첫 줄이 명령이 끝나기 전에 도착한다."""
    root = make_repo(tmp_path)
    cmd = f'"{sys.executable}" -c "import time; print(\'first-line\', flush=True); time.sleep(6); print(\'last\')"'
    proc = subprocess.Popen([sys.executable, str(SCRIPT), "--root", str(root), "--command", cmd, "--stream"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    t0 = time.monotonic()
    seen = None
    for line in proc.stdout:
        if "first-line" in line:
            seen = time.monotonic() - t0
            break
    proc.communicate(timeout=60)
    assert seen is not None and seen < 5, seen


def test_stream_survives_non_utf8_output(tmp_path):
    root = make_repo(tmp_path)
    cmd = f'"{sys.executable}" -c "import sys; sys.stdout.buffer.write(bytes([0xb0,0xa1,0xff,10]))"'
    assert suite_gate.main(["--root", str(root), "--command", cmd, "--stream"]) == 0


def test_stream_timeout_fails(tmp_path):
    root = make_repo(tmp_path)
    cmd = f'"{sys.executable}" -c "import time; print(\'x\', flush=True); time.sleep(30)"'
    assert suite_gate.main(["--root", str(root), "--command", cmd, "--stream", "--timeout", "2"]) == 1
