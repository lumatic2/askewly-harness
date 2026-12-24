#!/usr/bin/env python3
"""계획서 leaf 의 Verify 를 한 번에 다시 돌리고 진행 로그용 한 줄을 출력한다.

    reverify_steps.py <plan> --root <레포>

출력: `재확인: 통과 n/m · 실패 <leaf 목록|없음>`(하나도 못 돌렸으면 `재확인: 기계가 확인한 것 없음`)`[ · 확인 필요 k (<leaf 목록>)][ · 건너뜀 k (<leaf 목록>)][ · 제외 k (<leaf 목록>)]`
(m = 통과+실패. 명령 뒤 조건이 exit code 로 못 보는 것이면 통과·실패 대신 「확인 필요」.
제외 = 진행 로그에 사용자가 만들지 않기로 했다고 적힌 leaf — 돌리지 않는다)
섀도 — 실패해도 exit 0. Python 3.9 호환, stdlib 만.
"""
import argparse
import re
import shlex
import shutil
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from harness_work_state import excluded_steps  # noqa: E402

LEAF_RE = re.compile(r"^\s*- \[[ xX]\] \*\*(step-[\w.-]+)")
VERIFY_RE = re.compile(r"^\s*- Verify:\s*(.*)$")
TEST_RE = re.compile(r"((?:~/|[A-Za-z]:[\\/])?[\w./\\-]+\.py)::(\w+(?:::\w+)*(?:\[[^\]\s]*\])?)")
# 백틱 명령이 이 실행기로 시작하면(앞의 `FOO=1`·`cd x &&` 는 건너뛴다) 「.py::함수」·「테스트 없음」 문구 없이도 실행 대상이다
RUNNER_RE = re.compile(
    r"^(?:cargo\s+(?:test|nextest)|pytest|python3?\s+-m\s+pytest|uv\s+run\s+pytest|npm\s+test|npm\s+run\s+test\S*"
    r"|pnpm\s+test|pnpm\s+run\s+test\S*|yarn\s+test|npx\s+(?:vitest|jest)|vitest|jest|go\s+test|dotnet\s+test"
    r"|deno\s+test|bun\s+test)(?:\s|$)")
CMD_RE = re.compile(r"`([^`]+)`")
# 통합 확인 leaf(harness-plan SKILL 「통합 확인 — 전체 검사 1회」) — 전체 검사는 통합 단계에서 한 번 돌렸고 여기서는 기록 대조다
INTEGRATION_LEAF_RE = re.compile(r"^\s*- \[[ xX]\] \*\*step-[\w.-]+.*통합 확인")
TIMEOUT = 300


def parse_leaves(text):
    """[(leaf_id, verify_text)] — Verify 줄이 없는 leaf 는 빈 문자열."""
    leaves = []
    cur = None
    for line in text.splitlines():
        m = LEAF_RE.match(line)
        if m:
            cur = [m.group(1), ""]
            leaves.append(cur)
            continue
        v = VERIFY_RE.match(line)
        if v and cur is not None and not cur[1]:
            cur[1] = v.group(1)
    return [tuple(x) for x in leaves]


def integration_leaf_ids(text):
    """제목에 「통합 확인」이 든 leaf 의 id 집합."""
    return {LEAF_RE.match(line).group(1) for line in text.splitlines() if INTEGRATION_LEAF_RE.match(line)}


def extract_tests(verify):
    """Verify 텍스트에서 (경로, 함수) 목록. 경로 없는 항목은 앞 항목의 디렉터리를 따른다."""
    tests = []
    prev_dir = ""
    for item in verify.split(" · "):
        m = TEST_RE.search(item)
        if not m:
            continue
        path, func = m.group(1).replace("\\", "/"), m.group(2)
        if "/" not in path and prev_dir:
            path = prev_dir + "/" + path
        if "/" in path:
            prev_dir = path.rsplit("/", 1)[0]
        tests.append((path, func))
    return tests

KILL_TIMEOUT = 10
_PROGRESS = {"n": 0, "total": None}


def _say(msg):
    """진행 한 줄 — stderr, 즉시 flush. stdout 의 결과 형식은 건드리지 않는다."""
    try:
        sys.stderr.write(msg + "\n")
        sys.stderr.flush()
    except (OSError, UnicodeError, ValueError):
        pass


def _kill_tree(proc):
    """자식과 그 하위 프로세스를 모두 끝낸다. 자식이 이미 죽었어도 트리 종료를 먼저 한다."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=KILL_TIMEOUT)
        else:
            import signal
            os.killpg(proc.pid, signal.SIGKILL)
    except (subprocess.TimeoutExpired, OSError):
        pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=KILL_TIMEOUT)
    except subprocess.TimeoutExpired:
        pass


def _run_limited(args, cwd, shell, label, leaf):
    """(returncode|None, stderr bytes). None = 시간 초과·실행 실패.
    출력은 임시 파일로 받는다 — 손자가 파이프를 물고 있어도 기다리지 않는다(손자는 죽이지 않는다)."""
    _PROGRESS["n"] += 1
    total = _PROGRESS["total"]
    _say("[%d/%s] %s %s" % (_PROGRESS["n"], total if total else "?", leaf or "-", label[:80].replace("\n", " ")))
    t0 = time.time()
    rc, err, status = None, b"", "실패"
    try:
        with tempfile.TemporaryFile() as fo, tempfile.TemporaryFile() as fe:
            kw = {"start_new_session": True} if os.name != "nt" else {}
            proc = subprocess.Popen(args, cwd=cwd, shell=shell, stdin=subprocess.DEVNULL,
                                    stdout=fo, stderr=fe, **kw)
            try:
                rc = proc.wait(timeout=TIMEOUT)
            except subprocess.TimeoutExpired:
                status = "시간 초과"
                _kill_tree(proc)
                rc = None
            if rc is not None:
                fe.seek(0)
                err = fe.read()
    except OSError:
        rc = None
    if rc == 0:
        status = "통과"
    _say("  -> %s (%.1f초)" % (status, time.time() - t0))
    return rc, err


def run_test(root, path, func, leaf=""):
    # `~/…`·절대 경로(다른 레포 테스트)는 이 OS 꼴로 펼치고 그 파일 폴더에서 돌린다 — 레포 rootdir 밖에서는 0건 수집이었다
    full = Path(os.path.expanduser(path))
    if not full.is_absolute():
        full = Path(root) / path
    if not full.is_file():
        return False
    target, cwd = ("%s::%s" % (path, func), str(root)) if not Path(os.path.expanduser(path)).is_absolute() \
        else ("%s::%s" % (full.name, func), str(full.parent))
    if "::" not in func and not func.lower().startswith("test"):
        # pytest 는 test 로 시작하지 않는 이름을 수집하지 않는다(`file.py::self_test` → 「no tests ran」).
        # 스크립트 자체 시험 함수는 그 파일을 읽어 직접 부른다 — 예외·False·0 아닌 정수가 실패다.
        code = ("import runpy,sys; r=runpy.run_path(sys.argv[1], run_name='__reverify__')[sys.argv[2]](); "
                "sys.exit(0 if r is None or r is True or (type(r) is int and r == 0) else 1)")
        rc, _ = _run_limited([sys.executable, "-c", code, str(full), func], cwd, False,
                             "%s::%s (직접 호출)" % (path, func), leaf)
        return rc == 0
    rc, _ = _run_limited([sys.executable, "-m", "pytest", target, "-q"], cwd, False,
                         "%s::%s" % (path, func), leaf)
    return rc == 0


def expects_no_match(verify, cmd):
    """`rg …`/`grep …` 뒤에 「잔존 0」이 붙은 명령 — 일치 없음(exit 1)이 통과다."""
    if not re.match(r"\s*(rg|grep)\b", cmd):
        return False
    after = verify.split("`" + cmd + "`", 1)[-1][:20]
    return "잔존 0" in after


def find_bash() -> str | None:
    """Git bash 를 찾는다 — Windows 의 PATH 첫 bash 는 PowerShell 에서 WSL 이라 이 체크아웃의 도구가 없다."""
    found = shutil.which("bash")
    if os.name != "nt":
        return found
    if found and not re.search(r"\\(system32|windowsapps)\\", found, re.I):
        return found
    git = shutil.which("git")
    for parent in Path(git).resolve().parents if git else []:
        for rel in ("bin/bash.exe", "usr/bin/bash.exe"):
            if (parent / rel).is_file():
                return str(parent / rel)
    return None


def run_command(root, cmd, no_match=False, leaf=""):
    # 계획서 명령은 POSIX 문법(`~`·rg·sh)이다 — bash 가 있으면 bash 로 돈다(Windows cmd 는 `~` 를 못 편다)
    if re.match(r"\s*rg\s", cmd) and not shutil.which("rg"):
        # rg 가 없는 기기(2026-11-22 Windows)는 grep 으로 — 「잔존 0」 판정은 exit 1 로 같다
        cmd = re.sub(r"^\s*rg\s+(-n\s+)?", "grep -rnE ", cmd, count=1)
    bash = find_bash()
    if bash and _needs_python_alias():
        # macOS·일부 Linux 는 `python` 이 없고 `python3` 만 있다 — 계획서는 `python` 으로 적으므로 이 인터프리터로 풀어 준다
        cmd = "python() { %s \"$@\"; }; %s" % (shlex.quote(sys.executable), cmd)
    args = [bash, "-c", cmd] if bash else cmd
    rc, err = _run_limited(args, str(root), not bash, cmd, leaf)
    if no_match:
        # 명령을 못 찾아도 cmd 는 exit 1 이다 — stderr 가 비어야 「일치 없음」이다
        return rc == 1 and not err.strip()
    return rc == 0


def _needs_python_alias():
    """PATH 에 `python` 이 없다(macOS 는 python3 만) — 계획서 명령의 `python` 을 sys.executable 로 푼다."""
    return not shutil.which("python")


SHELL_BUILTINS = {"cd", "test", "[", "echo", "export", "set", "true", "false", "source", ".", "!"}
# 다시 돌리면 밖에 흔적이 남는 명령 — 조건이 exit 0 이어도 돌리지 않고 「확인 필요」로 둔다(2026-11-23 m169-web:
# 조건이 「exit 0」이었다면 `npm run web:deploy` 를 라이브로 다시 돌렸을 구조였다)
SIDE_EFFECT_RE = re.compile(
    r"\b(deploy|publish|release|upload)\b|\bgit\s+(push|tag)\b|\bgh\s+(pr|issue|release)\s+(create|merge|comment)\b"
    r"|\bvercel\b|\bnpm\s+publish\b|\bsend\b", re.I)


def _which_exact(name):
    """대소문자까지 같은 실행 파일만 인정한다 — Windows·macOS 는 파일 이름의 대소문자를 가리지 않아
    기대 출력 `Link Type 30` 의 `Link` 가 Git 의 link.exe 로 풀려 명령으로 돌았다(2026-12-06 the-notes-repo M49)."""
    found = shutil.which(name)
    if not found and os.name == "nt" and name in {"touch", "grep"}:
        # 두 명령은 PowerShell PATH에 없어도 실제 실행할 Git Bash 안에 있다.
        bash = find_bash()
        if bash:
            tools = Path(bash).parent.parent / "usr" / "bin"
            found = shutil.which(name, path=str(tools))
    if not found:
        return None
    if os.sep in name or (os.altsep and os.altsep in name):
        return found
    folder, base = os.path.split(found)
    try:
        real = next((f for f in os.listdir(folder) if f.lower() == base.lower()), base)
    except OSError:
        real = base
    stem = real if real == name else os.path.splitext(real)[0]
    return found if stem == name else None


def looks_like_command(root, cmd):
    """백틱 조각이 실행 명령인가 — 첫 낱말이 PATH 의 실행 파일·셸 내장·레포 안 실제 파일일 때만.
    `image/png`·`/en/` 같은 값 표기를 명령으로 돌려 거짓 실패를 내던 것을 막는다(2026-11-23 m169-web)."""
    words = cmd.strip().split()
    while words and re.match(r"^[A-Za-z_]\w*=", words[0]):
        words = words[1:]  # FOO=1 cmd
    if not words:
        return False
    head = words[0]
    if head in SHELL_BUILTINS or _which_exact(head) or (head == "rg" and _which_exact("grep")):
        return True
    if head == "python" and find_bash() and _needs_python_alias():
        return True  # run_command 가 sys.executable 로 풀어 돌린다
    p = Path(os.path.expanduser(head))
    return (p if p.is_absolute() else Path(root) / p).is_file()


# 명령 바로 뒤 조건 중 exit code 로 판정되는 것: 빈 문구 · exit 0 · 잔존 0(경로 수식어 없이) · 재확인: 통과
OK_COND_RE = re.compile(r"^(?:exit 0|잔존 0|[「\"]?재확인: ?통과[」\"]?)?$")


def condition_after(verify, cmd):
    """`cmd` 바로 뒤 — 다음 ` · ` 전까지의 조건 문구."""
    after = verify.split("`" + cmd + "`", 1)[-1]
    return after.split(" · ", 1)[0].strip()


def is_test_runner_cmd(cmd):
    """알려진 테스트 실행기로 시작하는 명령인가 — 앞의 `cd x &&`·`FOO=1` 대입은 건너뛰고 본다."""
    segs = [x.strip() for x in cmd.split("&&")]
    while len(segs) > 1 and re.match(r"cd(\s|$)", segs[0]):
        segs = segs[1:]
    words = segs[0].split()
    while words and re.match(r"^[A-Za-z_]\w*=", words[0]):
        words = words[1:]
    return bool(RUNNER_RE.match(" ".join(words)))


def _plan_leaves(plan_text, root):
    """[(leaf_id, verify, tests, cmds)] — 돌릴 것이 있는 leaf 와 건너뛸 leaf(tests·cmds 모두 빈)."""
    out = []
    integration = integration_leaf_ids(plan_text)
    for leaf_id, verify in parse_leaves(plan_text):
        tests = extract_tests(verify)
        all_cmds = CMD_RE.findall(verify)
        cmds = all_cmds if (tests or "테스트 없음" in verify) else [c for c in all_cmds if is_test_runner_cmd(c)]
        if leaf_id in integration:
            cmds = []  # 통합 leaf 의 명령(전체 검사)은 다시 돌리지 않는다 — 건너뜀
        # 자기 자신을 부르는 명령(마지막 leaf 의 재확인 줄)은 돌리지 않는다 — 돌리면 끝없이 재귀한다(2026-11-22 M33 실측)
        # `--flag ...` 로 시작하는 조각은 명령이 아니라 인자 인용이다
        cmds = [c for c in cmds if "reverify_steps" not in c and not c.lstrip().startswith("-")]
        # 값 표기(`image/png`·`/en/`)는 명령이 아니다 — 실행 파일로 풀리는 조각만 남긴다
        cmds = [c for c in cmds if looks_like_command(root, c)]
        # 같은 노드를 테스트로도 명령으로도 돌리지 않는다 — 실행될 명령 안에 든 노드 id 는 명령 쪽으로만 돈다
        covered = set()
        for c in cmds:
            if _is_runnable(verify, c):
                for m in TEST_RE.finditer(c):
                    covered.add((m.group(1).replace("\\", "/").rsplit("/", 1)[-1], m.group(2)))
        tests = [(p, f) for p, f in tests if (p.rsplit("/", 1)[-1], f) not in covered]
        out.append((leaf_id, verify, tests, cmds))
    return out


def _is_runnable(verify, c):
    return not (SIDE_EFFECT_RE.search(c) or not OK_COND_RE.match(condition_after(verify, c)))


def reverify(plan_text, root):
    passed, failed, skipped, needs = [], [], [], []
    dropped = excluded_steps(plan_text)
    leaves = _plan_leaves(plan_text, root)
    excluded = [leaf[0] for leaf in leaves if leaf[0] in dropped]
    leaves = [leaf for leaf in leaves if leaf[0] not in dropped]
    _PROGRESS["n"] = 0
    _PROGRESS["total"] = sum(len(t) + sum(1 for c in cs if _is_runnable(v, c)) for _, v, t, cs in leaves)
    for leaf_id, verify, tests, cmds in leaves:
        if not tests and not cmds:
            skipped.append(leaf_id)
            continue
        ok = all([run_test(root, p, f, leaf_id) for p, f in tests])
        unverifiable = False
        for c in cmds:
            if not _is_runnable(verify, c):
                unverifiable = True
                continue
            ok = run_command(root, c, expects_no_match(verify, c), leaf_id) and ok
        if not ok:
            failed.append(leaf_id)
        elif unverifiable:
            needs.append(leaf_id)
        else:
            passed.append(leaf_id)
    total = len(passed) + len(failed)
    if total:
        line = "재확인: 통과 %d/%d · 실패 %s" % (len(passed), total, ", ".join(failed) or "없음")
    else:  # 「통과 0/0 · 실패 없음」은 확인한 것처럼 읽힌다(M42)
        line = "재확인: 기계가 확인한 것 없음"
    if needs:
        line += " · 확인 필요 %d (%s)" % (len(needs), ", ".join(needs))
    if skipped:
        line += " · 건너뜀 %d (%s)" % (len(skipped), ", ".join(skipped))
    if excluded:
        line += " · 제외 %d (%s)" % (len(excluded), ", ".join(excluded))
    return line


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("plan")
    ap.add_argument("--root", default=".")
    args = ap.parse_args(argv)
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(errors="replace")
    text = Path(args.plan).read_text(encoding="utf-8")
    print(reverify(text, Path(args.root)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
