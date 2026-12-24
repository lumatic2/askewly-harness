"""Explicit harness sessions only. All writers share the checkout lock."""
import argparse
import hashlib
import json
import os
import re
import socket
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

TOTAL = 8
PER_CAUSE = 1


def key(value):
    return hashlib.sha256(str(value).encode()).hexdigest()


def folder(root):
    return root.resolve() / ".harness" / "continuation"


@contextmanager
def lock(root):
    base = folder(root)
    if not base.resolve().is_relative_to(root.resolve()):
        raise ValueError("external state")
    from fanout_lock import local_dir
    local_dir(base)
    with (base / "writer.lock").open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def read(path):
    return json.loads(path.read_text("utf-8-sig")) if path.exists() else {}


def save(path, data):
    tmp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf8")
    tmp.replace(path)


def valid(token):
    return bool(re.fullmatch(r"(claude|codex):[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", token or ""))


def record(root, s, kind, turn=""):
    events = s["events"]
    events.append(dict(machine=key(socket.gethostname()), tree=key(root.resolve()),
                       work=s["work"], session=key(s["owner"]), runtime=s["owner"].split(":")[0],
                       turn=key(turn), kind=kind, seq=len(events), ts=time.time()))


def session_path(root, token):
    return folder(root) / (key(token) + ".json")


def keep(root, s):
    """닫힌 기록을 옆에 남기고 새 일로 넘어간다 — 시작 훅이 이것을 보고 이어받기 전 기록을 끝난 것으로 친다."""
    save(folder(root) / (key((s["owner"], s["work"])) + ".json"), s)


def bind(root, work, token, takeover=False):
    if not valid(token):
        if work.get("continuation"):
            raise ValueError("session UUID required")
        return
    path = session_path(root, token)
    s = read(path)
    wid = work["work_id"]
    if takeover:
        if not work.get("continuation"):
            if not s or s["work"] != s["temp"]:
                return
            if not work.get("approval", {}).get("plan_sha256"):
                raise ValueError("missing approval")
            bind(root, work, token)
            return
        if s and s["work"] != wid:
            if not s.get("closed"):
                raise ValueError(f"이 세션은 다른 work 의 이어가기 기록을 쥐고 있다({s['work']}) — 그것을 닫거나 새 세션에서 이어받는다")
            keep(root, s)
        if not re.fullmatch(r"[0-9a-f]{64}\.json", work["continuation"]):
            raise ValueError("invalid state reference")
        s = read(folder(root) / work["continuation"])
        if not s or s["generation"] != work["generation"] or s["work"] != wid:
            raise ValueError("inconsistent owner generation")
    elif not s or s.get("work") not in (wid, s.get("temp")):
        return
    if s["work"] == wid and not takeover and s["receipt"] != work["approval"]["plan_sha256"]:
        raise ValueError("new PLAN entry required")
    new = s["work"] != wid
    reapproved = not new and s["receipt"] != work["approval"]["plan_sha256"]
    s.update(owner=token, work=wid, generation=uuid.uuid4().hex,
             receipt=work["approval"]["plan_sha256"])
    if new:
        s["wait"] = {}
        record(root, s, "approved")
    elif reapproved:  # 옛 계획서로 낸 증거로 닫지 못하게 하고, 승인을 기다리던 보류만 푼다
        s["proof"] = {}
        s["wait"] = {step: why for step, why in s["wait"].items() if why != "approval"}
        record(root, s, "approved")
    elif takeover:
        record(root, s, "takeover")
    work.update(owner_session_uuid=token, continuation=path.name,
                generation=s["generation"], plan_entry=s["temp"])
    save(path, s)


def close(root, path, s, kind="closed"):
    """기록을 닫는다 — 주인 세션은 다음 계획에 들어갈 수 있다. 접은 work(`cancel`)는 남은 보류도 함께 끝나고, 집계가 완료로 세지 않는다."""
    s["closed"] = time.time()
    if kind == "cancel":
        s.update(cancelled=False, uncertain=False, wait={})
    record(root, s, kind)
    save(path, s)


def leftover(s, token):
    """기록에 남은 보류와 푸는 명령, 없으면 빈 문자열. 인수해도 지워지지 않아 이어받은 세션이 확인하고 푼다."""
    found = [name for flag, name in (("cancelled", "명시 중단"), ("uncertain", "확인 안 된 사용자 발화")) if s.get(flag)]
    commands = ["resume"] if found else []
    for step, why in s.get("wait", {}).items():
        found.append(f"{step} 대기({why})")
        commands.append("answer --step " + ('"*"' if step == "*" else step))
    if not found:
        return ""
    return ("보류: " + " · ".join(found) + " — 계획서 진행 로그와 사용자 말로 풀렸는지 확인한 뒤 "
            + " · ".join(f"`harness_stop.py {command} --root . --session {token}`" for command in commands))


def assess(root, s):
    import harness_work_state as h
    if s["tree"] != key(root.resolve()):
        return "hold", "tree", []
    if s["cancelled"]:
        return "allow", "cancelled", []
    if s.get("uncertain"):
        return "hold", "unknown", []
    if s["work"] == s["temp"]:
        return ("allow", "PLAN", []) if s["wait"] else ("continue", "PLAN", ["plan"])
    state = read(root / ".harness/work.json")
    w = state.get("works", {}).get(s["work"], {})
    if w.get("owner_session_uuid") != s["owner"] or w.get("generation") != s["generation"]:
        return "hold", "owner", []
    if w.get("work_id") != s["work"]:
        return "hold", "owner", []
    if w.get("status") == "dropped" and s.get("closed"):
        return "allow", "closed", []
    if w.get("status") == "completed" and s.get("closed"):
        candidate, _ = h.chain_next(root, w, state)
        if candidate and candidate.get("stop_points"):
            return "allow", "designated", []
        if candidate and not s["wait"]:
            for nxt in state["works"].values():
                if nxt.get("milestone_id") == candidate["milestone_id"]:
                    marker = root / ".harness/handoff" / (nxt["work_id"] + ".started")
                    if marker.is_file() and marker.stat().st_mtime >= s["closed"]:
                        return "allow", "started", []
            return "continue", "DONE", ["chain"]
        return "allow", "closed", []
    plan = h.resolve_repo_path(root, w.get("plan_path"))
    if (not plan or not plan.resolve().is_relative_to(root.resolve()) or h.approval_errors(w, plan)
            or w["approval"]["plan_sha256"] != s["receipt"] or w.get("status") != "active"):
        return "hold", "approval", []
    if w.get("stop_reason") or "*" in s["wait"]:
        return "hold", "boundary", []
    checklist = h.get_plan_checklist(plan)
    if not checklist.total:
        return "hold", "missing", []
    if not checklist.remaining:
        for name in ("verify", "audit"):
            if name in s["proof"]:
                path = root / ".harness/continuation" / (s["proof"][name] + ".proof")
                if not path.exists() or key(path.read_bytes()) != s["proof"][name]:
                    return "hold", "missing", []
        return "continue", "DONE", [x for x in ("verify", "audit", "close") if x not in s["proof"]]
    text = plan.read_text("utf8")
    leaves = re.findall(r"(?m)^- \[([ xX])\] \*\*(step-[\w.-]+).*?$([\s\S]*?)(?=^- \[|^## |\Z)", text)
    dropped = h.excluded_steps(text)
    done = {i for mark, i, _ in leaves if mark.lower() == "x"} | set(dropped)
    ready = []
    for mark, i, body in leaves:
        deps = re.search(r"Dependencies:\s*([^\n]+)", body)
        if mark == " " and i not in dropped and deps and i not in s["wait"]:
            ids = set(re.findall(r"step-[\w.-]+", deps[1]))
            if deps[1].strip().lower() == "none" or (ids and ids <= done):
                ready.append(i)
    return ("continue" if ready else "hold"), "RUN", ready


def observe_end(root, token, event, *, transcript=None, session_end=False):
    """Only the runtime SessionEnd adapter or a matching Codex turn can attest."""
    if not valid(token) or not event or not session_path(root, token).exists():
        return False
    runtime, sid = token.split(":")
    if runtime == "codex":
        base = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")) / "sessions"
        if not transcript:
            return False
        path = Path(transcript).resolve()
        if not path.is_relative_to(base.resolve()) or not path.name.endswith(sid + ".jsonl"):
            return False
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 262144))
            for line in stream:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                payload = row.get("payload") or {}
                if (row.get("type") == "event_msg" and payload.get("type") == "task_complete"
                        and payload.get("turn_id") == event):
                    break
            else:
                return False
    elif not session_end:
        return False
    with lock(root):
        path = session_path(root, token)
        s = read(path)
        if s.get("owner") != token or s.get("tree") != key(root.resolve()):
            return False
        if any(e["kind"] == "ended" and e["turn"] == key(event) for e in s["events"]):
            return False
        record(root, s, "ended", event)
        save(path, s)
        return True


def run(root, token, action, event="", step="", evidence=None):
    if not valid(token):
        return dict(decision="allow", phase="outside")
    if action != "enter" and not session_path(root, token).exists():
        return dict(decision="allow", phase="outside")
    with lock(root):
        path = session_path(root, token)
        s = read(path)
        if action == "enter" and (not s or s.get("closed")):
            if s:
                keep(root, s)
            temp = uuid.uuid4().hex
            s = dict(owner=token, tree=key(root.resolve()), temp=temp, work=temp,
                     events=[], wait={}, proof={}, cancelled=False, seen=[], budget={}, total=0)
            record(root, s, "enter")
        if not s or s["owner"] != token:
            return dict(decision="allow", phase="outside")
        decision, phase, ready = assess(root, s)
        if phase in ("owner", "tree") or (phase in ("approval", "missing") and action not in ("cancel", "unknown")):
            return dict(decision="hold", phase=phase)
        proof = None
        if evidence:
            file = (root / evidence).resolve()
            if file.is_relative_to(root.resolve()) and file.is_file() and file.stat().st_size:
                proof = key(file.read_bytes())
        if event and action in ("cancel", "unknown", "input", "status", "limit") and any(
                e["kind"] == action and e["turn"] == key(event) for e in s["events"]):
            return dict(decision="allow", phase="duplicate")
        if action == "unknown":
            s["uncertain"] = True
            record(root, s, action, event)
        elif action == "cancel":
            s["cancelled"] = True
            record(root, s, action, event)
        elif action == "resume":
            s.pop("uncertain", None)
            s["cancelled"] = False
            record(root, s, "human_resume")
        elif action == "wait" and (step in ready or step == "*"):
            s["wait"][step] = event if event in ("approval", "risk", "secret", "authority", "blocked") else "decision"
        elif action == "answer":
            s.pop("uncertain", None)
            s["wait"].pop(step, None)
        elif action in ("verify", "audit", "progress", "failure") and proof:
            if action in ("verify", "audit") and phase != "DONE":
                raise ValueError("not DONE")
            if action in ("verify", "audit"):
                report = json.loads(file.read_text("utf8"))
                if (report.get("work") != s["work"] or report.get("kind") != action
                        or report.get("receipt") != s["receipt"] or report.get("passed") is not True
                        or not report.get("checks")):
                    raise ValueError("missing passing evidence")
                proof_data = json.dumps(dict(work=s["work"], kind=action, receipt=s["receipt"],
                                             checks=key(report["checks"]), passed=True)).encode()
                proof = key(proof_data)
                (folder(root) / (proof + ".proof")).write_bytes(proof_data)
            if s["proof"].get(action) != proof:
                s["proof"][action] = proof
                record(root, s, "failure" if action == "failure" else "progress", proof)
        elif action in ("status", "input", "limit"):
            record(root, s, action, event)
        decision, phase, ready = assess(root, s)
        cause = key((phase, ready[:1], sorted(s["proof"].items())))
        if decision == "continue" and (s["total"] >= TOTAL or
                (action not in ("inspect", "progress", "verify", "audit") and s["budget"].get(cause, 0) >= PER_CAUSE)):
            decision = "hold"
        if action in ("stop", "shadow"):
            if not event or key(event) in s["seen"]:
                return dict(decision="allow", phase="duplicate")
            s["seen"].append(key(event))
            record(root, s, "attempt", event)
            if decision == "continue":
                s["budget"][cause] = s["budget"].get(cause, 0) + 1
                s["total"] += 1
                record(root, s, "blocked" if action == "stop" else "shadow", event)
            elif decision == "hold":
                record(root, s, "limit" if ready else "boundary", event)
            else:
                record(root, s, "allowed", event)
        if action != "inspect":
            save(path, s)
        return dict(decision=decision, phase=phase, ready=ready, wait=list(s["wait"]),
                    reasons=s["wait"], total=s["total"], work=s["work"])


def guidance(result):
    """Describe only the current boundary, never carry a previous wait forward."""
    phase = result["phase"]
    if result["decision"] == "continue" and result.get("ready"):
        step = result["ready"][0]
        if phase in ("RUN", "DONE"):
            return f"현재 승인된 작업 {phase} {step} 진행. 현황 답변 뒤에도 이 단계를 수행하세요. "
        return "PLAN 계획 작성을 계속하세요. 구현은 승인 후에만 가능합니다. "
    if phase == "cancelled":
        return "명시적 중단 상태입니다. 재개 요청 전에는 실행하지 마세요. "
    if result.get("wait") or result["decision"] == "hold":
        return "현재 대기 사유를 확인하고 해소 전에는 해당 작업을 보류하세요. "
    return "진행할 하네스 단계가 없습니다. "


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices="enter inspect stop shadow cancel resume wait answer verify audit progress failure status input unknown limit".split())
    p.add_argument("--root", type=Path, default=Path.cwd())
    p.add_argument("--session", required=True)
    for name in ("event", "step", "evidence"):
        p.add_argument("--" + name, default="")
    print(json.dumps(run(token=(a := p.parse_args()).session, root=a.root.resolve(),
                         action=a.action, event=a.event, step=a.step, evidence=a.evidence)))


if __name__ == "__main__":
    main()
