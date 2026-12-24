import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).with_name("reverify_steps.py")


def run(plan, root):
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(plan), "--root", str(root)],
        capture_output=True, text=True, encoding="utf-8",
    )


def make_root(tmp_path, plan_text):
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "test_a.py").write_text(
        "def test_ok():\n    assert True\n\ndef test_ok2():\n    assert 1 + 1 == 2\n\n"
        "def test_bad():\n    assert False\n",
        encoding="utf-8",
    )
    plan = tmp_path / "plan.md"
    plan.write_text(plan_text, encoding="utf-8")
    return plan


def test_reruns_every_leaf_verify(tmp_path):
    plan = make_root(tmp_path, (
        "- [ ] **step-1 — 하나**\n"
        "  - Verify: t/test_a.py::test_ok — 설명 · test_a.py::test_ok2 — 경로 없는 두 번째\n"
        "- [ ] **step-2 — 둘**\n"
        "  - Verify: t/test_a.py::test_bad — 실패해야 함\n"
        "- [ ] **step-3 — 셋**\n"
        "  - Verify: 테스트 없음 — 문서 · `python -c \"import sys; sys.exit(0)\"`\n"
    ))
    r = run(plan, tmp_path)
    assert r.returncode == 0
    assert "재확인: 통과 2/3 · 실패 step-2" in r.stdout.splitlines()


def test_skips_no_test_leaf_without_command(tmp_path):
    plan = make_root(tmp_path, (
        "- [ ] **step-1 — 하나**\n"
        "  - Verify: t/test_a.py::test_ok — 설명\n"
        "- [ ] **step-2 — 둘**\n"
        "  - Verify: 테스트 없음 — 기록만, 명령 없음\n"
    ))
    r = run(plan, tmp_path)
    assert r.returncode == 0
    assert "재확인: 통과 1/1 · 실패 없음 · 건너뜀 1 (step-2)" in r.stdout.splitlines()


def test_missing_test_file_counts_as_failure(tmp_path):
    plan = make_root(tmp_path, (
        "- [ ] **step-1 — 하나**\n"
        "  - Verify: t/test_nope.py::test_ok — 없는 파일\n"
    ))
    r = run(plan, tmp_path)
    assert r.returncode == 0
    assert "재확인: 통과 0/1 · 실패 step-1" in r.stdout.splitlines()


def test_rg_no_residue_counts_as_pass(tmp_path):
    plan = make_root(tmp_path, (
        "- [ ] **step-1 — 잔존 없음**\n"
        "  - Verify: 테스트 없음 — 기록 · `rg -n \"없는문자열xyz\" t` 잔존 0\n"
        "- [ ] **step-2 — 잔존 있음**\n"
        "  - Verify: 테스트 없음 — 기록 · `rg -n \"def test_ok\" t` 잔존 0\n"
    ))
    r = run(plan, tmp_path)
    assert "재확인: 통과 1/2 · 실패 step-2" in r.stdout.splitlines()


def test_self_call_is_not_run(tmp_path):
    plan = make_root(tmp_path, (
        "- [ ] **step-1 — 마지막**\n"
        "  - Verify: 테스트 없음 — 확인 · `python reverify_steps.py plan.md --root .` 「재확인: 통과」\n"
    ))
    r = run(plan, tmp_path)
    assert "재확인: 기계가 확인한 것 없음 · 건너뜀 1 (step-1)" in r.stdout.splitlines()


def test_count_condition_needs_check(tmp_path):
    plan = make_root(tmp_path, (
        "- [ ] **step-1 — 건수 조건**\n"
        "  - Verify: 테스트 없음 — 문서 · `python -c \"import sys; sys.exit(0)\"` 세 건 이상\n"
        "- [ ] **step-2 — 평범**\n"
        "  - Verify: 테스트 없음 — 문서 · `python -c \"import sys; sys.exit(0)\"` exit 0 · `python -c \"pass\"`\n"
    ))
    r = run(plan, tmp_path)
    assert "재확인: 통과 1/1 · 실패 없음 · 확인 필요 1 (step-1)" in r.stdout.splitlines()


def test_path_qualified_residue_needs_check(tmp_path):
    plan = make_root(tmp_path, (
        "- [ ] **step-1 — 경로 수식**\n"
        "  - Verify: 테스트 없음 — 문서 · `rg -n \"없는문자열xyz\" t` 이 t 아래 잔존 0\n"
    ))
    r = run(plan, tmp_path)
    assert "재확인: 기계가 확인한 것 없음 · 확인 필요 1 (step-1)" in r.stdout.splitlines()


def test_test_leaf_also_runs_commands(tmp_path):
    plan = make_root(tmp_path, (
        "- [ ] **step-1 — 테스트 통과 + 명령 실패**\n"
        "  - Verify: t/test_a.py::test_ok — 설명 · `python -c \"import sys; sys.exit(3)\"` exit 0\n"
        "- [ ] **step-2 — 둘 다 통과**\n"
        "  - Verify: t/test_a.py::test_ok — 설명 · `python -c \"import sys; sys.exit(0)\"` exit 0\n"
    ))
    r = run(plan, tmp_path)
    assert "재확인: 통과 1/2 · 실패 step-1" in r.stdout.splitlines()


def test_home_path_test_in_other_repo_runs(tmp_path):
    """`~/…` 로 적은 다른 레포 테스트도 돈다 — Git Bash 꼴로 넘겨 0건 수집 → 실패로 오판했다(2026-11-22 M35·M37)."""
    import os
    home = tmp_path / "home"
    other = home / "projects" / "other" / "t"
    other.mkdir(parents=True)
    (other / "test_x.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    root = tmp_path / "root"
    root.mkdir()
    plan = root / "plan.md"
    plan.write_text("- [ ] **step-1 — 교차**\n  - Verify: ~/projects/other/t/test_x.py::test_ok — 다른 레포\n",
                    encoding="utf-8")
    # macOS 는 사용자 site-packages(pytest 가 여기 있을 수 있다)가 HOME 아래라, HOME 을 바꾸면 pytest 를 못 찾는다 — 실제 위치를 고정한다
    import site
    env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), PYTHONUSERBASE=site.getuserbase())
    r = subprocess.run([sys.executable, str(SCRIPT), str(plan), "--root", str(root)],
                       capture_output=True, text=True, encoding="utf-8", env=env)
    assert "재확인: 통과 1/1" in r.stdout, r.stdout + r.stderr


def test_value_notation_is_not_run(tmp_path):
    # 2026-11-23 m169-web — Verify 문장 속 값 표기(`image/png`·`/en/`)를 명령으로 돌려 거짓 실패
    plan = make_root(tmp_path, (
        "- [ ] **step-9 — 값**\n"
        "  - Verify: t/test_a.py::test_ok · 응답이 `image/png` · 경로 `/en/`\n"
    ))
    r = run(plan, tmp_path)
    assert "재확인: 통과 1/1 · 실패 없음" in r.stdout.splitlines()


def test_expected_output_with_capitalized_word_is_not_run(tmp_path):
    # 2026-12-06 the-notes-repo M49 — 기대 출력 `Link Type 30` 의 `Link` 가 대소문자 무시로 link 실행 파일에 풀려 거짓 실패
    plan = make_root(tmp_path, (
        "- [ ] **step-2 — 링크**\n"
        "  - Verify: t/test_a.py::test_ok — 세 링크 · 검사 출력 `Link Type 30`\n"
    ))
    r = run(plan, tmp_path)
    assert "재확인: 통과 1/1 · 실패 없음" in r.stdout.splitlines()


def test_side_effect_command_is_not_rerun(tmp_path):
    # exit 0 조건이어도 배포 명령은 다시 돌리지 않는다 — 돌렸다면 marker 가 생긴다
    plan = make_root(tmp_path, (
        "- [ ] **step-1 — 배포**\n"
        "  - Verify: 테스트 없음 · `python -c \"open('deployed','w')\" # deploy` exit 0\n"
    ))
    r = run(plan, tmp_path)
    assert not (tmp_path / "deployed").exists()
    assert "확인 필요 1 (step-1)" in r.stdout


# ---- 시간 초과·손자 프로세스·진행 줄 (2026-11-24: 하위 프로세스 0개로 30분 멈춤) ----
import importlib.util
import os
import time

_spec = importlib.util.spec_from_file_location("reverify_steps_mod", str(SCRIPT))
rs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rs)

PY = sys.executable.replace("\\", "/")

CHILD_SLEEPS = (
    "import subprocess, sys, time\n"
    "g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(%(g)d)'])\n"
    "open(%(pidfile)r, 'w').write(str(g.pid))\n"
    "time.sleep(%(c)d)\n"
)


def _alive(pid):
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", "PID eq %d" % pid, "/NH"],
                             capture_output=True).stdout
        return str(pid).encode() in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _reap(pidfile):
    if not pidfile.exists() or not pidfile.read_text().strip():
        return
    pid = int(pidfile.read_text())
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def _wait_pidfile(pidfile):
    for _ in range(50):
        if pidfile.exists() and pidfile.read_text().strip():
            return int(pidfile.read_text())
        time.sleep(0.1)
    return None


def test_timeout_returns_even_if_grandchild_holds_pipe(tmp_path, monkeypatch):
    pidfile = tmp_path / "gpid.txt"
    script = tmp_path / "child.py"
    script.write_text(CHILD_SLEEPS % {"g": 25, "c": 40, "pidfile": str(pidfile)}, encoding="utf-8")
    monkeypatch.setattr(rs, "TIMEOUT", 2)
    try:
        t0 = time.time()
        ok = rs.run_command(tmp_path, '"%s" "%s"' % (PY, script.as_posix()))
        elapsed = time.time() - t0
        assert ok is False
        assert elapsed < 10, elapsed
        gpid = _wait_pidfile(pidfile)
        assert gpid is not None
        time.sleep(1)
        assert not _alive(gpid), "손자가 남았다"
    finally:
        _reap(pidfile)


def test_timeout_without_bash_path(tmp_path, monkeypatch):
    pidfile = tmp_path / "gpid.txt"
    script = tmp_path / "child.py"
    script.write_text(CHILD_SLEEPS % {"g": 25, "c": 40, "pidfile": str(pidfile)}, encoding="utf-8")
    monkeypatch.setattr(rs, "TIMEOUT", 2)
    monkeypatch.setattr(rs.shutil, "which", lambda name: None)
    try:
        t0 = time.time()
        ok = rs.run_command(tmp_path, '"%s" "%s"' % (sys.executable, script))
        assert ok is False
        assert time.time() - t0 < 10
        gpid = _wait_pidfile(pidfile)
        time.sleep(1)
        assert gpid is not None and not _alive(gpid)
    finally:
        _reap(pidfile)


def test_child_ok_grandchild_left_does_not_block(tmp_path):
    pidfile = tmp_path / "gpid.txt"
    script = tmp_path / "child.py"
    script.write_text(CHILD_SLEEPS % {"g": 25, "c": 0, "pidfile": str(pidfile)}, encoding="utf-8")
    try:
        t0 = time.time()
        ok = rs.run_command(tmp_path, '"%s" "%s"' % (PY, script.as_posix()))
        elapsed = time.time() - t0
        assert ok is True
        assert elapsed < 10, elapsed
    finally:
        _reap(pidfile)


def test_command_verdicts_unchanged(tmp_path):
    assert rs.run_command(tmp_path, '"%s" -c "import sys; sys.exit(0)"' % PY) is True
    assert rs.run_command(tmp_path, '"%s" -c "import sys; sys.exit(3)"' % PY) is False
    # no_match: exit 1 + stderr 비어야 통과
    assert rs.run_command(tmp_path, '"%s" -c "import sys; sys.exit(1)"' % PY, no_match=True) is True
    assert rs.run_command(tmp_path, '"%s" -c "import sys; sys.stderr.write(\'boom\'); sys.exit(1)"' % PY,
                          no_match=True) is False
    assert rs.run_command(tmp_path, '"%s" -c "import sys; sys.exit(0)"' % PY, no_match=True) is False


def test_progress_lines_on_stderr_stdout_unchanged(tmp_path):
    plan = make_root(tmp_path, (
        "- [ ] **step-1 — 하나**\n"
        "  - Verify: t/test_a.py::test_ok — 설명 · `python -c \"import sys; sys.exit(0)\"` exit 0\n"
        "- [ ] **step-2 — 둘**\n"
        "  - Verify: t/test_a.py::test_bad — 실패\n"
    ))
    r = run(plan, tmp_path)
    assert r.stdout.splitlines() == ["재확인: 통과 1/2 · 실패 step-2"]
    lines = r.stderr.splitlines()
    assert any(l.startswith("[1/3] step-1 ") for l in lines), r.stderr
    assert any(l.startswith("[3/3] step-2 ") for l in lines), r.stderr
    assert any("통과" in l and "초" in l for l in lines), r.stderr
    assert any("실패" in l and "초" in l for l in lines), r.stderr


def test_timeout_progress_says_timeout(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(rs, "TIMEOUT", 1)
    assert rs.run_command(tmp_path, '"%s" -c "import time; time.sleep(20)"' % PY, leaf="step-9") is False
    assert "시간 초과" in capsys.readouterr().err


def test_korean_and_non_utf8_output_does_not_break(tmp_path):
    script = tmp_path / "k.py"
    script.write_text(
        "import sys\n"
        "sys.stdout.buffer.write('한글 출력\\n'.encode('cp949') + b'\\xff\\xfe\\n')\n"
        "sys.stderr.buffer.write(b'\\xff\\xfe bad\\n')\n",
        encoding="utf-8",
    )
    assert rs.run_command(tmp_path, '"%s" "%s"' % (PY, script.as_posix())) is True
    # stderr 에 비 UTF-8 이 있으면 no_match 는 거짓이어야 하고 예외 없이 끝나야 한다
    assert rs.run_command(tmp_path, '"%s" -c "import sys; sys.stderr.buffer.write(b\'\\xff\'); sys.exit(1)"' % PY,
                          no_match=True) is False


def test_non_pytest_function_is_called_directly(tmp_path):
    """`file.py::self_test`(pytest 가 수집하지 않는 이름)는 직접 부른다 — pytest 로 불러 「no tests ran」 실패로 셌다(2026-11-28)."""
    (tmp_path / "tool.py").write_text(
        "def self_test():\n    assert 1 + 1 == 2\n\ndef self_test_bad():\n    return False\n\n"
        "def self_test_raises():\n    raise SystemExit(3)\n",
        encoding="utf-8",
    )
    plan = tmp_path / "plan.md"
    plan.write_text(
        "- [ ] **step-1 — 자체 시험**\n  - Verify: tool.py::self_test — 통과\n"
        "- [ ] **step-2 — False 반환**\n  - Verify: tool.py::self_test_bad — 실패여야\n"
        "- [ ] **step-3 — 예외**\n  - Verify: tool.py::self_test_raises — 실패여야\n"
        "- [ ] **step-4 — 없는 함수**\n  - Verify: tool.py::missing_func — 실패여야\n",
        encoding="utf-8",
    )
    r = run(plan, tmp_path)
    assert "재확인: 통과 1/4" in r.stdout, r.stdout + r.stderr


def test_cd_prefixed_command_runs_in_that_dir(tmp_path):
    # 2026-12-02 M217 — 「`cd <dir> && <cmd>`」 는 그 폴더에서 돈다 (뿌리에는 marker.txt 가 없다)
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "marker.txt").write_text("x", encoding="utf-8")
    plan = make_root(tmp_path, (
        "- [ ] **step-1 — 하나**\n"
        "  - Verify: 테스트 없음 — `cd sub && test -f marker.txt` exit 0\n"
        "- [ ] **step-2 — 둘**\n"
        "  - Verify: 테스트 없음 — `test -f marker.txt` exit 0\n"
        "- [ ] **step-3 — 셋**\n"
        "  - Verify: 테스트 없음 — `cd no_such_dir && test -f marker.txt` exit 0\n"
    ))
    r = run(plan, tmp_path)
    assert r.returncode == 0
    assert "재확인: 통과 1/3 · 실패 step-2, step-3" in r.stdout.splitlines(), r.stdout


def test_integration_leaf_command_is_not_rerun(tmp_path):
    # 통합 확인 leaf(「통합 확인 — 전체 검사 1회」)는 기록 대조다 — 명령을 다시 돌리지 않는다
    stamp = tmp_path / "ran.txt"
    plan = make_root(tmp_path, (
        "- [ ] **step-1 — 하나**\n"
        "  - Verify: t/test_a.py::test_ok — 설명\n"
        "- [ ] **step-2 — 통합 확인 — 전체 검사 1회**\n"
        "  - Verify: 테스트 없음 — `touch ran.txt` exit 0\n"
    ))
    r = run(plan, tmp_path)
    assert r.returncode == 0
    assert "재확인: 통과 1/1 · 실패 없음 · 건너뜀 1 (step-2)" in r.stdout.splitlines(), r.stdout
    assert not stamp.exists(), "통합 leaf 명령이 재실행됐다"


def test_non_integration_leaf_with_same_command_still_runs(tmp_path):
    plan = make_root(tmp_path, (
        "- [ ] **step-1 — 하나**\n"
        "  - Verify: 테스트 없음 — `touch ran.txt` exit 0\n"
    ))
    r = run(plan, tmp_path)
    assert "재확인: 통과 1/1 · 실패 없음" in r.stdout.splitlines(), r.stdout
    assert (tmp_path / "ran.txt").exists()


# ---- 알려진 테스트 실행기 명령 · pytest 노드 id (example-project M16) ----
import importlib.util

_spec = importlib.util.spec_from_file_location("reverify_steps_mod", str(SCRIPT))
rv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rv)


def _leaf(verify, title="step-1 — x"):
    return "- [ ] **%s**\n  - Verify: %s\n" % (title, verify)


def test_runner_command_alone_is_planned(tmp_path, monkeypatch):
    monkeypatch.setattr(rv, "looks_like_command", lambda root, c: True)
    out = rv._plan_leaves(_leaf("`cargo test -p foo --test bar`"), tmp_path)
    assert out[0][2] == []
    assert out[0][3] == ["cargo test -p foo --test bar"]


def test_runner_command_after_env_and_cd_is_planned(tmp_path, monkeypatch):
    monkeypatch.setattr(rv, "looks_like_command", lambda root, c: True)
    for cmd in ["FOO=1 npm test", "cd web && pnpm run test:unit", "uv run pytest -q x", "python3 -m pytest t",
                "go test ./...", "npx vitest run", "cargo nextest run"]:
        out = rv._plan_leaves(_leaf("`%s`" % cmd), tmp_path)
        assert out[0][3] == [cmd], cmd


def test_values_and_side_effects_still_not_run(tmp_path, monkeypatch):
    monkeypatch.setattr(rv, "looks_like_command", lambda root, c: True)
    out = rv._plan_leaves(_leaf("Content-Type `image/png` · `npm run web:deploy`"), tmp_path)
    assert out[0][3] == []  # 테스트·「테스트 없음」 없는 leaf 는 비실행기 명령을 돌리지 않는다
    out = rv._plan_leaves(_leaf("`cargo test -p a` · `npm run web:deploy` — 배포 · `image/png`"), tmp_path)
    assert "image/png" not in out[0][3]
    assert rv._is_runnable(out[0][1], "npm run web:deploy") is False


def test_extract_tests_full_node_ids():
    t = rv.extract_tests("t/test_a.py::TestC::test_m — 설명 · t/test_a.py::test_p[x-1] 설명")
    assert t == [("t/test_a.py", "TestC::test_m"), ("t/test_a.py", "test_p[x-1]")]


def _class_file(tmp_path):
    (tmp_path / "t").mkdir()
    (tmp_path / "t" / "test_c.py").write_text(
        "import pytest\n\nclass TestC:\n    def test_m(self):\n        assert True\n"
        "    def test_bad(self):\n        assert False\n\n"
        "@pytest.mark.parametrize('v', ['x', 'y'])\ndef test_p(v):\n    assert v == 'x'\n",
        encoding="utf-8")


def test_run_test_class_method_node(tmp_path):
    _class_file(tmp_path)
    assert rv.run_test(tmp_path, "t/test_c.py", "TestC::test_m") is True
    assert rv.run_test(tmp_path, "t/test_c.py", "TestC::test_bad") is False
    assert rv.run_test(tmp_path, "t/test_c.py", "test_p[x]") is True
    assert rv.run_test(tmp_path, "t/test_c.py", "test_p[y]") is False


def test_pytest_command_with_node_runs_once(tmp_path, monkeypatch):
    monkeypatch.setattr(rv, "looks_like_command", lambda root, c: True)
    out = rv._plan_leaves(_leaf("`pytest t/test_c.py::TestC::test_m` · t/test_c.py::TestC::test_m"), tmp_path)
    leaf = out[0]
    assert leaf[3] == ["pytest t/test_c.py::TestC::test_m"]
    assert leaf[2] == []
    calls = []
    monkeypatch.setattr(rv, "run_test", lambda *a, **k: calls.append(("t", a)) or True)
    monkeypatch.setattr(rv, "run_command", lambda *a, **k: calls.append(("c", a)) or True)
    rv.reverify(_leaf("`pytest t/test_c.py::TestC::test_m`"), tmp_path)
    assert [c[0] for c in calls] == ["c"]


def test_step_the_user_dropped_is_not_run(tmp_path):
    plan = make_root(tmp_path, (
        "## Step 트리\n"
        "- [x] **step-1 — 하나**\n"
        "  - Verify: t/test_a.py::test_ok — 설명\n"
        "- [ ] **step-7 — 만들지 않음**\n"
        "  - Verify: t/test_nope.py::test_ok — 없는 파일\n"
        "\n## 진행 로그\n- 제외 step-7: “대표곡 안 만들거고” — 사용자 2026-12-22\n"
    ))
    r = run(plan, tmp_path)
    assert r.returncode == 0
    assert "재확인: 통과 1/1 · 실패 없음 · 제외 1 (step-7)" in r.stdout.splitlines()
