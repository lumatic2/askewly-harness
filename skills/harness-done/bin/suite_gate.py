#!/usr/bin/env python3
"""레포 검사 명령을 돌려 exit code 와 걸린 시간만 출력하는 단순 실행기.

전체 검사는 출시·배포 직전과 사용자 요청 때 쓰는 실행기(M33)다. 마감 게이트가 아니고,
실행 기록(.harness/suite-gate.json)도 남기지 않는다.

명령 해석: `--command` 가 있으면 그것. 없으면 자동 감지 — pytest 설정이나 tests/ 가 있으면
pytest, package.json 에 실제 test 스크립트가 있으면 `npm test`(둘 다면 둘 다, 앞이 실패하면 멈춘다).
아무것도 없으면 `none` 을 출력하고 exit 0.

Usage:
  suite_gate.py --root <레포> [--command "<명령>"] [--timeout 초(기본 3600, env SUITE_GATE_TIMEOUT)]
  suite_gate.py --root <레포> --command "<명령>" --shell bash   # 명령을 기본 셸 대신 `bash -c` 로(괄호 묶음 `(cd a && …) && (cd b && …)` 용)
  suite_gate.py --root <레포> --command "<명령>" --stream       # 실행 출력을 줄 단위로 실시간 흘린다

실패·시간 초과 시 출력 끝 80줄을 화면에 낸다.

exit: 0 = pass·none / 실패한 명령의 exit code(없으면 1, 시간 초과도 1) / 2 = 사용법 오류
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

DEFAULT_TIMEOUT = 3600
TAIL_LINES = 80
PYTEST_NO_TESTS = 5
NPM_PLACEHOLDER = "no test specified"


def default_timeout() -> int:
    try:
        return int(os.environ.get("SUITE_GATE_TIMEOUT", ""))
    except ValueError:
        return DEFAULT_TIMEOUT


def _has_pytest(root: Path) -> bool:
    if (root / "pytest.ini").is_file() or (root / "tests").is_dir():
        return True
    for name, marker in (("pyproject.toml", "[tool.pytest"), ("tox.ini", "[pytest]"), ("setup.cfg", "[tool:pytest]")):
        path = root / name
        if path.is_file() and marker in path.read_text(encoding="utf-8", errors="replace"):
            return True
    return False


def _has_npm_test(root: Path) -> bool:
    path = root / "package.json"
    if not path.is_file():
        return False
    try:
        script = (json.loads(path.read_text(encoding="utf-8-sig")).get("scripts") or {}).get("test")
    except ValueError:
        return False
    return bool(script) and NPM_PLACEHOLDER not in script


def detect_commands(root: Path) -> list[str]:
    commands = []
    if _has_pytest(root):
        commands.append(f'"{sys.executable}" -m pytest -q')
    if _has_npm_test(root):
        commands.append("npm test")
    return commands


def _kill_tree(proc: subprocess.Popen) -> None:
    """셸만 죽이면 손자 프로세스가 남는다 — 이 프로세스 트리만 지정해 끝낸다."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
    proc.wait()


def _echo_line(raw: bytes) -> None:
    text = raw.decode("utf-8", errors="replace")
    try:
        sys.stdout.write(text)
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, "encoding", None) or "utf-8"
        sys.stdout.write(text.encode(enc, errors="replace").decode(enc, errors="replace"))
    sys.stdout.flush()


def _pump(pipe, sink) -> None:
    """--stream: 자식 출력을 줄 단위로 임시 파일과 표준 출력에 함께 흘린다."""
    for raw in iter(pipe.readline, b""):
        try:
            sink.write(raw)
            sink.flush()
        except (ValueError, OSError):
            return  # 임시 파일이 이미 닫혔다(손자가 파이프를 쥔 채 부모가 끝남) — 조용히 멈춘다
        try:
            _echo_line(raw)
        except OSError:
            pass  # 표준 출력이 막혀도 파이프는 계속 비운다 — 안 비우면 자식이 멈춘다


def run_command(command: str, root: Path, timeout: int, shell: str | None = None,
                stream: bool = False) -> tuple[int | None, str]:
    """(exit code, 전체 출력). 시간 초과면 code=None. 파이프 대신 파일 — 손자가 파이프를 쥐면 멈춘다.
    `shell="bash"` 면 플랫폼 기본 셸 대신 `bash -c <명령>` 으로 돌린다.
    `stream=True` 면 파일 대신 파이프로 받아 표준 출력에도 실시간으로 흘린다."""
    with tempfile.TemporaryFile() as sink:
        kwargs = {} if os.name == "nt" else {"start_new_session": True}
        out = subprocess.PIPE if stream else sink
        if shell == "bash":
            proc = subprocess.Popen([shutil.which("bash") or "bash", "-c", command], cwd=root,
                                    stdout=out, stderr=subprocess.STDOUT, **kwargs)
        else:
            proc = subprocess.Popen(command, cwd=root, shell=True, stdout=out, stderr=subprocess.STDOUT, **kwargs)
        pump = None
        if stream:
            pump = threading.Thread(target=_pump, args=(proc.stdout, sink), daemon=True)
            pump.start()
        try:
            code: int | None = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            code = None
        if pump is not None:
            pump.join(timeout=10)  # 손자가 파이프를 쥐고 있어도 무한정 기다리지 않는다
        sink.seek(0)
        text = sink.read().decode("utf-8", errors="replace")
    return code, text


def tail(text: str) -> str:
    return "\n".join(text.splitlines()[-TAIL_LINES:])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--command", default=None, help="자동 감지 대신 쓸 명령(한 줄)")
    parser.add_argument("--timeout", type=int, default=default_timeout(), help="명령당 제한 초(기본 3600, env SUITE_GATE_TIMEOUT)")
    parser.add_argument("--shell", default=None, choices=["bash"], help="명령을 플랫폼 기본 셸 대신 bash -c 로 돌린다(기본: 기본 셸)")
    parser.add_argument("--stream", action="store_true", help="실행 출력을 표준 출력에 줄 단위로 실시간 출력")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    if not root.is_dir():
        print(f"error: 레포 경로가 없다: {root}", file=sys.stderr)
        return 2
    if args.shell == "bash" and not shutil.which("bash"):
        print("error: --shell bash 인데 bash 를 찾지 못했다(PATH 확인)", file=sys.stderr)
        return 2
    if args.timeout <= 0:
        print("error: --timeout 은 0보다 커야 한다", file=sys.stderr)
        return 2

    commands = [args.command] if args.command else detect_commands(root)
    if not commands:
        print("suite-gate: none — 감지된 테스트 없음. 있는데 못 찾은 것이면 --command 로 지정한다.")
        return 0

    started = time.monotonic()
    ran = 0
    for command in commands:
        print(f"suite-gate: 실행 {command}", flush=True)
        code, text = run_command(command, root, args.timeout, args.shell, args.stream)
        elapsed = round(time.monotonic() - started, 1)
        if code is None:
            print(tail(text))
            print(f"suite-gate: fail — 시간 초과({args.timeout}초), {elapsed}초")
            return 1
        if code == PYTEST_NO_TESTS and "pytest" in command:
            continue
        if code != 0:
            print(tail(text))
            print(f"suite-gate: fail (exit {code}), {elapsed}초")
            return code
        ran += 1

    elapsed = round(time.monotonic() - started, 1)
    if not ran:
        print(f"suite-gate: none — 수집된 테스트 없음, {elapsed}초")
        return 0
    print(f"suite-gate: pass (exit 0), {elapsed}초")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
