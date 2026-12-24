"""Serialize fanout registry changes across processes."""
import contextlib
import os
from pathlib import Path


def local_dir(folder):
    """이 체크아웃만 쓰는 상태 폴더를 만들고 스스로 깃에서 빠지게 한다 — 레포 `.gitignore` 에 기대지 않는다.

    갈래가 기록을 커밋해 버린 일(M26 마감 감사 F3)과, 미커밋을 정리하던 세션이 넘김 신호를 함께 커밋한 일
    (2026-12-05·12-21, 세 레포)이 같은 원인이다."""
    folder.mkdir(parents=True, exist_ok=True)
    try:
        with (folder / '.gitignore').open('x', encoding='utf-8') as f:
            f.write('*\n')
    except FileExistsError:
        pass
    return folder


@contextlib.contextmanager
def registry_lock(root):
    root = Path(root).resolve()
    git = root / '.git'
    if git.is_file():
        line = git.read_text(encoding='utf-8').strip()
        if not line.startswith('gitdir: '):
            raise ValueError('잘못된 gitdir')
        git = (root / line[8:]).resolve()
        common = git / 'commondir'
        if common.is_file():
            git = (git / common.read_text(encoding='utf-8').strip()).resolve()
    if git.is_dir():
        path = git / 'fanout-registry.lock'
    else:
        path = local_dir(root / '.harness' / 'fanout') / '.registry.lock'
    with path.open('a+b') as stream:
        stream.seek(0)
        if os.name == 'nt':
            import msvcrt
            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise BlockingIOError('fanout 등록부 사용 중') from exc
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == 'nt':
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)
