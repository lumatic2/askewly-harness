"""Check site evidence before a completion write. No mutations or shell evaluation."""
import json
import re
import subprocess
import sys
from pathlib import Path

import harness_work_state
import lane_check


def check(root, task_id=None, timeout=120):
    """계획서에 `- **사이트 증거 대상**:` 줄이 있을 때만 검사한다(명시 선택). 없으면 None.

    work 는 task_id, 없으면 `.harness/work.json` 의 active_work_id 로 고른다(갈래 이름으로 추정하지 않는다).
    """
    root = Path(root).resolve()
    state_path = root / '.harness/work.json'
    packet_path = root / '.harness/fanout/branch.json'
    try:
        packet = json.loads(packet_path.read_text(encoding='utf-8-sig')) if packet_path.is_file() else {}
        branch = packet.get('branch_id')
        lane = f"{packet.get('main_work_id')}-{branch}" if branch else None
        recreation = (root / 'RECREATION-PROMPT.md').is_file() and bool(branch)
        if not state_path.is_file():
            return None
        state = json.loads(state_path.read_text(encoding='utf-8-sig'))
        works = state.get('works', {})
        if not isinstance(works, dict):
            return None
        key = task_id or state.get('active_work_id')
        if lane and key == packet.get('milestone_id'):
            key = lane
        if key not in works:
            key = next((k for k,w in works.items() if w.get('work_id') == key or w.get('milestone_id') == key), key)
        work = works.get(key, {})
        assigned = recreation and key == lane
        plan = harness_work_state.resolve_repo_path(root, work.get('plan_path'))
        if not plan or not plan.is_file() or not plan.resolve().is_relative_to(root):
            return None
        text = plan.read_text(encoding='utf-8-sig')
        lines = re.findall(r'^- \*\*사이트 증거 대상\*\*:[ \t]*(.*)$', lane_check.CODE_FENCE.sub('', text), re.M)
        if not lines:
            return None
        verdict = harness_work_state.approval_verdict(root, work)
        if '일치' not in verdict or '불일치' in verdict:
            return '사이트 계획 봉인 불일치'
        if len(lines) != 1:
            return '사이트 증거 대상 누락 또는 중복'
        slugs = [s.strip() for s in lines[0].split(',')]
        if len(set(slugs)) != len(slugs) or not all(re.fullmatch('[a-z0-9]+(-[a-z0-9]+)*', s) for s in slugs):
            return '사이트 증거 대상 오류'
        owned = {m[1] for item in packet.get('owns',[]) if (m := re.fullmatch(r'examples/([a-z0-9-]+)/\*\*', item))}
        if assigned and not owned.issubset(slugs):
            return '배정 대상 누락'
        argv = ['scripts/recreate/check-site-evidence.py', '--catalog', 'docs/design-system/recreated-sites.json', '--mode', 'complete', '--check-only']
        for slug in slugs:
            argv.extend(['--slug', slug])
        surface = lane_check.parse(text)
        if not surface or 'python -B ' + ' '.join(argv) not in surface.commands:
            return '사이트 증거 검사 명령 누락'
        if not (root / argv[0]).is_file() or not (root / argv[0]).resolve().is_relative_to(root):
            return '사이트 증거 검사기 누락'
        result = subprocess.run([sys.executable, '-B', *argv], cwd=root, timeout=timeout, capture_output=True)
        if result.returncode:
            return '사이트 완료 증거 거부'
    except (OSError, ValueError, AttributeError, TypeError, subprocess.TimeoutExpired) as exc:
        return f'사이트 증거 확인 실패: {exc}'
    return None
