"""이어가기 기록이 붙은 work — 다른 세션이 이어받기 · 사용자가 뺀 단계 · 마감까지 (2026-12-22 example-project M8)."""

import json
import subprocess

import pytest

import harness_stop as stop
import harness_work_state as hws
import report_close

FIRST = "codex:01a2836c-80ab-7bc1-9de6-2f479def8225"
NEXT = "claude:b205b1b9-33dc-4970-8e98-d38dbf2bc8a5"
PLAN = """# 계획

## Step 트리
- [x] **step-1 — 바탕**
  - Dependencies: none
- [ ] **step-7 — 대표곡**
  - Dependencies: step-1
- [ ] **step-14 — 시연**
  - Dependencies: step-7

## 진행 로그
- 시작
"""
EXCLUDE = "- 제외 step-7: “대표곡 안 만들거고” — 사용자 2026-12-22\n"


@pytest.fixture
def root(tmp_path):
    """FIRST 가 승인하고, 대표곡 결정을 기다리다 확인 안 된 발화를 남기고 끝난 work."""
    plan = tmp_path / "plans" / "p.md"
    plan.parent.mkdir()
    plan.write_text(PLAN, encoding="utf-8")
    stop.run(tmp_path, FIRST, "enter")
    work = {
        "work_id": "T1", "milestone_id": "T1", "status": "active", "plan_path": "plans/p.md",
        "execution_mode": "continuous", "stop_reason": None, "session_ids": [FIRST],
        "approval": {"approved_by": "user", "approved_at": "2026-12-17", "plan_sha256": hws.plan_fingerprint(plan)},
    }
    with stop.lock(tmp_path):
        stop.bind(tmp_path, work, FIRST)
        stop.save(tmp_path / ".harness" / "work.json", {"active_work_id": "T1", "works": {"T1": work}})
    stop.run(tmp_path, FIRST, "wait", step="step-7")
    stop.run(tmp_path, FIRST, "unknown", "t1")
    return tmp_path


def record(root):
    work = json.loads((root / ".harness" / "work.json").read_text(encoding="utf-8"))["works"]["T1"]
    return work, stop.read(stop.folder(root) / work["continuation"])


def edit_plan(root, old, new):
    plan = root / "plans" / "p.md"
    plan.write_text(plan.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


def note(root, not_done):
    path = root / "archive" / "reports" / "r.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# 완료\n\n한 것: 시연까지 했다\n못 한 것: {not_done}\n확인 방법: 화면을 연다\n", encoding="utf-8")
    return path


def close(root, report, capsys, session=NEXT, *extra):
    args = [str(report), "--task-id", "T1", "--root", str(root), *extra]
    rc = report_close.main(args + (["--session", session] if session else []))
    return rc, capsys.readouterr().err


def register(root, kind):
    work, _ = record(root)
    proof = root / ".harness" / f"{kind}.json"
    proof.write_text(json.dumps({"work": "T1", "kind": kind, "receipt": work["approval"]["plan_sha256"],
                                 "passed": True, "checks": ["pytest"]}), encoding="utf-8")
    return stop.run(root, NEXT, kind, evidence=f".harness/{kind}.json")


def test_resume_moves_record_and_tells_what_the_last_session_left(root):
    ok, message = hws.resume_work(root, "T1", NEXT)
    work, session = record(root)
    assert ok and session["owner"] == work["owner_session_uuid"] == NEXT
    assert "step-7 대기(decision)" in message and "확인 안 된 사용자 발화" in message
    assert f"harness_stop.py resume --root . --session {NEXT}" in message
    assert f"harness_stop.py answer --step step-7 --root . --session {NEXT}" in message


def test_resume_without_leftovers_adds_nothing(root):
    stop.run(root, FIRST, "answer", step="step-7")
    ok, message = hws.resume_work(root, "T1", NEXT)
    assert ok and "보류" not in message


def test_excluded_step_unblocks_the_steps_after_it(root):
    hws.resume_work(root, "T1", NEXT)
    stop.run(root, NEXT, "resume")
    assert stop.run(root, NEXT, "inspect")["ready"] == []  # step-7 은 대기, step-14 는 step-7 뒤
    edit_plan(root, "- 시작\n", "- 시작\n" + EXCLUDE)
    assert stop.run(root, NEXT, "inspect")["ready"] == ["step-14"]


def test_taken_over_work_closes_and_every_refusal_says_what_to_do(root, capsys):
    report = note(root, "없음")
    rc, err = close(root, report, capsys, session=None)
    assert rc == 1 and "--session" in err
    rc, err = close(root, report, capsys)
    assert rc == 1 and FIRST in err and "harness_work_state.py resume" in err and "--work-id T1" in err

    hws.resume_work(root, "T1", NEXT)
    rc, err = close(root, report, capsys)
    assert rc == 1 and "확인 안 된 사용자 발화" in err and "harness_stop.py resume" in err

    stop.run(root, NEXT, "resume")
    edit_plan(root, "- [ ] **step-14", "- [x] **step-14")
    rc, err = close(root, report, capsys)
    assert rc == 1 and "step-7" in err and "step-14" not in err and hws.EXCLUDED_STEP_LINE in err

    edit_plan(root, "- 시작\n", "- 시작\n" + EXCLUDE)
    rc, err = close(root, report, capsys)
    assert rc == 1 and "verify" in err and "audit" in err and "--evidence" in err

    register(root, "verify")
    rc, err = close(root, report, capsys)
    assert rc == 1 and "audit" in err and "verify" not in err

    register(root, "audit")
    rc, err = close(root, report, capsys)  # 뺀 단계를 노트에 안 적으면 사용자가 모르고 지나간다
    assert rc == 1 and "못 한 것" in err and "step-7" in err

    rc, err = close(root, note(root, "step-7은 사용자가 만들지 말자고 했다"), capsys)
    assert (rc, err) == (0, "")
    work, session = record(root)
    assert work["status"] == "completed" and session["closed"]


def test_step_dropped_by_the_agent_does_not_close(root, capsys):
    hws.resume_work(root, "T1", NEXT)
    stop.run(root, NEXT, "resume")
    edit_plan(root, "- [ ] **step-14", "- [x] **step-14")
    edit_plan(root, "- 시작\n", "- 제외 step-7: 시간이 부족하다 — 2026-12-22\n")
    rc, err = close(root, note(root, "step-7"), capsys)
    assert rc == 1 and "남은 단계: step-7" in err


def drop_note(root):
    path = root / "archive" / "reports" / "d.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# 중단\n\n## 1. 중단 사유\n서면평가 미선발로 끝났다.\n- 근거: 결과 메일 2026-12-22\n\n"
                    "## 2. 동결 산출물\n- plans/p.md\n\n## 3. 재개 조건\n- 다음 회차 공고\n", encoding="utf-8")
    return path


@pytest.mark.parametrize("session", [None, NEXT, FIRST])
def test_drop_closes_the_record_from_any_session(root, capsys, session):
    """접으라는 말은 어느 세션이든 들을 수 있다 — 남의 보류(대기·확인 안 된 발화)도 접힌 일이라 막지 않는다."""
    assert close(root, drop_note(root), capsys, session, "--drop") == (0, "")
    work, kept = record(root)
    assert work["status"] == "dropped" and kept["closed"] and kept["owner"] == FIRST
    assert kept["events"][-1]["kind"] == "cancel"  # 7일 집계가 완료가 아니라 중단으로 센다
    assert stop.run(root, FIRST, "stop", "t2")["decision"] == "allow"
    assert stop.run(root, FIRST, "inspect")["phase"] == "closed"


def test_drop_frees_the_owner_for_the_next_plan_and_repeats_safely(root, capsys):
    stop.run(root, FIRST, "cancel", "t2")
    close(root, drop_note(root), capsys, FIRST, "--drop")
    entered = stop.run(root, FIRST, "enter")
    assert entered["phase"] == "PLAN" and entered["work"] != "T1"
    assert close(root, drop_note(root), capsys, FIRST, "--drop") == (0, "")  # 다시 불러도 새 계획의 기록은 그대로다
    assert "closed" not in record(root)[1]


def test_reapproval_drops_old_evidence_and_the_wait_for_it(root, capsys):
    """고친 계획서로 다시 승인되면 옛 계획서로 낸 증거로는 닫지 못한다."""
    hws.resume_work(root, "T1", NEXT)
    stop.run(root, NEXT, "resume")
    stop.run(root, NEXT, "answer", step="step-7")
    edit_plan(root, "- [ ] **step-7", "- [x] **step-7")
    edit_plan(root, "- [ ] **step-14", "- [x] **step-14")
    register(root, "verify")
    register(root, "audit")
    stop.run(root, NEXT, "wait", "approval", "*")
    edit_plan(root, "  - Dependencies: step-7\n", "  - Dependencies: step-7\n  - DoD: 새 조건\n")
    state_path = root / ".harness" / "work.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["works"]["T1"]["approval"]["plan_sha256"] = hws.plan_fingerprint(root / "plans" / "p.md")
    with stop.lock(root):
        stop.bind(root, state["works"]["T1"], NEXT, takeover=True)
        stop.save(state_path, state)
    seen = stop.run(root, NEXT, "inspect")
    assert (seen["phase"], seen["ready"], seen["wait"]) == ("DONE", ["verify", "audit", "close"], [])
    rc, err = close(root, note(root, "없음"), capsys)
    assert rc == 1 and "verify·audit 증거가 없다" in err


def test_taking_over_a_second_work_keeps_the_first_closed_record(tmp_path):
    """시작 훅은 닫힌 기록을 보고 이어받기 전 기록을 끝난 것으로 친다 — 덮어쓰면 끝난 작업이 다시 열린 것으로 보인다."""
    for work_id, owner in (("T1", FIRST), ("T2", "codex:01a2836c-80ab-7bc1-9de6-2f479def8226")):
        stop.run(tmp_path, owner, "enter")
        work = {"work_id": work_id, "approval": {"plan_sha256": work_id}}
        with stop.lock(tmp_path):
            stop.bind(tmp_path, work, owner)
            stop.bind(tmp_path, work, NEXT, takeover=True)
            mine = stop.session_path(tmp_path, NEXT)
            stop.close(tmp_path, mine, stop.read(mine))
    closed = {r["work"] for r in map(stop.read, stop.folder(tmp_path).glob("*.json")) if r.get("closed")}
    assert closed == {"T1", "T2"}


def test_continuation_files_stay_out_of_git(tmp_path):
    """이어가기 기록은 이 기기의 잠금과 상태다 — 레포 .gitignore 없이도 깃에 안 보여야 한다."""
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    stop.run(tmp_path, FIRST, "enter")
    assert (tmp_path / ".harness" / "continuation").is_dir()
    out = subprocess.run(["git", "-C", str(tmp_path), "status", "--porcelain", "--untracked-files=all"],
                         capture_output=True, text=True, check=True).stdout
    assert out == ""
