from pathlib import Path
import json
import os
import sys
import subprocess
import socket
import time
from concurrent.futures import ThreadPoolExecutor

import psutil
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"bin"))
import resources as r


def freeport():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        return sock.getsockname()[1]


def test_capture_transfer_close_real_server(tmp_path):
    """A real runtime stand-in exits after starting a hidden private server."""
    port = freeport()
    path = tmp_path / "ledger.json"
    script = """import resources as r,psutil,sys
from pathlib import Path
s=r.Store(Path("ledger.json"), Path.cwd(), "codex:previous","work",psutil.Process())
s.launch("server",[sys.executable,"-m","http.server",sys.argv[1],"--bind","127.0.0.1"],port=int(sys.argv[1]))
"""
    subprocess.run([sys.executable,"-c",script,str(port)],check=True,cwd=tmp_path,
                   env=dict(os.environ,PYTHONPATH=str(Path(r.__file__).parent)))
    assert r.wait_until(lambda: r.listening(port),20)
    stores = [r.Store(path,tmp_path,"claude:"+x,"work",psutil.Process()) for x in ("one","two")]
    assert not r.Store(path,tmp_path.parent,"codex:other","work",psutil.Process()).transfer("codex:previous")
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(lambda s:s.transfer("codex:previous"),stores))
    assert sum(map(len,results))==1
    store=stores[0] if results[0] else stores[1]
    import http.client
    conn = http.client.HTTPConnection("127.0.0.1",port,timeout=10)
    conn.request("HEAD","/")
    assert conn.getresponse().status == 200
    conn.close()
    assert store.close(preview=True)[0]["state"]=="would-close"
    assert r.listening(port)
    assert store.close()[0]["state"]=="closed"
    assert not r.listening(port)
    assert store.close()[0]["state"]=="closed"


def test_close_port_reuse_and_other_model(tmp_path,monkeypatch):
    row=dict(kind="model",model="m:latest",port=55001,keep=False,shared=False,
             marker="fixture", members=[r.identity(psutil.Process())])
    monkeypatch.setattr(r,"owned",lambda *args:True)
    monkeypatch.setattr(r,"listening",lambda port:{123456789})
    assert r.stop(row,False)=="unverified"
    monkeypatch.setattr(r,"listening",lambda port:{os.getpid()})
    monkeypatch.setattr(r,"ollama",lambda port,route:{"models":[{"name":"other"}]})
    assert r.stop(row,True)=="preserved"
    assert r.stop(row,False)=="preserved"
    row.update(kind="emulator", avd="wanted")
    def adb(args,**kwargs):
        assert args[-2:]==("avd","name") or args[-2:]==["avd","name"]
        return subprocess.CompletedProcess(args,0,"other\nOK\n")
    monkeypatch.setattr(subprocess,"run",adb)
    assert r.stop(row,True)=="unverified"
    assert r.stop(row,False)=="unverified"


def test_close_failed_interrupt_keeps_record(monkeypatch):
    row=dict(kind="server",keep=False,shared=False,marker="fixture", members=[r.identity(psutil.Process())])
    monkeypatch.setattr(r,"owned",lambda *args:True)
    monkeypatch.setattr(r,"interrupt",lambda *args:False)
    assert r.stop(row,False)=="failed"
    assert r.same(row["members"][0])


@pytest.mark.parametrize("kind",["emulator","model"])
def test_live_resource(tmp_path,kind,monkeypatch):
    if not os.environ.get("M36_LIVE"):
        pytest.skip("전용 에뮬레이터와 모델을 명시한 실구동만")
    port = freeport() if kind=="model" else next(n for n in range(5660,5682,2)
            if not r.listening(n) and not r.listening(n+1))
    name = "embeddinggemma:latest" if kind=="model" else "M36_Resource_Test"
    assert Path(os.environ["ANDROID_AVD_HOME"]).joinpath("M36_Resource_Test.ini").exists()
    monkeypatch.setattr(r,"LEDGER",tmp_path/"ledger.json")
    args=["--root",str(tmp_path),"--work","m36-test",kind,"--port",str(port),name]
    if kind=="model":
        args.append("--embedding")
    def run(*params):
        old=sys.argv
        try:
            sys.argv=[str(r.__file__),*params]
            return r.main()
        finally:
            sys.argv=old
    try:
        assert run(*args)==0
        assert r.wait_until(lambda:r.listening(port),75)
        if kind=="emulator":
            def ready():
                p=subprocess.run(["adb","-s",f"emulator-{port}","emu","avd","name"],
                    capture_output=True,text=True,timeout=10)
                return p.stdout.splitlines()[:1]==[name]
            assert r.wait_until(ready,60)
        else:
            assert name in [m["name"] for m in r.ollama(port,"ps")["models"]]
    finally:
        if r.LEDGER.exists():
            assert run(*args[:4],"close","--apply")==0
    assert not r.listening(port)
    assert json.loads(r.LEDGER.read_text(encoding="utf8"))[0]["state"]=="closed"


@pytest.mark.skipif(os.name != "nt", reason="Windows job")
def test_short_launcher_without_port(tmp_path):
    store = r.Store(tmp_path/"ledger.json", tmp_path, "codex:first", "job-test", psutil.Process())
    code = """import subprocess,sys,time
info=subprocess.STARTUPINFO()
info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
info.wShowWindow=0
time.sleep(.4)
p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(90)'], startupinfo=info, creationflags=subprocess.CREATE_NEW_CONSOLE)
open('child.pid','w').write(str(p.pid))
"""
    entry = store.launch("server", [sys.executable,"-c",code])
    assert r.wait_until(lambda:(tmp_path/"child.pid").exists(),15)
    time.sleep(.6)
    pid = int((tmp_path/"child.pid").read_text())
    assert pid in [m["pid"] for m in store.rows()[0]["members"]]
    assert store.close(preview=True)[0]["state"]=="would-close"
    assert store.close()[0]["state"]=="closed"
    assert not psutil.pid_exists(pid)
