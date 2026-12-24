import json
import os
from pathlib import Path
import socket
import sys
import pytest
import psutil

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"bin"))
import resources as r


def test_listening_only_reports_the_requested_tcp_listener():
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        port = server.getsockname()[1]
        assert not r.listening(port)
        server.listen()
        assert r.listening(port) == {os.getpid()}


@pytest.fixture
def store(tmp_path):
    return r.Store(tmp_path / "ledger.json", tmp_path, "codex:one", "work-a", psutil.Process())


def test_capture_unmarked_and_failed(store):
    assert not r.owned(psutil.Process(), "not-generated")
    with pytest.raises(OSError) as caught:
        store.launch("server", ["does-not-exist-m36"])
    assert str(caught.value) == "전용 서버 시작 실패 — 실행 파일을 찾지 못했다: does-not-exist-m36"
    assert store.rows() == []


def test_listening_asks_lsof_on_mac(monkeypatch):
    """맥의 psutil 은 관리자 권한이 없으면 포트 표를 못 읽는다."""
    asked = []

    def lsof(out, err="", code=0):
        def run(command, **_):
            asked.append(command)
            return r.subprocess.CompletedProcess(command, code, out, err)
        return run

    def denied(*_, **__):
        raise psutil.AccessDenied
    monkeypatch.setattr(r.sys, "platform", "darwin")
    monkeypatch.setattr(r.psutil, "net_connections", denied)
    monkeypatch.setattr(r.subprocess, "run", lsof("812\n907\n"))
    assert r.listening(5173) == {812, 907}
    assert "-iTCP:5173" in asked[0] and "-sTCP:LISTEN" in asked[0]
    monkeypatch.setattr(r.subprocess, "run", lsof("", code=1))          # 듣는 것이 없으면 lsof 는 1 로 끝난다
    assert r.listening(5173) == set()
    monkeypatch.setattr(r.subprocess, "run", lsof("", "lsof: 못 읽음", 1))
    with pytest.raises(RuntimeError, match="못 읽음"):                   # 못 본 것을 「비었다」로 읽지 않는다
        r.listening(5173)


@pytest.mark.parametrize("kind,head", [("server", "전용 서버"), ("emulator", "전용 에뮬레이터"),
                                       ("model", "전용 모델 서버")])
def test_missing_executable_starts_nothing(store, monkeypatch, kind, head):
    def forbidden(*args, **kwargs):
        raise AssertionError("프로세스를 띄우면 안 된다")
    monkeypatch.setattr(r.subprocess, "Popen", forbidden)
    with pytest.raises(OSError) as caught:
        store.launch(kind, ["./no-such/m36-tool"], port=55001)
    assert str(caught.value) == head + " 시작 실패 — 실행 파일을 찾지 못했다: ./no-such/m36-tool"
    assert store.rows() == []


@pytest.mark.skipif(os.name != "nt", reason="Windows 실행 오류")
def test_start_failure_reports_reason(store, tmp_path):
    import ctypes
    broken = tmp_path / "broken-m36.exe"
    broken.write_bytes(b"")  # 빈 실행 파일은 WinError 193
    with pytest.raises(OSError) as caught:
        store.launch("server", [str(broken), "not-a-real-credential"])
    message = str(caught.value)
    assert message.startswith("전용 서버 시작 실패 — OSError: [WinError 193] ")
    # FormatError 는 이 PC 언어의 원문이다. %1 자리를 뺀 뒷부분이 안 깨지고 와야 한다.
    assert ctypes.FormatError(193).strip().rstrip(".").split("%1")[-1] in message
    assert store.rows() == []
    ledger = store.path.read_text(encoding="utf8") if store.path.exists() else "[]"
    assert json.loads(ledger) == []


def marked(marker):
    found, began = [], psutil.Process().create_time()
    for proc in psutil.process_iter():
        try:                            # 시험이 켠 것은 시험보다 나중에 태어났다 — 1,000개의 환경을 다 읽으면 바쁜 PC 에서 수십 초가 걸린다
            if proc.create_time() >= began and proc.environ().get(r.MARKER) == marker:
                found.append(proc)
        except (psutil.Error, OSError):
            continue
    return found


@pytest.mark.skipif(os.name != "nt", reason="Windows 배치 파일")
@pytest.mark.parametrize("command", ["m36-serve", "./tools dir/m36-serve"])
def test_batch_file_without_extension(store, tmp_path, monkeypatch, command):
    tools = tmp_path / "tools dir"
    tools.mkdir()
    (tools / "m36-serve.cmd").write_text(
        f'@"{sys.executable}" -m http.server %1 --bind 127.0.0.1\n', encoding="mbcs")
    # 확장자 없는 sh 스크립트가 옆에 있어도(node_modules/.bin 모양) .cmd 를 골라야 한다.
    (tools / "m36-serve").write_text("#!/bin/sh\n", encoding="ascii")
    if command == "m36-serve":
        monkeypatch.setenv("PATH", str(tools) + os.pathsep + os.environ["PATH"])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    entry = store.launch("server", [command, str(port)], port=port)
    try:
        assert r.wait_until(lambda: r.listening(port), 20)
        assert len(store.rows()[0]["members"]) >= 3  # 호스트, cmd.exe, python
        assert store.close()[0]["state"] == "closed"
        assert not r.listening(port)
        assert marked(entry["marker"]) == []
    finally:
        for proc in marked(entry["marker"]):
            proc.kill()


def test_capture_private_child(store):
    import time
    token = "test-marker-" + str(time.monotonic_ns())
    entry = store.launch("server", [sys.executable, "-c",
        "import subprocess,sys;subprocess.run([sys.executable,'-c','import time;time.sleep(5)'])",token])
    assert token not in store.path.read_text()
    assert r.same(entry["process"])
    until = time.monotonic()+4
    expected = 3 if entry.get("job") else 2
    while len(store.rows()[0]["members"]) < expected and time.monotonic()<until:
        time.sleep(.2)
    assert len(store.rows()[0]["members"]) == expected
    assert not r.same(dict(entry["process"], birth=0))


@pytest.mark.skipif(os.name != "nt", reason="작업 묶음은 Windows 에만 있다")
def test_runaway_server_stops_at_the_process_limit(store, monkeypatch):
    """보조 프로세스를 끝없이 만드는 서버가 PC 의 메모리를 다 쓰지 못한다."""
    import time
    monkeypatch.setattr(r, "MAX_PROCESSES", 6)
    row = store.launch("server", [sys.executable, "-c", """
import subprocess, sys, time
kids = []
for _ in range(20):
    try:
        kids.append(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"]))
    except OSError:
        pass
open("done.txt", "w").write(str(len(kids)))
time.sleep(30)
"""])
    try:
        until = time.monotonic() + 15
        while not (store.root / "done.txt").exists() and time.monotonic() < until:
            time.sleep(.1)
        made = int((store.root / "done.txt").read_text())
        assert 0 < made < 6 and len(r.job_members(row)) == 6         # 호스트 · 서버 · 그 자식들
    finally:
        for pid in r.job_members(row):
            psutil.Process(pid).kill()


def test_transfer_requires_dead_owner_and_continuity(store):
    other = r.Store(store.path, store.root, "claude:two", "work-a", psutil.Process())
    store.launch("server", [sys.executable,"-c","import time;time.sleep(4)"])
    assert not other.transfer(store.session)
    with store.edit() as rows:
        rows[0]["owner"]["birth"] = 0
    other.work="work-b"
    assert not other.transfer(store.session)
    other.work="work-a"
    assert other.transfer(store.session)
    assert not other.transfer(store.session)
    assert not store.rows()
    assert other.rows()[0]["session"] == "claude:two"


def test_close_guard(store):
    store.launch("server", [sys.executable,"-c","import time;time.sleep(6)"])
    assert store.close(checkpoint=True) == []
    with store.edit() as rows:
        rows[0]["keep"]=True
    assert store.close()[0]["state"]=="preserved"
    with store.edit() as rows:
        rows[0]["keep"]=False
        rows[0]["shared"]=True
    assert store.close()[0]["state"]=="preserved"
    with store.edit() as rows:
        rows[0]["shared"]=False
        rows[0]["marker"]="wrong"
    assert store.close()[0]["state"]=="unverified"


@pytest.mark.skipif(os.name != "nt", reason="열린 파일을 못 바꾸는 것은 Windows 뿐이다")
def test_ledger_write_waits_for_a_short_reader(store, monkeypatch):
    """훅은 잠금 없이 장부를 잠깐 읽는다. 그 순간 바꿔치기가 거부돼 방금 띄운 서버가 장부에서 빠지면 안 된다."""
    store.path.write_text("[]", encoding="utf8")
    reader = store.path.open(encoding="utf8")
    monkeypatch.setattr(r.time, "sleep", lambda _s: reader.close())  # 한 번 거부된 뒤에야 읽기가 끝난다
    with store.edit() as rows:
        rows.append({"session": "claude:x"})
    assert reader.closed
    assert json.loads(store.path.read_text(encoding="utf8")) == [{"session": "claude:x"}]


@pytest.mark.skipif(os.name != "nt", reason="열린 파일을 못 바꾸는 것은 Windows 뿐이다")
def test_ledger_write_gives_up_on_a_stuck_reader(store, monkeypatch):
    monkeypatch.setattr(r, "SWAP_SECONDS", .2, raising=False)
    store.path.write_text("[]", encoding="utf8")
    with store.path.open(encoding="utf8"), pytest.raises(PermissionError):
        with store.edit() as rows:
            rows.append({"session": "claude:x"})
    assert sorted(p.name for p in store.path.parent.iterdir()) == ["ledger.json", "ledger.lock"]  # 임시 파일을 남기지 않는다


def test_live_relay_requires_both_sessions(store):
    other = r.Store(store.path,store.root,"claude:two",store.work,psutil.Process())
    store.launch("server", [sys.executable,"-c","import time;time.sleep(30)"])
    pids = [store.rows()[0]["process"]["pid"]]
    assert not store.relay(other.session,pids,accept=True)
    assert other.relay(store.session,pids)
    assert not other.rows()
    assert not store.relay("claude:wrong",pids,accept=True)
    assert not store.relay(other.session,pids+[0],accept=True)
    assert not other.rows()
    assert store.relay(other.session,pids,accept=True)
    assert not store.rows()
    assert other.close()[0]["state"]=="closed"


@pytest.mark.skipif(os.name=="nt", reason="SIGINT 무시 상속은 맥·리눅스 이야기다")
def test_server_started_from_a_background_shell_still_closes(store):
    # 셸은 `명령 &` 의 SIGINT 를 무시로 바꾸고, 그 상태는 자식에게 물려진다
    import signal
    before = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        store.launch("server", [sys.executable,"-c","import time;time.sleep(60)"])
    finally:
        signal.signal(signal.SIGINT, before)
    assert store.close()[0]["state"]=="closed"


def test_missing_runtime_says_how_to_call_again(monkeypatch):
    # Git Bash 의 timeout 은 부모가 먼저 사라져, 조상을 따라가도 런타임이 없다
    monkeypatch.setattr(r, "ancestors", lambda: iter(()))
    with pytest.raises(RuntimeError, match="timeout 으로 감쌌으면 빼고 다시"):
        r.runtime_owner("claude")


def test_active_file_lists_sessions_that_still_hold_something(tmp_path):
    """명령마다 도는 훅이 290KB 장부 대신 읽는 목록 — 다 닫은 세션이 남으면 그 세션은 명령마다 파이썬을 띄운다."""
    ledger = tmp_path/"resources.json"
    ledger.write_text(json.dumps([dict(session="claude:done", state="closed"), dict(session="claude:gone", state="gone"),
                                  dict(session="claude:both", state="closed"), dict(session="claude:both", state="started")]), encoding="utf8")
    names = lambda: (tmp_path/"active").read_text(encoding="utf8").split()
    store = r.Store(ledger, tmp_path, "codex:one", "w", psutil.Process())
    with store.edit():
        pass                                    # 장부가 그대로여도 목록이 없으면 만든다
    assert names() == ["claude:both"]
    with store.edit() as rows:
        rows.append(dict(session="codex:one", state="failed"))      # 못 닫은 것은 아직 쥐고 있는 것이다
    assert names() == ["claude:both", "codex:one"]
    with store.edit() as rows:
        for row in rows:
            row["state"] = "closed"
    assert names() == []


def test_finished_rows_are_not_looked_at_again(store, monkeypatch):
    mine = dict(root=str(store.root), session=store.session, work=store.work, owner=store.owner)
    with store.edit() as rows:
        rows += [dict(mine, n=1, state="closed"), dict(mine, n=2, state="started"), dict(mine, n=3, state="gone")]
    seen = []
    monkeypatch.setattr(r, "refresh", lambda row, kids: seen.append(row["n"]))
    assert [row["n"] for row in store.rows()] == [1, 2, 3] and seen == [2]


@pytest.mark.skipif(os.name != "nt", reason="Windows 의 부모 찾기만 프로세스 표를 통째로 읽는다")
def test_ancestors_read_the_process_table_once(monkeypatch):
    """psutil 의 parents() 는 조상마다 표를 다시 읽어 명령마다 CPU 0.5초를 썼다(2026-12-24 실측)."""
    from psutil import _pswindows as low
    want = [p.pid for p in psutil.Process().parents()]
    real, reads = low.ppid_map, []
    for place, name in ((low, "ppid_map"), (psutil, "_ppid_map")):
        monkeypatch.setattr(place, name, lambda: reads.append(1) or real())
    assert [p.pid for p in r.ancestors()] == want and len(want) > 1
    assert len(reads) == 1


def test_observation_reads_the_process_table_once(store, monkeypatch):
    """표를 한 번 읽는 데 CPU 60ms 다. 쥔 프로세스마다 다시 읽어 28줄을 쥔 세션은 명령마다 4.6초를 썼다(2026-12-24 실측)."""
    tree = "import subprocess,sys;subprocess.run([sys.executable,'-c','import time;time.sleep(600)'])"
    entries = [store.launch("server", [sys.executable, "-c", tree]) for _ in range(2)]
    try:
        most = 3 if os.name == "nt" else 2                  # Windows 는 호스트 · python · 그 자식, 맥은 python · 그 자식
        assert r.wait_until(lambda: all(len(marked(e["marker"])) >= most for e in entries), 20)
        host = psutil.Process(entries[0]["process"]["pid"])
        assert {p.pid for p in r.below(host, r.family())} == {p.pid for p in host.children(recursive=True)}
        real, reads = psutil._ppid_map, []
        for place, name in ((psutil, "_ppid_map"), (psutil._psplatform, "ppid_map")):       # 뒤의 것은 Windows 에만 있다
            if hasattr(place, name):
                monkeypatch.setattr(place, name, lambda: reads.append(1) or real())
        rows = store.rows()
        assert len(reads) == 1
        for entry, row in zip(entries, rows):
            assert {p.pid for p in marked(entry["marker"]) if p.name().lower() not in ("conhost.exe", "openconsole.exe")} <= {m["pid"] for m in row["members"]}
    finally:
        monkeypatch.undo()
        assert [row["state"] for row in store.close()] == ["closed", "closed"]


@pytest.mark.skipif(os.name != "nt", reason="Windows 잠금")
def test_waiting_lock_keeps_trying_past_ten(tmp_path, monkeypatch):
    # msvcrt 의 기다리는 잠금은 1초씩 열 번에서 포기한다. 서버 여럿을 한꺼번에 띄우면 뒤의 것이 장부를 못 쥐고 죽었다
    import msvcrt
    real, tries = msvcrt.locking, []

    def busy(fd, mode, size):
        tries.append(mode)
        if len(tries) <= 15:
            raise OSError(36, "Resource deadlock avoided")
        return real(fd, mode, size)
    monkeypatch.setattr(msvcrt, "locking", busy)
    with r.locked(tmp_path / "ledger.json"):
        assert len(tries) == 16


@pytest.mark.skipif(os.name != "nt", reason="Windows 잠금")
def test_waiting_lock_gives_up_in_the_end(tmp_path, monkeypatch):
    import msvcrt

    def busy(*args):
        raise OSError(36, "Resource deadlock avoided")
    monkeypatch.setattr(msvcrt, "locking", busy)
    monkeypatch.setattr(r, "LOCK_SECONDS", .2, raising=False)
    with pytest.raises(OSError) as caught:
        with r.locked(tmp_path / "ledger.json"):
            pass
    assert not isinstance(caught.value, r.Busy)
