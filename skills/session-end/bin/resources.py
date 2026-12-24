"""Track only processes started here. No command lines, environments or tool text on disk."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

import psutil
import scratch

HOME = Path.home()/".local"/"state"/"agent-resources"
LEDGER = HOME/"resources.json"
MARKER = "ASKEWLY_RESOURCE_ID"
SWAP_SECONDS = 3
LOCK_SECONDS = 120
MAX_PROCESSES = 200      # 서버 하나가 거느릴 수 있는 프로세스 수. 넘으면 Windows 가 새로 만들기를 거절한다
DONE = ("closed", "gone")


def identity(proc):
    return {"pid": proc.pid, "birth": proc.create_time()}


def live(key):
    try:
        p = psutil.Process(key["pid"])
        if os.name != "nt" and p.status() == psutil.STATUS_ZOMBIE:      # 끝났는데 부모가 아직 거두지 않은 것
            return None
        return p if p.create_time() == key["birth"] and p.is_running() else None
    except psutil.NoSuchProcess:
        return None


def same(key):
    return live(key) is not None


def owned(proc, marker):
    return bool(marker) and proc.environ().get(MARKER) == marker and proc.is_running()


# Keep the job handle alive across short-lived launchers. No kill-on-close.
SERVER_HOST = r"""
import ctypes, json, os, signal, subprocess, sys, time, win32api, win32job as job
handle = job.CreateJobObject(None, "m36-" + os.environ["ASKEWLY_RESOURCE_ID"])
order = json.loads(sys.stdin.readline())
# A runaway server once spawned 5,600 helpers and used up all memory of the PC.
rule = job.QueryInformationJobObject(handle, job.JobObjectBasicLimitInformation)
rule["LimitFlags"] |= job.JOB_OBJECT_LIMIT_ACTIVE_PROCESS
rule["ActiveProcessLimit"] = order["most"]
job.SetInformationJobObject(handle, job.JobObjectBasicLimitInformation, rule)
job.AssignProcessToJobObject(handle, win32api.GetCurrentProcess())
# Background shells can pass down the Windows ignore-Ctrl+C flag.
if not ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False):
    raise ctypes.WinError()
signal.signal(signal.SIGINT, lambda *_: None)
try:
    child = subprocess.Popen(order["argv"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
except Exception as exc:
    # json.dumps keeps the line ASCII, so localized messages survive any code page.
    print(json.dumps({"error": type(exc).__name__ + ": " + str(exc)}), flush=True)
    raise SystemExit(1)
print(child.pid, flush=True)
while len(job.QueryInformationJobObject(handle, job.JobObjectBasicProcessIdList)) > 1:
    time.sleep(.25)
"""


def executable(command, root, env):
    """Popen ignores PATHEXT, so find the actual file (.cmd, .bat) before starting it."""
    if os.path.isabs(command) and os.path.isfile(command):
        return command
    nested = os.path.dirname(command)
    target = os.path.join(root, command) if nested else command
    found = shutil.which(target, path=env.get("PATH"))
    if not found and nested and os.path.isfile(target):
        found = target  # it exists: let Popen say why it cannot run
    return os.path.abspath(found) if found else None


def job_members(row):
    if not row.get("job"):
        return []
    import win32job as job
    import pywintypes
    try:
        handle = job.OpenJobObject(job.JOB_OBJECT_QUERY, False, "m36-" + row["marker"])
        return job.QueryInformationJobObject(handle, job.JobObjectBasicProcessIdList)
    except pywintypes.error as exc:
        if exc.winerror == 2:
            return []
        raise OSError("전용 작업 그룹 확인 실패") from exc


def family():
    """부모 번호 → 자식 번호들. 표 한 번이 CPU 60ms(프로세스 1,000개)인데 psutil 의 children() 은 부를 때마다 다시 읽는다."""
    kids = {}
    for pid, parent in psutil._ppid_map().items():
        kids.setdefault(parent, []).append(pid)
    return kids


def below(proc, kids):
    """proc 아래에서 도는 것 모두 — children(recursive=True) 와 같고, 표는 받아 쓴다."""
    found, seen, stack = [], set(), [proc.pid]
    while stack:
        pid = stack.pop()
        if pid in seen:
            continue            # 표를 읽는 사이 번호가 다시 쓰이면 고리가 생길 수 있다
        seen.add(pid)
        for number in kids.get(pid, ()):
            try:
                child = psutil.Process(number)
                if proc.create_time() <= child.create_time():
                    found.append(child)
                    stack.append(number)
            except psutil.NoSuchProcess:
                continue
    return found


def refresh(row, kids=None):
    """Never adopt an unrelated process merely because its PID or port matches."""
    for pid in job_members(row):
        try:
            member = psutil.Process(pid)
            if identity(member) not in row["members"] and owned(member, row["marker"]):
                row["members"].append(identity(member))
        except psutil.NoSuchProcess:
            continue
    kids = family() if kids is None else kids
    for key in list(row["members"]):
        try:
            p = live(key)
            if p and owned(p, row["marker"]):
                for child in below(p, kids):
                    if identity(child) not in row["members"] and child.name().lower() not in {"conhost.exe", "openconsole.exe"} and owned(child, row["marker"]):
                        row["members"].append(identity(child))
        except (psutil.Error, OSError):
            continue


class Busy(OSError):
    """다른 세션이 장부를 쥐고 있고, 부른 쪽은 기다리지 않기로 했다."""


def seize(f, wait):
    """msvcrt 의 기다리는 잠금은 1초씩 열 번에서 포기한다. 서버 여럿을 한꺼번에 띄우면 차례가 그보다 늦게 와서 직접 되풀이한다."""
    import msvcrt
    until = time.monotonic() + LOCK_SECONDS
    while True:
        try:
            return msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            if not wait or time.monotonic() > until:
                raise
            time.sleep(.05)


@contextmanager
def locked(path, wait=True):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a+b") as f:
        f.seek(0)
        try:
            if os.name == "nt":
                seize(f, wait)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if wait:
                raise
            raise Busy("장부를 다른 세션이 쥐고 있다") from exc
        yield


def swap(temp, path):
    """누가 파일을 읽는 순간 Windows 는 바꿔치기를 거부한다. 명령 훅이 잠금 없이 잠깐씩 읽으므로 다시 해 본다."""
    until = time.monotonic() + SWAP_SECONDS
    while True:
        try:
            return os.replace(temp, path)
        except PermissionError:
            if time.monotonic() > until:
                os.unlink(temp)
                raise
            time.sleep(.02)


def write(path, text):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf8", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    swap(f.name, path)


class Store:
    def __init__(self, path, root, session, work, owner):
        self.path, self.root = Path(path), Path(root).resolve()
        self.session, self.work, self.owner = session, work, identity(owner)
        if not session or not work:
            raise ValueError("세션과 작업 ID가 필요합니다")

    @contextmanager
    def edit(self, wait=True):
        with locked(self.path, wait):
            old = self.path.read_text(encoding="utf8") if self.path.exists() else "[]"
            rows = json.loads(old)
            yield rows
            data = json.dumps(rows, ensure_ascii=False)
            if old != data:
                write(self.path, data)
            # 명령마다 도는 훅은 커진 장부 대신 이 목록만 읽는다 — 아직 쥐고 있는 것이 있는 세션, 한 줄에 하나
            active = self.path.with_name("active")
            names = "".join(name + "\n" for name in sorted({row["session"] for row in rows if row.get("state") not in DONE}))
            if not active.exists() or active.read_text(encoding="utf8") != names:
                write(active, names)

    def matches(self, row):
        return (row["root"] == str(self.root) and row["session"] == self.session
                and row["work"] == self.work and row["owner"] == self.owner)

    def rows(self, wait=True):
        with self.edit(wait) as records:
            mine = [r for r in records if self.matches(r)]
            held = [row for row in mine if row["state"] not in DONE]
            kids = family() if held else {}
            for row in held:
                refresh(row, kids)
            return mine


    def transfer(self, previous):
        """Take only an explicitly continued task whose runtime is gone."""
        moved = []
        with self.edit() as rows:
            for row in rows:
                if (row["session"] != previous or row["root"] != str(self.root)
                        or row["work"] != self.work or row["keep"] or row["shared"]
                        or row["state"] in ("closed", "gone") or same(row["owner"])):
                    continue
                refresh(row)
                active = [p for k in row["members"] if (p := live(k))]
                if not active or not all(owned(p, row["marker"]) for p in active):
                    continue
                row.pop("request", None)
                row.update(session=self.session, owner=self.owner, previous=previous, state="reused")
                moved.append(public(row))
        return moved

    def relay(self, peer, pids, *, accept=False):
        """Validate the entire requested set before moving any ownership."""
        wanted = set(pids)
        if self.session == peer or not wanted or len(wanted) != len(pids):
            return []
        with self.edit() as rows:
            selected = []
            for row in rows:
                if (row["process"]["pid"] not in wanted or row["root"] != str(self.root)
                        or row["work"] != self.work or row["keep"] or row["shared"]
                        or row["state"] in ("gone","closed") or not same(row["process"])):
                    continue
                if accept:
                    target = row.get("request")
                    if not self.matches(row) or not target or target["session"] != peer or not same(target["owner"]):
                        continue
                    refresh(row)
                    if stop(row, True) != "would-close":
                        continue
                elif row["session"] != peer or not same(row["owner"]):
                    continue
                selected.append(row)
            if len(selected) != len(wanted) or {r["process"]["pid"] for r in selected} != wanted:
                return []
            for row in selected:
                if accept:
                    row.update(previous=self.session, state="reused", **row.pop("request"))
                else:
                    row["request"] = dict(session=self.session, owner=self.owner)
            return [public(row) for row in selected]

    def close(self, checkpoint=False, *, preview=False, preserve_data=False):
        if checkpoint:
            return []
        report = []
        with self.edit() as rows:
            for row in rows:
                if not self.matches(row):
                    continue
                if row["state"] in {"gone","closed"}:
                    report.append(public(row))
                    continue
                try:
                    refresh(row)
                    state = stop(row, preview)
                except (OSError, psutil.Error, ValueError, subprocess.SubprocessError):
                    state = "unverified"
                if not preview:
                    row["state"] = state
                    if "scratch" in row and state in ("closed", "gone"):
                        row["storage"] = scratch.finish(row["scratch"], state == "closed" and not preserve_data)
                report.append(dict(public(row), state=state))
        return report

    def launch(self, kind, argv, *, keep=False, **details):
        marker = secrets.token_hex(24)
        env = dict(os.environ, **{MARKER: marker})
        if kind == "emulator" and details.get("avd_home"):
            env["ANDROID_AVD_HOME"] = details["avd_home"]
        if kind=="model":
            env.update(OLLAMA_HOST="127.0.0.1:"+str(details["port"]),OLLAMA_NO_CLOUD="1")
        failed = {"server": "전용 서버", "emulator": "전용 에뮬레이터",
                  "model": "전용 모델 서버"}[kind] + " 시작 실패"
        program = executable(argv[0], self.root, env)
        if not program:
            raise OSError(f"{failed} — 실행 파일을 찾지 못했다: {argv[0]}")
        argv = [program, *argv[1:]]
        options = {}
        if os.name == "nt":
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = 0
            options.update(startupinfo=startup, creationflags=subprocess.CREATE_NEW_CONSOLE)
        else:
            import signal
            # `명령 &` 로 불리면 SIGINT 무시가 자식에게 물려져 닫을 때 보내는 신호를 못 듣는다.
            options.update(start_new_session=True,
                           preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
        with self.edit() as rows:
            if os.name == "nt" and kind == "server":
                child = subprocess.Popen([sys.executable, "-c", SERVER_HOST], cwd=self.root, env=env,
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, **options)
                with child.stdin, child.stdout:
                    child.stdin.write((json.dumps({"argv": argv, "most": MAX_PROCESSES})+"\n").encode("ascii"))
                    child.stdin.flush()
                    line = child.stdout.readline().strip()
                    if not line.isdigit():
                        reason = " — " + json.loads(line)["error"] if line.startswith(b"{") else ""
                        raise OSError(failed + reason)
                details["job"] = True
            else:
                child = subprocess.Popen(argv, cwd=self.root, env=env, stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
            proc = psutil.Process(child.pid)
            row = dict(session=self.session, owner=self.owner, work=self.work, root=str(self.root),
                       marker=marker, process=identity(proc), members=[identity(proc)], kind=kind,
                       keep=keep, shared=False, state="started", **details)
            rows.append(row)
            refresh(row)
        return row


def ancestors():
    """이 프로세스를 부른 것들, 가까운 것부터. Windows 의 parents() 는 조상마다 프로세스 표를 통째로 다시 읽어 한 번만 읽는다."""
    proc = psutil.Process()
    if os.name != "nt":
        yield from proc.parents()
        return
    table = psutil._ppid_map()
    while True:
        try:
            parent = psutil.Process(table[proc.pid])
            if parent == proc or parent.create_time() > proc.create_time():     # 부모가 끝나 번호만 다시 쓰였다
                return
        except (KeyError, psutil.Error):
            return
        yield parent
        proc = parent


def runtime_owner(runtime):
    for parent in ancestors():
        if parent.name().lower().removesuffix(".exe") == runtime:
            return parent
    raise RuntimeError("실행 중인 런타임 프로세스를 확인하지 못했습니다 — "
                       "Git Bash 의 timeout 으로 감쌌으면 빼고 다시 부르세요(감싸면 부모 프로세스를 따라갈 수 없습니다)")


def public(row):
    return {k:v for k,v in row.items() if k != "marker"}

SIGNAL_HELPER = r"""
import sys
if sys.platform!="win32":
    raise SystemExit(1)
# This helper is spawned without a console. Attach to the launcher's isolated one.
import ctypes,json,psutil
from ctypes import wintypes
args=json.load(sys.stdin)
k=ctypes.WinDLL("kernel32",use_last_error=True)
k.FreeConsole()
if not k.AttachConsole(args["pid"]):
    raise SystemExit(2)
buf=(wintypes.DWORD*128)()
count=k.GetConsoleProcessList(buf,len(buf))
if count<2 or count>len(buf):
    raise SystemExit(3)
for pid in buf[:count]:
    if pid==psutil.Process().pid:
        continue
    if psutil.Process(pid).environ().get("ASKEWLY_RESOURCE_ID")!=args["marker"]:
        raise SystemExit(4)
if not k.SetConsoleCtrlHandler(None,True) or not k.GenerateConsoleCtrlEvent(0,0):
    raise SystemExit(5)
print(json.dumps(list(buf[:count])))
"""

def listening(port):
    if sys.platform == "darwin":        # 맥의 psutil 은 관리자 권한이 없으면 AccessDenied 다. lsof 는 내 프로세스만 보여 준다
        found = subprocess.run(["/usr/sbin/lsof", "-nPw", "-t", f"-iTCP:{port}", "-sTCP:LISTEN"],
                               capture_output=True, text=True, timeout=15)
        if found.returncode and found.stderr.strip():
            raise RuntimeError(f"포트 {port} 확인 실패 — {found.stderr.strip()}")
        return {int(pid) for pid in found.stdout.split()}
    return {c.pid for c in psutil.net_connections(kind="tcp")
            if c.status == psutil.CONN_LISTEN and c.laddr.port == port}


def ollama(port, path, payload=None):
    import http.client
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=120)
    try:
        conn.request("GET" if payload is None else "POST", "/api/"+path,
                     None if payload is None else json.dumps(payload), {"Content-Type":"application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("Ollama 응답 오류")
        return json.loads(response.read())
    finally:
        conn.close()


def wait_until(check, timeout):
    deadline = time.monotonic() + timeout
    while True:
        if check():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(.4)


def interrupt(proc, row, signalled=None):
    if not owned(proc, row["marker"]):
        return False
    if os.name == "nt":
        result = subprocess.run([sys.executable, "-c", SIGNAL_HELPER],
            input=json.dumps(dict(pid=proc.pid, marker=row["marker"])), text=True,
            creationflags=subprocess.CREATE_NO_WINDOW, timeout=15, capture_output=True)
        if signalled is not None and result.returncode == 0:
            signalled.update(json.loads(result.stdout))
        return result.returncode == 0
    import signal
    proc.send_signal(signal.SIGINT)
    return True


def stop(row, preview):
    if row["keep"] or row["shared"]:
        return "preserved"
    marker, port = row["marker"], row.get("port")
    members = [p for k in row["members"] if (p := live(k))]
    if not members:
        if job_members(row):
            return "unverified"
        return "gone" if not port or not listening(port) else "unverified"
    if not all(owned(p, marker) for p in members):
        return "unverified"
    def bound():
        pids = listening(port)
        return bool(pids) and pids <= {p.pid for p in members if p.pid in pids and owned(p, marker)}
    if port and not bound():
        return "unverified"
    if preview and row["kind"] == "server":
        return "would-close"
    if row["kind"] == "emulator":
        serial = f"emulator-{port}"
        def emu(*args):
            return subprocess.run(["adb","-s",serial,"emu",*args],
                                  timeout=12, capture_output=True, text=True, check=True).stdout
        if emu("avd","name").splitlines()[:1] != [row["avd"]] or not bound():
            return "unverified"
        if preview:
            return "would-close"
        emu("kill")
    else:
        if row["kind"] == "model":
            if not bound():
                return "unverified"
            models = [m["name"] for m in ollama(port,"ps")["models"]]
            if any(m != row["model"] for m in models):
                return "preserved"
            if preview:
                return "would-close"
            if models:
                if not bound():
                    return "unverified"
                ollama(port,"generate",{"model":row["model"],"stream":False,"keep_alive":0})
                if not wait_until(lambda: bound() and not ollama(port,"ps")["models"], 25):
                    return "failed"
        if row.get("job"):
            signalled = set()
            for proc in members:
                if proc.pid == row["process"]["pid"] or proc.pid in signalled or not proc.is_running():
                    continue
                if not interrupt(proc,row,signalled) and proc.is_running():
                    return "failed"
        elif not interrupt(members[0],row):
            return "failed"
    done = wait_until(lambda: not any(same(k) for k in row["members"]),25)
    return "closed" if done and not job_members(row) and (not port or not listening(port)) else "failed"


def main():
    parser = argparse.ArgumentParser(description="세션 전용 자원 등록·인계·마감")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--work")
    parser.add_argument("--session", help="런타임:세션ID")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("list")
    temp = sub.add_parser("scratch")
    temp.add_argument("--kind", choices=("build", "test", "render"), required=True)
    temp.add_argument("command", nargs=argparse.REMAINDER)
    for cmd in ("request", "release"):
        handoff = sub.add_parser(cmd)
        handoff.add_argument("peer")
        handoff.add_argument("pids", nargs="+", type=int)
    sub.add_parser("transfer").add_argument("previous")
    for cmd in ("keep","share"):
        sub.add_parser(cmd).add_argument("pid",type=int)
    close = sub.add_parser("close")
    close.add_argument("--apply",action="store_true")
    close.add_argument("--checkpoint",action="store_true")
    close.add_argument("--preserve-data", action="store_true")
    for kind in ("server","emulator","model"):
        start = sub.add_parser(kind)
        start.add_argument("--port", type=int,required=kind!="server")
        if kind=="server":
            start.add_argument("command",nargs=argparse.REMAINDER)
        else:
            start.add_argument("name")
            if kind=="emulator":
                start.add_argument("--fresh-config", type=Path)
            if kind=="model":
                start.add_argument("--embedding",action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    if args.action=="list":
        with locked(LEDGER):
            data=json.loads(LEDGER.read_text(encoding="utf8")) if LEDGER.exists() else []
        print(json.dumps([public(x) for x in data if x["root"]==str(root)],ensure_ascii=False))
        return 0
    if not args.work:
        parser.error("--work 필요")
    sid = args.session
    if not sid:
        sid = "codex:"+os.environ["CODEX_THREAD_ID"] if os.environ.get("CODEX_THREAD_ID") else None
    if not sid or sid.partition(":")[0] not in ("codex","claude") or not sid.partition(":")[2]:
        parser.error("--session 런타임:세션ID 필요")
    store = Store(LEDGER,root,sid,args.work,runtime_owner(sid.partition(":")[0]))
    if args.action=="scratch":
        command = args.command[1:] if args.command[:1] == ["--"] else args.command
        if not command:
            parser.error("검증까지 수행하는 명령 필요")
        return scratch.run(store, args.kind, command)
    if args.action=="transfer":
        result = store.transfer(args.previous)
    elif args.action in ("request","release"):
        result = store.relay(args.peer, args.pids, accept=args.action=="release")
    elif args.action=="close":
        result = store.close(checkpoint=args.checkpoint,preview=not args.apply,preserve_data=args.preserve_data)
    elif args.action in ("keep","share"):
        result=[]
        with store.edit() as rows:
            for row in rows:
                if row["root"]==str(root) and row["process"]["pid"]==args.pid and same(row["process"]):
                    row["keep" if args.action=="keep" else "shared"]=True
                    result.append(public(row))
    else:
        details = {"port":args.port}
        if args.port is not None and (not 1024 <= args.port <= 65535 or listening(args.port)):
            parser.error("이미 사용 중이거나 잘못된 포트")
        if args.action=="server":
            command=args.command
            if command[:1]==["--"]:
                command=command[1:]
            if not command:
                parser.error("실행 명령 필요")
        elif args.action=="emulator":
            if not 5554<=args.port<=5682 or args.port%2 or listening(args.port+1):
                parser.error("에뮬레이터 포트 확인 필요")
            default = "Library/Android/sdk" if sys.platform == "darwin" else "AppData/Local/Android/Sdk"
            sdk = Path(os.environ.get("ANDROID_HOME", Path.home()/default))
            executable = "emulator.exe" if os.name == "nt" else "emulator"
            command=[str(sdk/"emulator"/executable),"-avd",args.name,"-read-only","-no-window",
                     "-no-audio","-no-snapshot","-port",str(args.port)]
            details["avd"]=args.name
            if args.fresh_config and os.name != "nt":
                parser.error("전용 D: AVD는 Windows에서만 사용 가능")
            if os.name == "nt":
                details["scratch"] = scratch.allocate(store, "emulator")
                data = Path(details["scratch"]["path"])/"data"
                if args.fresh_config:
                    details["avd_home"] = str(data)
                    data = scratch.fresh_avd(data, args.name, args.fresh_config)
                command.extend(["-datadir", str(data), "-data", str(data/"userdata-qemu.img"),
                                "-cache", str(data/"cache.img")])
        else:
            command=["ollama","serve"]
            details["model"]=args.name if ":" in args.name else args.name+":latest"
        row=store.launch(args.action, command, **details)
        result=[public(row)]
        if args.action=="model":
            if not wait_until(lambda: listening(args.port)=={row["process"]["pid"]} and same(row["process"]),30):
                raise RuntimeError("전용 모델 서버 확인 실패. 장부에서 확인하세요.")
            ollama(args.port,"embed" if args.embedding else "generate",
                   {"model":row["model"],"keep_alive":"30m","stream":False,
                    **({"input":"test"} if args.embedding else {})})
    print(json.dumps(result,ensure_ascii=False))
    return int(any(x.get("state") in ("failed","unverified") or
                   x.get("storage", {}).get("state") == "unverified" for x in result) or
               (not result and args.action not in ("close",)))


if __name__=="__main__":
    sys.exit(main())
