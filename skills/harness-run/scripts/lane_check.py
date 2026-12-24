#!/usr/bin/env python3
"""갈래 표면 검사 (ADR 0042) — 갈래가 검사를 돌렸다는 말이 아니라 실행 자체를 증거로 남긴다.

갈래 계획서 `## run 전 scope 결정` 절에 한 줄을 둔다(승인 봉인 안):

    - **표면 검사**: `명령` · `명령`
    - **표면 검사**: 없음 — <사유>

쓰는 곳 셋: `approve_harness_plan.py --fanned-from`(줄이 없으면 거부) · `fanout.py ready`(마지막 커밋에서 직접
돌리고 READY 셋째 줄에 기록) · `harvest_worktree.py`(기록을 읽어 병합 뒤 검사를 부를지 알리고 등록부에 옮긴다).
증명하는 것은 「적힌 명령이 그 커밋에서 통과했다」까지다 — 목록이 충분한지는 모른다.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import NamedTuple

import harness_work_state
from reverify_steps import _kill_tree, find_bash
from validate_plan_gate import CODE_FENCE, _created_on_or_after

# 이날 이후 생성된 갈래 계획서부터 줄이 필수다 — 이미 열린 갈래의 승인은 막지 않는다(생성일 게이팅).
SURFACE_CHECK_SINCE = "2026-11-25"
DEFAULT_TIMEOUT = 1800
TAIL_LINES = 40
RECORD_PREFIX = "검사: "
SECTION_RE = re.compile(r"^## run 전 scope[^\n]*\n(.*?)(?=^## |\Z)", re.M | re.S)
LINE_RE = re.compile(r"^-\s*(?:\*\*)?표면 검사(?:\*\*)?[ \t]*[:：][ \t]*(.*)$", re.M)
COMMANDS_RE = re.compile(r"`[^`]+`(?:\s*·\s*`[^`]+`)*")
NONE_RE = re.compile(r"없음\s*[—–-]\s*(\S.*)")
SYNTAX = "`- **표면 검사**: 백틱 명령을 ` · ` 로 이은 목록` 또는 `- **표면 검사**: 없음 — <사유>`"


class SurfaceCheck(NamedTuple):
    commands: list
    none_reason: str | None


def parse(text: str) -> SurfaceCheck | None:
    """줄이 없으면 None, 있는데 못 읽으면 ValueError."""
    section = SECTION_RE.search(CODE_FENCE.sub("", text))
    lines = LINE_RE.findall(section.group(1)) if section else []
    if not lines:
        return None
    if len(lines) > 1:
        raise ValueError(f"「표면 검사」 줄이 {len(lines)}개다 — 하나만 둔다")
    value = lines[0].strip()
    none = NONE_RE.fullmatch(value)
    if none and "`" not in value:
        return SurfaceCheck([], none.group(1).strip())
    if COMMANDS_RE.fullmatch(value):
        return SurfaceCheck([c.strip() for c in re.findall(r"`([^`]+)`", value)], None)
    raise ValueError(f"「표면 검사」 줄을 읽지 못했다: {value!r} — 문법은 {SYNTAX}")


def required(text: str) -> bool:
    """발효일 전 계획서는 줄이 없어도 된다."""
    return _created_on_or_after(text, SURFACE_CHECK_SINCE)


def require(text: str) -> None:
    """갈래 계획서의 자기 승인 조건."""
    if parse(text) is None and required(text):
        raise ValueError(f"갈래 계획서 「run 전 scope 결정」에 「표면 검사」 줄이 없다 — {SYNTAX}")


def lane_plan(root: Path) -> tuple[Path, dict] | None:
    """이 갈래 워크트리의 (계획서, work). 전달물·영수증이 없거나 계획서가 없으면 None."""
    try:
        packet = json.loads((root / ".harness" / "fanout" / "branch.json").read_text(encoding="utf-8-sig"))
        state = json.loads((root / ".harness" / "work.json").read_text(encoding="utf-8-sig"))
        works, active_id = state.get("works"), state.get("active_work_id")
    except (OSError, ValueError, AttributeError):
        return None
    main_id, milestone = packet.get("main_work_id"), str(packet.get("milestone_id") or "").lower()
    found = []
    for wid, work in (works.items() if isinstance(works, dict) else []):
        approval = work.get("approval") if isinstance(work, dict) else None
        if wid == main_id or not isinstance(approval, dict):
            continue
        # 사용자가 그 탭에서 승인한 갈래(approved_by 가 fanout 이 아님)는 milestone 으로 찾는다
        if approval.get("approved_by") == f"fanout:{main_id}" or (
                milestone and str(work.get("milestone_id") or "").lower() == milestone):
            # 한 갈래에 계획이 둘이면(완료 조건을 바꿔 다시 승인한 경우) 장부가 가리키는 작업이 먼저다 —
            # 이름 끝이 갈래 이름인 옛 계획이 남아 있어도 방금 닫은 계획의 표면 검사를 돌린다(2026-12-22)
            found.append((wid == active_id, str(wid).lower().endswith(f"-{packet.get('branch_id')}".lower()),
                          work.get("status") == "active", work))
    if not found:
        return None
    work = max(found, key=lambda item: item[:3])[3]
    plan = harness_work_state.resolve_repo_path(root, work.get("plan_path"))
    return (plan, work) if plan and plan.is_file() else None


def _run(command: str, root: Path, timeout: float) -> tuple[int | None, str]:
    """(exit code, 출력 끝). 시간 초과·실행 불가면 None. 파이프 앞쪽 실패도 실패다(pipefail)."""
    bash = find_bash()
    if bash is None:
        return None, "bash 를 찾지 못했다"
    kwargs = {} if os.name == "nt" else {"start_new_session": True}
    with tempfile.TemporaryFile() as sink:
        try:
            proc = subprocess.Popen([bash, "-o", "pipefail", "-c", command], cwd=str(root), stdin=subprocess.DEVNULL,
                                    stdout=sink, stderr=subprocess.STDOUT, **kwargs)
        except OSError as exc:
            return None, str(exc)
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            code = None
        sink.seek(0)
        text = sink.read().decode("utf-8", errors="replace")
    if code is None:
        text += f"\n시간 초과 {timeout:g}초"
    return code, "\n".join(text.splitlines()[-TAIL_LINES:])


def run_checks(root: Path, check: SurfaceCheck, head: str, timeout: float = DEFAULT_TIMEOUT) -> tuple[dict, list]:
    """명령을 차례로 전부 돌린다. (기록, [(명령, 출력 끝)] 실패 목록)."""
    results, failed = [], []
    for n, command in enumerate(check.commands, 1):
        print(f"[표면 검사 {n}/{len(check.commands)}] {command}", flush=True)
        start = time.time()
        code, tail = _run(command, root, timeout)
        seconds = round(time.time() - start, 1)
        print(f"  -> {'통과' if code == 0 else f'실패 (exit {code})'} {seconds}초", flush=True)
        results.append({"cmd": command, "exit": code, "seconds": seconds})
        if code != 0:
            failed.append((command, tail))
    return {"head": head, "none": check.none_reason, "checks": results}, failed


def record_line(record: dict) -> str:
    return RECORD_PREFIX + json.dumps(record, ensure_ascii=False)


def read_record(ready: Path | None) -> dict | None:
    """READY 표식의 검사 기록. 없거나 못 읽으면 None."""
    try:
        lines = ready.read_text(encoding="utf-8", errors="replace").splitlines() if ready else []
        raw = next(ln for ln in lines[2:] if ln.startswith(RECORD_PREFIX))
        record = json.loads(raw[len(RECORD_PREFIX):])
    except (OSError, ValueError, StopIteration):
        return None
    if not isinstance(record, dict) or not isinstance(record.get("checks"), list):
        return None
    return record


def summary(record: dict | None, branch_head: str) -> str:
    """기록 한 줄 — dry-run 과 병합 안내가 같이 쓴다."""
    if record is None:
        return "검사 기록 없음(계획서에 「표면 검사」 줄이 없던 갈래)"
    if record.get("head") != branch_head:
        return f"검사 기록이 다른 커밋({str(record.get('head'))[:8]}) 것이다"
    if record.get("none"):
        return f"표면 검사 없음 — {record['none']}"
    bad = [c["cmd"] for c in record["checks"] if c.get("exit") != 0]
    if bad or not record["checks"]:
        return f"통과하지 않은 검사 {len(bad)}건"
    total = sum(c.get("seconds") or 0 for c in record["checks"])
    return f"표면 검사 {len(record['checks'])}건 통과({total:.0f}초): " + ", ".join(c["cmd"] for c in record["checks"])


def passed(record: dict | None, branch_head: str) -> bool:
    return bool(record and record.get("head") == branch_head and record["checks"]
                and all(c.get("exit") == 0 for c in record["checks"]))


def advice(differs: list | None, record: dict | None, branch_head: str) -> str:
    """병합 뒤 메인이 할 일 한 줄. `differs` = 갈래 끝과 다른 코드 파일(None = 비교 실패)."""
    commands = [f"`{c['cmd']}`" for c in (record or {}).get("checks", [])]
    if differs == [] and passed(record, branch_head):
        return f"갈래에서 검사한 코드와 같다 — 다시 검사하지 않는다 ({summary(record, branch_head)})"
    if differs is None:
        why = "갈래 끝과 견주지 못했다"
    elif differs:
        more = f" 외 {len(differs) - 5}개" if len(differs) > 5 else ""
        why = f"갈래 끝과 다른 파일 {len(differs)}개({', '.join(differs[:5])}{more})"
    else:
        why = "코드는 갈래 끝과 같다"
    if not passed(record, branch_head):
        why += f" · {summary(record, branch_head)}"
    if commands:
        ask = f"메인에서 돌린다: {' · '.join(commands)} 와 lint·타입 검사"
    elif record and record.get("none"):
        ask = "메인에서 lint·타입 검사를 돌린다"
    else:
        ask = "그 표면 검사와 lint·타입 검사를 메인에서 돌린다"
    return f"{why} — {ask}"
