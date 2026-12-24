import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

BIN = Path(__file__).resolve().parents[1] / 'bin'
spec = importlib.util.spec_from_file_location('usage', BIN / 'usage.py')
usage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(usage)


def test_scan_records_complete_and_skips_links(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(usage, 'HISTORY', tmp_path / 'history.jsonl')
    root = tmp_path / 'repo'
    (root / 'tmp').mkdir(parents=True)
    (root / 'tmp' / 'data').write_bytes(b'abc')
    (root / 'build').mkdir()
    (root / 'build' / 'data').write_bytes(b'12345')
    usage.scan(root, 'work', 'session')
    rows = [json.loads(line) for line in usage.HISTORY.read_text(encoding='utf-8').splitlines()]
    assert {(r['path'], r['bytes'], r['work'], r['owner']) for r in rows} == {
        (str((root / 'tmp').resolve()), 3, 'work', 'session'),
        (str((root / 'build').resolve()), 5, 'work', 'session')}


def test_partial_is_reported_and_not_recorded(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(usage, 'HISTORY', tmp_path / 'history.jsonl')
    (tmp_path / 'repo' / 'tmp').mkdir(parents=True)
    monkeypatch.setattr(usage, '_measure', lambda path, deadline: (3, False, 0))
    usage.scan(tmp_path / 'repo', 'w', 's')
    assert '일부' in capsys.readouterr().out
    assert not usage.HISTORY.exists()


def test_record_parallel(tmp_path):
    history = tmp_path / 'history.jsonl'
    code = "import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); import usage; usage.HISTORY=Path(sys.argv[2]); [usage.record(Path(sys.argv[3]), i, '작업', '세션') for i in range(30)]"
    children = [subprocess.Popen([sys.executable, '-c', code, str(BIN), str(history), str(tmp_path)]) for _ in range(4)]
    assert [p.wait() for p in children] == [0, 0, 0, 0]
    rows = [json.loads(line) for line in history.read_text(encoding='utf-8').splitlines()]
    assert len(rows) == 120
    assert all(r['work'] == '작업' and r['owner'] == '세션' for r in rows)


def test_handoff_invokes_usage_and_retains_tmp_age(tmp_path, monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location('handoff_merge', BIN / 'handoff_merge.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    calls = []
    def run(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, b'output', b'')
    monkeypatch.setattr(module.subprocess, 'run', run)
    module._tmp_age_line(tmp_path, '작업', '세션')
    assert [Path(c[1]).name for c in calls] == ['tmp_age.py', 'usage.py']
    assert calls[1][-4:] == ['--work', '작업', '--owner', '세션']


def test_large_rust_cache_requires_old_and_idle(tmp_path, monkeypatch, capsys):
    root = tmp_path / 'repo'
    (root / 'target').mkdir(parents=True)
    (root / 'Cargo.toml').write_text('[package]\nname = "example"\n', encoding='utf-8')
    monkeypatch.setattr(usage, 'HISTORY', tmp_path / 'history.jsonl')
    monkeypatch.setattr(usage, '_measure', lambda path, deadline: (10 * 1024**3, True, 1))
    monkeypatch.setattr(usage, '_build_idle', lambda: True)
    usage.scan(root, '작업', '세션')
    out = capsys.readouterr().out
    assert '소유' in out and '용도' in out
    assert 'cargo clean --profile dev' in out
    monkeypatch.setattr(usage, '_build_idle', lambda: False)
    usage.scan(root, '작업', '세션')
    assert 'cargo clean' not in capsys.readouterr().out


def test_handoff_calls_scratch_without_automatic_sweep(tmp_path, monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location('handoff_merge_scratch', BIN / 'handoff_merge.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    calls = []
    original_is_file = Path.is_file
    monkeypatch.setattr(Path, 'is_file', lambda p: True if p.name == 'scratch.py' else original_is_file(p))
    monkeypatch.setattr(module.subprocess, 'run', lambda args, **kw: (calls.append(args) or subprocess.CompletedProcess(args, 0, b'notice', b'')))
    module._scratch_line(tmp_path)
    assert Path(calls[0][1]).name == 'scratch.py'
    assert 'notice' in capsys.readouterr().out


def test_main_invokes_reporting_without_sweep(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('handoff_merge_main_usage', BIN / 'handoff_merge.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    calls = []
    monkeypatch.setattr(module, 'main_checkout', lambda root: root)
    monkeypatch.setattr(module, 'lint_todos', lambda *a: [])
    monkeypatch.setattr(module, 'wake_waits', lambda *a: [])
    monkeypatch.setattr(module, 'worktree_copy_keys', lambda *a: [])
    monkeypatch.setattr(module, '_merge_locked', lambda *a: 0)
    monkeypatch.setattr(module, '_claude_md_line', lambda *a: None)
    monkeypatch.setattr(module, '_tmp_sweep_line', lambda *a: calls.append('sweep'))
    monkeypatch.setattr(module, '_scratch_line', lambda *a: calls.append('scratch'))
    monkeypatch.setattr(module, '_tmp_age_line', lambda *a: calls.append(('usage', a[1])))
    monkeypatch.setattr(sys, 'stdin', open(os.devnull, encoding='utf-8'))
    assert module.main(['--root', str(tmp_path), '--tag', 'work']) == 0
    assert calls == ['scratch', ('usage', 'work')]


def test_nested_rust_cache_only_proposed_when_idle(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(usage, "HISTORY", tmp_path/"history.jsonl")
    root = tmp_path/"example-project"
    target = root/"tauri-poc"/"src-tauri"/"target"
    target.mkdir(parents=True)
    (target.parent/"Cargo.toml").touch()
    monkeypatch.setattr(usage, "_measure", lambda *a: (usage.BIG, True, 1))
    for idle in (True, False):
        monkeypatch.setattr(usage, "_build_idle", lambda: idle)
        usage.scan(root, "demo", "owner")
        result = capsys.readouterr().out
        assert ("cargo clean --profile dev" in result) == idle
        assert "10 GiB" in result and target.is_dir()
