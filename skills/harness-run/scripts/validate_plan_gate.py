#!/usr/bin/env python3
"""Validate the harness produce-to-run gate for a multi-step plan."""

from __future__ import annotations

import argparse
import json
import fnmatch
import re
from pathlib import Path

# 승인은 Status 값의 **머리**에서 읽는다 (2026-07-23 DC1 R1). 구현은 `\b(approved|completed)\b`
# 였는데, 그러면 "승인 대기 — 승인 시 approved 로 갱신" 같은 *산문 언급*도 승인으로 읽힌다
# (실측: 미승인 계획 5건이 전부 PASS 했다). 같은 뿌리의 결함을 OI3 `guard_wired` 도 겪었다 —
# 이름이 나온다고 배선된 게 아니다. 승인 도장은 줄 맨 앞에 찍히므로 머리만 본다.
APPROVED = re.compile(r"^\s*\**\s*(approved|completed)\b", re.I)
UNAPPROVED = re.compile(r"awaiting\s+run\s+approval|proposed|draft|승인\s*대기|초안", re.I)
# CF3 step-4 (2026-07-21): 게이트가 사람의 평범한 마크다운을 거부하면 안 된다.
# `## 결정 로그 (사전 소진)` 처럼 제목에 부연을 달거나 `- **execution mode**:` 처럼
# 굵게 쓰는 건 일반적인 표기인데 전부 FAIL 이었다 — 정본 템플릿조차 자기 게이트를
# 통과 못 했고(CF1 finding F1), 세션마다 형식을 역추적하느라 시간을 썼다.
# 선언의 *존재*는 그대로 요구하고 표기 흔들림만 수용한다.
DECISION_HEADING = re.compile(r"^##\s+(?:결정 로그|Decision Log)\b.*$", re.M | re.I)
DECISION_STATUS = re.compile(r"^\s*-\s*status:\s*(resolved|none-required)\s*$", re.M | re.I)
UNRESOLVED = re.compile(r"^\s*-\s*(?:status:\s*unresolved|unresolved:|pending-decision:|미해결:|결정 필요:)", re.M | re.I)
# M7 D1·D4 (2026-08-20): 전역 스캔 어휘에서 bare `PLACEHOLDER` 를 뺐다 — 코퍼스 실측
# (git 이력의 the-orchestration-repo harness/evidence/2026-08-20-m7-plan-corpus-before.json)에서 히트 60 중
# 54 가 UI 서술의 평범한 명사였고, 한국어 계획서가 미기입을 그 단어로 적는 관행은 0건.
# leaf 필드 값 검사(면제 없는 자리)만 6종 전부를 본다 — 전역용/필드용 정규식 분리(D4).
PLACEHOLDER = re.compile(r"\b(?:TBD|TODO|FIXME|미정|추후\s*결정)\b", re.I)
FIELD_PLACEHOLDER = re.compile(r"\b(?:TBD|TODO|FIXME|PLACEHOLDER|미정|추후\s*결정)\b", re.I)
# IMP-041 (superpowers writing-plans 이식): 템플릿 중괄호 잔재 — `{여기 채우기}` 류.
# 코드 펜스 밖에서만 검사한다 (plan 내 코드/JSON 예시 오탐 방지).
BRACE_PLACEHOLDER = re.compile(r"\{(?:\.{3}|[A-Za-z가-힣][A-Za-z가-힣 _/-]{0,30})\}")
CODE_FENCE = re.compile(r"^```.*?^```", re.M | re.S)
# M7 D2 (2026-08-20): 언급 면제 표면 2종. ① 인라인 코드 스팬(코드 펜스의 한 단계 미세한
# 같은 개념 — 코퍼스의 중괄호 히트 12 전부가 이 형태였고 진짜 미기입은 0) ② append-only
# 절(`## 진행 로그`·`## finding 큐` — 승인 봉인 밖의 사후 기록이라 미기입 표식을 찾을
# 자리가 아니다). 면제 스팬은 펜스 제거 사본 위에서 계산한다 — validate() 초입 주석 참조.
INLINE_CODE = re.compile(r"`[^`\n]+`")
APPEND_ONLY_HEADING = re.compile(r"^##[ \t]+(?:진행 로그|finding 큐)\b.*$", re.M)
# D7: 안내의 정본은 거부 메시지다 — 걸린 그 자리에서 계약을 알려준다(템플릿 사본 25개는
# 안 따라온다는 것이 M6 의 교훈).
MENTION_HINT = "(언급이면 백틱으로 감싼다. 단 leaf 필드 값은 백틱 안이라도 예외 없이 검사한다)"
# 용어 사전 lint (2026-07-17): 위계 레벨 예약어(Horizon/Milestone/Step) 대신 세션이 발명한
# DP1·DD-3 식 라벨 금지 (harness-plan 용어 사전). 좁은 패턴만 — 일반 약어 오탐 방지.
FORBIDDEN_LEVEL_LABEL = re.compile(r"\b(?:DP|DD)[-–]?\d+\b")
VERIFY_LINE = re.compile(r"^[ \t]*-[ \t]*(?:Verify|검증|Acceptance Criteria)[ \t]*:[ \t]*(.*)$", re.M | re.I)
SUPERSEDES = re.compile(r"^Supersedes:[ \t]*(.*)$", re.M | re.I)
EXECUTION_MODE = re.compile(r"^\s*-\s*\*{0,2}(?:Execution mode|실행 모드|execution mode)\*{0,2}\s*:\s*`?continuous`?\s*$", re.M | re.I)
STOP_POLICY = re.compile(r"(?:Stop only|중단점|stop points).*\b(?:blocked|decision_required|risk_gate)\b", re.I)
ROLLBACK = re.compile(r"^[ \t]*-[ \t]*\*{0,2}(?:Rollback/cleanup|rollback/cleanup|롤백/정리)\*{0,2}[ \t]*:[ \t]*(.*)$", re.M | re.I)
# CS1 step-2 (2026-07-17): 스캐폴딩 결정 완전성 — 작업 유형별 필수 도메인 기계 검증
WORK_TYPE_RE = re.compile(r"^[ \t]*-[ \t]*작업 유형[ \t]*:[ \t]*(\S+)", re.M)
SCAFFOLD_HEADING_RE = re.compile(r"^##[ \t]+스캐폴딩 결정.*$", re.M)
WORK_TYPES = {"product-service", "tooling", "workflow", "learning", "analysis"}
SCAFFOLD_DOMAINS = {
    "product-service": ["frontend", "backend", "data", "design", "deploy", "관측"],
    # 축소 셋 (tooling/workflow/learning/analysis 공통)
    "_reduced": ["source-of-truth", "deploy", "테스트 표면"],
}
LEAF_FIELDS = {
    "Artifact": re.compile(r"^[ \t]*-[ \t]*(?:Artifact|산출물)[ \t]*:[ \t]*(.*)$", re.M | re.I),
    "Files": re.compile(r"^[ \t]*-[ \t]*(?:Files|파일|Surfaces)[ \t]*:[ \t]*(.*)$", re.M | re.I),
    "Dependencies": re.compile(r"^[ \t]*-[ \t]*(?:Dependencies|의존성)[ \t]*:[ \t]*(.*)$", re.M | re.I),
    "Verify": VERIFY_LINE,
    "Failure probe": re.compile(r"^[ \t]*-[ \t]*(?:Failure probe|실패 검증|Negative probe)[ \t]*:[ \t]*(.*)$", re.M | re.I),
    "Commit": re.compile(r"^[ \t]*-[ \t]*(?:Commit|커밋 경계)[ \t]*:[ \t]*(.*)$", re.M | re.I),
}
# id-based leaf heading (PLAN_TEMPLATE.md '- [ ] **step-1 — slug**' form). Graph
# validation only runs for leaves written this way — plans using the older plain
# '- [ ] Step 1' style skip the graph check silently rather than being forced to
# migrate. This does not touch task-master's complexity score, which stays out of
# scope (see TASK_MASTER_STYLE fixture in the test file): only edge validity on
# top of the *existing* mandatory verify contract above.
LEAF_ID_HEADING = re.compile(
    r"^- \[(?: |x|X)\]\s+\*\*(?P<id>[\w.-]+)\s*(?:—|--|-)\s*(?P<slug>.+?)\*\*"
    r"(?:\s*(?P<tail>\([^()\n]*\)))?\s*$",
    re.M,
)
# 닫는 ** 뒤 괄호 꼬리말 1개('(2026-08-17 완료)' 류)는 M24(2026-08-22)부터 leaf 로
# 인정한다. 소급하지 않는다 — 소급하면 지금까지 leaf 집합 밖이던 heading 이 그래프·
# Risk 검증에 한꺼번에 편입돼 플릿 계획서 26건이 PASS→FAIL 로 뒤집힌다(2026-08-22
# 코퍼스 1110건 실측, living plans/ 10건 포함). validate_risk 의 RISK_RULE_SINCE 와
# 같은 생성일 게이팅 패턴(이 파일에서 4번째) — 기록은 동결이 원칙.
LEAF_TAIL_SINCE = "2026-08-22"


def leaf_headings(text: str) -> list["re.Match[str]"]:
    """id 형식 leaf heading 목록 — LEAF_ID_HEADING 소비의 단일 관문.

    꼬리말 있는 heading 은 생성일 >= LEAF_TAIL_SINCE 인 계획서에서만 leaf 다.
    직접 LEAF_ID_HEADING.finditer 를 부르지 말 것(게이팅을 건너뛴다) —
    harness_work_state.py 의 이어받기 파생도 이 함수를 쓴다."""
    matches = list(LEAF_ID_HEADING.finditer(text))
    created = re.search(r"^>\s*생성:\s*(\d{4}-\d{2}-\d{2})", text, re.M)
    if created is None or created.group(1) < LEAF_TAIL_SINCE:
        matches = [m for m in matches if not m.group("tail")]
    return matches


# CS6 step-2 (2026-07-17): 범용화 — 코어 3(별칭 허용) + 자기선언 도메인 + 제외 자기점검.
# 2026-09-30 사용자 결정(r6-plan-methodology R1): 코어 3 은 더 이상 필수가 아니다 — 실측상 검증 70%·SoT 78% 가
#   leaf Files/Verify 의 재진술이었다. 적혀 있으면 빈 값·「해당 없음」 사유는 여전히 검사한다. 자기선언 도메인 + 검토 후 제외는 유지.
# 구 "작업 유형 enum + 고정 도메인" plan 은 legacy 모드로 그대로 PASS (하위호환 자동 감지).
CORE_DOMAINS = {
    "source-of-truth": ["source-of-truth", "정본"],
    "검증": ["검증", "검증 표면", "테스트 표면", "테스트"],
    "배포/운영": ["배포/운영", "deploy", "배포", "운영"],
}
EXCLUDE_LINE = re.compile(r"^[ \t]*-[ \t]*검토 후 제외[ \t]*:[ \t]*(.*)$", re.M)
BULLET_LINE = re.compile(r"^[ \t]*-[ \t]*([^:\n]{1,40})[ \t]*:[ \t]*(.*)$", re.M)


def _needs_reason(errors: list[str], domain: str, value: str) -> None:
    if re.fullmatch(r"해당 없음[.。]?", value.strip()):
        errors.append(f"scaffolding decision '해당 없음' needs a reason (— <이유>): {domain}")


def validate_scaffold(text: str) -> list[str]:
    """스캐폴딩 결정 완전성: 신형 = 자기선언 도메인 전부 채움 + 제외 자기점검(코어 3 은 선택, 있으면 내용 검사) / 구형 = 유형별 고정 도메인."""
    errors: list[str] = []
    heading = SCAFFOLD_HEADING_RE.search(text)
    if heading is None:
        errors.append("plan must contain a ## 스캐폴딩 결정 section")
        return errors
    tail = text[heading.end():]
    section = re.split(r"^##\s+", tail, maxsplit=1, flags=re.M)[0]

    type_match = WORK_TYPE_RE.search(section)
    work_type = type_match.group(1).strip() if type_match else None
    if work_type in WORK_TYPES:
        # legacy 모드 (CS1 규칙 그대로 — 기존 승인 plan 하위호환)
        domains = SCAFFOLD_DOMAINS["product-service"] if work_type == "product-service" else SCAFFOLD_DOMAINS["_reduced"]
        for domain in domains:
            line = re.search(rf"^[ \t]*-[ \t]*{re.escape(domain)}[ \t]*:[ \t]*(.*)$", section, re.M)
            if line is None or not line.group(1).strip():
                errors.append(f"scaffolding decision missing or empty: {domain} ({work_type})")
                continue
            _needs_reason(errors, domain, line.group(1))
        return errors

    # 신형 (범용) 모드 — 유형 선언 불요. 코어 3 은 선택(2026-09-30): 적혀 있으면 빈 값만 잡는다.
    for core, aliases in CORE_DOMAINS.items():
        line = None
        for alias in aliases:
            line = re.search(rf"^[ \t]*-[ \t]*{re.escape(alias)}[ \t]*:[ \t]*(.*)$", section, re.M)
            if line:
                break
        if line is None:
            continue
        if not line.group(1).strip():
            errors.append(f"scaffolding core domain present but empty: {core}")
            continue
        _needs_reason(errors, core, line.group(1))
    # 자기선언 도메인 전부 채움 (섹션 안 모든 `- name:` bullet)
    for m in BULLET_LINE.finditer(section):
        name, value = m.group(1).strip(), m.group(2).strip()
        if name == "검토 후 제외":
            continue
        if not value:
            errors.append(f"self-declared scaffolding domain is empty: {name}")
        else:
            _needs_reason(errors, name, value)
    # 제외 자기점검 1줄 의무 (누락 vs 의도적 제외 구분)
    excl = EXCLUDE_LINE.search(section)
    if excl is None or not excl.group(1).strip():
        errors.append("scaffolding section must declare '- 검토 후 제외: <표준 도메인 — 이유>' (없으면 '없음')")
    return errors


# 의존 값 문법 (2026-07-23 OI2 step-1 실측 확정 — 문법 정본은 PLAN_TEMPLATE step 트리 머리말).
#   none | 없음 | step-N 나열(쉼표/공백) [+ 괄호 꼬리말 1개로 *왜*]
# 꼬리 괄호를 허용하는 이유: 21개 plan 이 이미 그렇게 쓰고 있고 그 괄호가 의존의 근거를 담는다.
_DEP_TAIL_RE = re.compile(r"\s*\([^)]*\)\s*$")
_DEP_NONE_RE = re.compile(r"^(?:none|없음|-)\b[\s.]*$", re.I)
# 다른 milestone 의 step 을 가리키는 형태(`CS1 step-1`·`LA1·LA2 완료`). 실측 2건.
_CROSS_MILESTONE_RE = re.compile(r"\b[A-Z]{1,4}\d+\b")


def parse_dependency_value(raw: str) -> tuple[list[str], str | None]:
    """(ids, error). 파싱 실패는 **한 줄로** 알린다.

    구 구현은 산문을 공백으로 쪼개 토큰마다 'missing leaf' 를 냈다 — 한 줄 실수가
    오류 4~12개로 번져 무엇이 문제인지 안 보였다(실측: 10개 plan 에서 123건).
    dryforge `go/SKILL.md:143` 의 규율 — 어느 검사가 어디서 실패했는지 지목한다.
    """
    value = (raw or "").strip()
    tail = _DEP_TAIL_RE.search(value)
    if tail:
        value = value[: tail.start()].strip()
    if not value or _DEP_NONE_RE.match(value):
        return [], None
    tokens = [t for t in re.split(r"[,\s]+", value) if t]
    ids = [t for t in tokens if re.fullmatch(r"step-\d+", t)]
    stray = [t for t in tokens if not re.fullmatch(r"step-\d+", t)]
    if stray:
        if any(_CROSS_MILESTONE_RE.search(t) for t in stray):
            return [], (
                f"Dependencies 가 다른 milestone 을 가리킨다 ({' '.join(stray)}) — "
                "milestone 사이의 순서는 ROADMAP marker 가 소유한다. "
                "이 필드에는 같은 plan 안의 `step-N` 만 적는다"
            )
        return [], (
            f"Dependencies 값이 문법 밖이다 ({' '.join(stray)}) — "
            "`none` 또는 `step-N` 나열만 쓴다(이유는 끝에 괄호 하나로)"
        )
    return ids, None


def _parse_leaf_dependencies(body: str) -> list[str]:
    match = LEAF_FIELDS["Dependencies"].search(body)
    if not match:
        return []
    ids, _err = parse_dependency_value(match.group(1))
    return ids


def validate_graph(text: str) -> list[str]:
    """Dependency-graph edge validity for id-based leaves (missing/self/duplicate/cycle/no
    independent root) — adopted from plan-forge (2026-07-20) on top of the existing
    per-leaf verify contract. Silently no-ops for plans that don't use the
    '- [ ] **id — slug**' heading form, so it never forces a migration."""
    matches = leaf_headings(text)
    if not matches:
        return []

    leaves: dict[str, str] = {}
    order: list[str] = []
    for i, m in enumerate(matches):
        leaf_id = m.group("id")
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        h2 = re.search(r"^## ", text[start:end], re.M)
        if h2:
            end = start + h2.start()
        leaves[leaf_id] = text[start:end]
        order.append(leaf_id)

    errors: list[str] = []
    ids = set(leaves.keys())
    edges: dict[str, list[str]] = {}
    for leaf_id, body in leaves.items():
        dep_match = LEAF_FIELDS["Dependencies"].search(body)
        deps, syntax_error = parse_dependency_value(dep_match.group(1) if dep_match else "")
        if syntax_error:
            errors.append(f"leaf {leaf_id}: {syntax_error}")
        seen: set[str] = set()
        clean: list[str] = []
        for dep in deps:
            if dep == leaf_id:
                errors.append(f"leaf {leaf_id} depends on itself")
                continue
            if dep not in ids:
                errors.append(f"leaf {leaf_id} depends on missing leaf: {dep}")
                continue
            if dep in seen:
                errors.append(f"leaf {leaf_id} has duplicate dependency: {dep}")
                continue
            seen.add(dep)
            clean.append(dep)
        edges[leaf_id] = clean

    WHITE, GRAY, BLACK = 0, 1, 2
    color = {leaf_id: WHITE for leaf_id in ids}

    def dfs(node: str, path: list[str]) -> None:
        color[node] = GRAY
        path.append(node)
        for dep in edges.get(node, []):
            if color.get(dep) == GRAY:
                cycle_start = path.index(dep)
                cycle = " -> ".join(path[cycle_start:] + [dep])
                errors.append(f"dependency cycle detected: {cycle}")
            elif color.get(dep) == WHITE:
                dfs(dep, path)
        path.pop()
        color[node] = BLACK

    for leaf_id in order:
        if color[leaf_id] == WHITE:
            dfs(leaf_id, [])

    if edges and not any(len(deps) == 0 for deps in edges.values()):
        errors.append("no independent root leaf: every leaf declares at least one dependency")

    return errors


# ── 위험 등급 (2026-07-23 DC1 step-2) ────────────────────────────────────────
# 등급이 배차(직접 수행 vs 위임)와 검증 두께를 정한다. 가르는 질문 하나: **이 변경으로
# 지금까지 통과하던 것이 막히기 시작하는가.** 시작하면 `위험`, 막히는 집합이 그대로면
# `기계적`, 산출물이 기록뿐이면 `없음`.
#
# DC1 step-1 실측이 이 문장을 강제했다: 같은 leaf 를 두 판정자가 분류했더니 12건 중 8건만
# 일치했고(66.7%), 불일치 4건이 **전부** 위험↔기계적 경계였다. 경계를 말로만 두면 등급이
# 판정자마다 흔들리고, 그 위에 세운 배차 규칙도 같이 흔들린다.
#
# 범위는 **발효일 이후 생성된 plan 의 id 형식 leaf**다. 처음엔 "id 형식이면 신형"으로 잡았는데
# 계획의 반대 프로브가 그 자리에서 뒤집었다 — `plans/2026-07-21-mm3-eol-encoding.md` 같은
# 이미 승인된 계획도 id 형식이라 leaf 3개가 통째로 FAIL 났다. id 형식은 *새 계획*의 대리
# 지표가 아니다. 그래서 `validate_measurement_provenance` 의 선례대로 생성일로 가른다
# (기록은 동결이 원칙 — 문서 수명 규약).
RISK_RULE_SINCE = "2026-07-23"
RISK_VALUES = ("위험", "기계적", "없음", "미분류")
# LEAF_FIELDS 에 넣지 않는다 — 그 표는 *모든* leaf 에 필수라 구 형식 plan 까지 소급 FAIL 난다.
RISK_FIELD_RE = re.compile(r"^[ \t]*-[ \t]*(?:Risk|위험 등급)[ \t]*:[ \t]*(.*)$", re.M | re.I)
_RISK_TAIL_RE = re.compile(r"\s*\([^)]*\)\s*$")


def parse_risk_value(raw: str) -> tuple[str | None, str | None]:
    """→ (등급, error). 값 뒤 괄호 꼬리말 1개는 근거라서 허용한다."""
    value = _RISK_TAIL_RE.sub("", (raw or "").strip()).strip()
    if not value:
        return None, "Risk 값이 비었다"
    if value not in RISK_VALUES:
        return None, (
            f"Risk 값이 어휘 밖이다 ({value}) — {'|'.join(RISK_VALUES)} 중 하나를 쓴다"
            "(근거는 끝에 괄호 하나로)"
        )
    return value, None


def validate_risk(text: str) -> tuple[list[str], dict[str, int]]:
    """→ (errors, 등급별 집계). 미분류는 통과시키되 따로 센다 — 게이트가 미분류로
    도피하는지 관측할 수 있어야 등급이 장식이 되지 않는다."""
    created = re.search(r"^>\s*생성:\s*(\d{4}-\d{2}-\d{2})", text, re.M)
    if created is None or created.group(1) < RISK_RULE_SINCE:
        return [], {}
    matches = leaf_headings(text)
    if not matches:
        return [], {}
    errors: list[str] = []
    tally: dict[str, int] = {}
    for i, m in enumerate(matches):
        leaf_id = m.group("id")
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        h2 = re.search(r"^## ", text[start:end], re.M)
        if h2:
            end = start + h2.start()
        hit = RISK_FIELD_RE.search(text[start:end])
        if hit is None:
            errors.append(
                f"leaf {leaf_id}: Risk 선언이 없다 — {'|'.join(RISK_VALUES)} 중 하나를 적는다"
                "(판정 장치 변경·레포 밖 부작용·git revert 불가·여러 레포 중 하나면 위험 — 정의는 harness-plan §3)"
            )
            continue
        value, err = parse_risk_value(hit.group(1))
        if err:
            errors.append(f"leaf {leaf_id}: {err}")
            continue
        tally[value] = tally.get(value, 0) + 1
    return errors, tally


# ── wave 파생 (2026-07-23 OI2 step-3) ────────────────────────────────────────
# 그래프가 있으면 **다음에 착수 가능한 leaf 집합**이 파생된다. 이 함수는 판정하지 않고
# 계산만 한다 — 소비자는 이어받기 훅(`harness_work_state`)과 이 게이트의 정보 출력이다.
_PATH_RE = re.compile(r"[\w./\\-]*[\w-]+\.(?:py|sh|md|json|jsonl|ya?ml|toml|ts|tsx|js)\b")


def _leaf_files(body: str) -> set[str]:
    """`Files:` 에서 경로처럼 보이는 것만 뽑는다.

    자연어 필드라 정확할 수 없다. **못 뽑으면 빈 집합**이고, 빈 집합은 아래에서
    '겹칠 수 있음' 으로 처리된다 — 병렬을 낙관하다 충돌시키는 것보다 순차가 안전하다.
    """
    match = LEAF_FIELDS.get("Files")
    if match is None:
        return set()
    hit = match.search(body)
    if not hit:
        return set()
    return {p.replace("\\", "/").lstrip("`") for p in _PATH_RE.findall(hit.group(1))}


def derive_waves(text: str) -> list[list[str]]:
    """의존을 위상정렬해 동시 착수 가능한 집합들로 나눈다.

    같은 파일을 건드리는 leaf 는 **같은 wave 에 두지 않는다**(격리 없이 병렬하면 충돌).
    `Files:` 에서 경로를 못 뽑은 leaf 도 겹칠 수 있는 것으로 본다 — 안전 측.
    그래프가 없거나 깨졌으면 빈 목록(= 소비자는 텍스트 순서로 폴백).
    """
    matches = leaf_headings(text)
    if not matches:
        return []
    bodies: dict[str, str] = {}
    order: list[str] = []
    for i, m in enumerate(matches):
        start, end = m.end(), (matches[i + 1].start() if i + 1 < len(matches) else len(text))
        h2 = re.search(r"^## ", text[start:end], re.M)
        if h2:
            end = start + h2.start()
        bodies[m.group("id")] = text[start:end]
        order.append(m.group("id"))

    edges, files = {}, {}
    for leaf_id, body in bodies.items():
        dep_match = LEAF_FIELDS["Dependencies"].search(body)
        ids, err = parse_dependency_value(dep_match.group(1) if dep_match else "")
        if err:
            return []
        edges[leaf_id] = [d for d in ids if d in bodies and d != leaf_id]
        files[leaf_id] = _leaf_files(body)

    waves: list[list[str]] = []
    done: set[str] = set()
    while len(done) < len(order):
        ready = [i for i in order if i not in done and all(d in done for d in edges[i])]
        if not ready:
            return []  # 순환 — validate_graph 가 이미 오류로 보고했다
        wave: list[str] = []
        claimed: set[str] = set()
        for leaf_id in ready:
            touched = files[leaf_id]
            if wave and (not touched or touched & claimed):
                continue  # 파일이 겹치거나 알 수 없다 → 다음 wave 로
            wave.append(leaf_id)
            claimed |= touched
        done |= set(wave)
        waves.append(wave)
    return waves


# ── 배차 설계 (2026-08-14 M18 step-1 · 2026-08-22 M23 step-7 확장) ───────────
# 선택(opt-in) 절 — 절이 없으면 무검사(기존 계획 무영향). 있으면 문법·실재·모순을 검사한다.
# 행 문법: `- step-N · inline|researcher|worker(<model>[, <effort>]) · 격리 none|worktree · 검증 <경로/커맨드>`
# 근거 줄: `- 근거: <배차 이득 — 파일 격리|독립 시각|컨텍스트 격리|벽시계 단축|단가 중 ≥1>`
# 계획 모델 줄(M23): `- 계획 모델: <model>` — 워커 모델 상한(≤ 계획 모델)의 대조 기준.
#   sonnet 이 계획하며 opus 워커를 부리는 역전 차단(2026-08-22 사용자). 발효일 이후
#   생성된 plan 에서 worker 행이 있으면 필수 — 이전 plan 은 기록 동결(무오탐).
# 배차 이득·워커/검증자 계약의 정본은 delegation.md — 여기는 문법과 그래프 모순만 본다.
DISPATCH_HEADING_RE = re.compile(r"^##[ \t]+배차 설계.*$", re.M)
DISPATCH_ROW_RE = re.compile(
    r"^[ \t]*-[ \t]*(?P<id>step-\d+)[ \t]*·[ \t]*(?P<mode>inline|researcher|worker\((?P<model>[^),]*)(?:,[ \t]*(?P<effort>[^)]*))?\))"
    r"[ \t]*·[ \t]*격리[ \t]+(?P<iso>none|worktree)[ \t]*·[ \t]*검증[ \t]+(?P<verify>.+)$"
)
DISPATCH_STEP_BULLET_RE = re.compile(r"^[ \t]*-[ \t]*step-\d+\b.*$", re.M)
DISPATCH_GAIN_RE = re.compile(r"^[ \t]*-[ \t]*근거[ \t]*:[ \t]*(.*)$", re.M)
DISPATCH_GAINS = ("파일 격리", "독립 시각", "컨텍스트 격리", "벽시계 단축", "단가")
DISPATCH_PLAN_MODEL_RE = re.compile(r"^[ \t]*-[ \t]*계획 모델[ \t]*:[ \t]*(\S+)", re.M)
DISPATCH_MODEL_RANK = {"haiku": 0, "sonnet": 1, "opus": 2, "fable": 3}
DISPATCH_MODEL_CAP_SINCE = "2026-08-22"
DISPATCH_EFFORTS = ("low", "medium", "high", "xhigh", "max")
# 동시 집합 ≥2 이면 배차 절 필수 (2026-09-30 사용자 확정). 구 opt-in 은 실측 69% 가
# inline 만 적어 절이 형식이 됐고, 오케스트레이터+병렬 워커가 실행 모델이 되지 못했다.
# 발효일 이후 생성된 계획서만 — 기존 문서는 기록으로 동결.
DISPATCH_REQUIRED_SINCE = "2026-09-30"


def _leaf_dependency_edges(text: str) -> dict[str, list[str]]:
    """id 형식 leaf 의 (id → 의존 id 목록). validate_graph 와 같은 절단 규칙."""
    matches = leaf_headings(text)
    edges: dict[str, list[str]] = {}
    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        h2 = re.search(r"^## ", text[start:end], re.M)
        if h2:
            end = start + h2.start()
        dep = LEAF_FIELDS["Dependencies"].search(text[start:end])
        ids, _err = parse_dependency_value(dep.group(1) if dep else "")
        edges[m.group("id")] = ids
    return edges


# M34 D5 (2026-09-21): 계획서가 주장한 검증 대상이 실재하는가.
# "Verify: `pytest scripts/test_foo.py`" 라고 적어 놓고 그 파일이 없으면, 계획은
# *돌지 않는 검증*을 약속한 것이고 run 은 그 자리에서 빈손이 된다. 승인 전에만 본다 —
# 승인 후 재검증에서 켜면 이미 승인된 계획이 뒤늦게 막힌다.
#
# 오탐이 나면 이 게이트는 죽는다(계획서마다 빨간불이면 사람이 무시한다). 그래서 토큰
# 조건을 좁게 잡았다: `/` 를 **포함하고 동시에** 알려진 확장자로 끝나는 토큰만 경로로 본다.
# 검증자 실측(2026-09-21): 느슨한 초안 규칙은 최근 계획서 3건에서 21·24·4건 오탐이었다.
VERIFY_PATH_SUFFIXES = (".py", ".sh", ".md", ".json", ".toml", ".yaml")
VERIFY_TOKEN_STRIP = "`'\"(),.;·—…[]"
# 공백만으로는 못 가른다: 한국어 계획서는 `A`·`B`, 소스↔`C` 처럼 구분자를 붙여 쓴다.
VERIFY_TOKEN_SPLIT = re.compile(r"[\s`·,、()\[\]↔→…]+")
VERIFY_VAR_PREFIXES = ("$HARNESS_SCRIPTS/", "$HARNESS_ROOT/")
FILES_FIELD_RE = re.compile(r"^[ 	]*-[ 	]*(?:Files|파일|Surfaces|Artifact|산출물)[ 	]*:[ 	]*(.*)$", re.M | re.I)


def _verify_path_tokens(value: str) -> list[str]:
    """Verify 값에서 '실재를 주장하는 경로' 만 추린다. 판단 불가는 전부 버린다."""
    tokens: list[str] = []
    for raw in VERIFY_TOKEN_SPLIT.split(value):
        token = raw.strip(VERIFY_TOKEN_STRIP)
        if not token or "/" not in token:
            continue
        if not token.endswith(VERIFY_PATH_SUFFIXES):
            continue
        if token.startswith(("http://", "https://")):
            continue
        if "<" in token or ">" in token:
            continue  # <파일> 자리표시자
        if any(ch in token for ch in "*?{}"):
            continue  # glob — 실재 주장이 아니다
        if ":" in token:
            continue  # `git show rev:path` · 드라이브 문자
        if "$" in token and not token.startswith(VERIFY_VAR_PREFIXES):
            continue  # 해석 규칙이 없는 변수
        tokens.append(token)
    return tokens


def _normalize_declared(token: str) -> str:
    """Verify 토큰과 `Files:` 토큰을 같은 자로 재기 위한 정규화."""
    token = token.replace("\\", "/")
    for prefix in ("$HARNESS_ROOT/", "./"):
        if token.startswith(prefix):
            token = token[len(prefix):]
    return token


def _declared_paths(text: str) -> set[str]:
    """`Files:`/`Artifact:` 가 선언한 경로 집합.

    Verify 와 **같은 토크나이저**로 뽑아 토큰 단위로 대조한다. 부분 문자열 대조는
    `other/scripts/x.py` 선언 하나가 `scripts/x.py` 주장까지 면제했다(2026-09-22).
    """
    declared: set[str] = set()
    for match in FILES_FIELD_RE.finditer(text):
        for token in _verify_path_tokens(match.group(1)):
            declared.add(_normalize_declared(token))
    return declared


def _resolve_verify_token(token: str, root: Path, home: Path) -> Path:
    if token.startswith("$HARNESS_SCRIPTS/"):
        tail = token[len("$HARNESS_SCRIPTS/"):]
        return Path(__file__).resolve().parent / tail
    if token.startswith("$HARNESS_ROOT/"):
        return root / token[len("$HARNESS_ROOT/"):]
    if token.startswith("~/"):
        return home / token[2:]
    path = Path(token)
    return path if path.is_absolute() else root / token


def validate_verify_targets(text: str, root: Path) -> list[str]:
    """`Verify:` 가 가리키는 파일이 실재하는가. (`Failure probe:` 는 대상 아님 —
    부재 경로를 일부러 적는 자리다.)

    예외: 이 계획서의 어느 leaf 가 `Files:`/`Artifact:` 로 **같은 경로를** 선언했으면
    "이번에 만든다"는 뜻이므로 통과시킨다. 대조는 토큰 단위다 — 부분 문자열이면
    상위 경로가 다른 동명 파일까지 함께 면제된다.
    """
    home = Path.home()
    declared = _declared_paths(text)
    errors: list[str] = []
    seen: set[str] = set()
    for match in VERIFY_LINE.finditer(text):
        for token in _verify_path_tokens(match.group(1)):
            if token in seen:
                continue
            seen.add(token)
            if _normalize_declared(token) in declared:
                continue  # 이 계획이 만드는 파일
            if _resolve_verify_token(token, root, home).exists():
                continue
            errors.append(
                f"Verify 가 실재하지 않는 경로를 가리킨다: {token} "
                "— 이 step 이 만드는 파일이면 `Files:`/`Artifact:` 에 적는다. "
                "교차 레포는 `~/projects/<레포>/…` 로"
            )
    return errors


# 2026-12-02 example-site M217: reverify_steps 는 Verify 의 백틱 명령을 늘 레포 뿌리에서 돌린다.
# 「`dir` 에서 `cmd`」 처럼 작업 폴더를 산문으로 적으면 명령이 뿌리에서 돌아 전부 Missing script 로 실패했다.
# 폴더는 `cd <dir> && <cmd>` 를 한 백틱에 적는다. 승인 전(--pre-approval)에만 FAIL — 이미 승인된 계획서는 깨지 않는다.
VERIFY_PROSE_DIR_RE = re.compile(r"`([^`\s]+)`[ \t]*에서[ \t]*`([^`]*\s[^`]*)`")
_FILE_SUFFIX_RE = re.compile(r"\.\w{1,5}$")


def validate_verify_prose_dir(text: str) -> list[str]:
    errors: list[str] = []
    for match in VERIFY_LINE.finditer(text):
        for hit in VERIFY_PROSE_DIR_RE.finditer(match.group(1)):
            directory, command = hit.group(1), hit.group(2).strip()
            if _FILE_SUFFIX_RE.search(directory.rstrip("/")):
                continue  # `파일.py` 에서 `rg …` — 폴더 지정이 아니라 파일 안 언급이다
            errors.append(
                f"Verify 가 작업 폴더를 산문으로 지정한다: `{directory}` 에서 `{command}` "
                f"— 재확인은 명령을 레포 뿌리에서 돌린다. 한 백틱 안에 `cd {directory} && {command}` 로 쓴다"
            )
    return errors


def plan_repo_root(plan_path: Path) -> Path:
    """계획서가 놓인 레포 루트(`.git` 이 있는 조상). 못 찾으면 계획서의 부모."""
    resolved = plan_path.resolve()
    for parent in resolved.parents:
        if (parent / ".git").exists():
            return parent
    return resolved.parent


# ── 갈래 목록 (2026-11-18 M26 step-3) ────────────────────────────────────────
# 펼치는 계획: 메인 계획서는 갈래 목록과 통합 검증만 갖는다. 갈래마다 워크트리 세션이 뜬다.
# 생성일 FANOUT_RULE_SINCE 이후 계획서만 검사한다 — 옛 계획서의 승인 해시를 깨지 않는다
# (소급 없음, 생성일 게이팅). 같은 날짜로 배차 행의 `격리 worktree` 도 거부한다: 워크트리는
# 「사용자와 대화할 갈래」 하나로 통일했고, 파일이 겹치는 무인 작업은 순차로 돌린다.
# 행 문법: `- <갈래 id> · <제목> · 완료 기준: <한 줄> · 소유: <경로·글롭 쉼표 목록>`
#   갈래 id = [a-z0-9-]+ (브랜치가 `<milestone id 소문자>-<갈래 id>` 가 된다).
#   제목·완료 기준·소유 값에는 구분자 `·` 를 쓰지 않는다.
#   `- 펼침 판정:` 줄은 행이 아니라 판정 기록이다(셋 다 참일 때만 펼침).
FANOUT_RULE_SINCE = "2026-11-18"
FANOUT_HEADING_RE = re.compile(r"^##[ \t]+갈래 목록.*$", re.M)
FANOUT_BULLET_RE = re.compile(r"^[ \t]*-[ \t]+(?!펼침 판정\b).*$", re.M)
FANOUT_ROW_RE = re.compile(
    r"^[ \t]*-[ \t]+(?P<id>[a-z0-9-]+)[ \t]*·[ \t]*(?P<title>[^·\s][^·\n]*?)[ \t]*·"
    r"[ \t]*완료 기준[ \t]*:[ \t]*(?P<done>[^·\s][^·\n]*?)[ \t]*·"
    r"[ \t]*소유[ \t]*:[ \t]*(?P<owns>[^·\s][^·\n]*?)[ \t]*$"
)
FANOUT_ROW_HINT = "`- <갈래 id> · <제목> · 완료 기준: <한 줄> · 소유: <경로·글롭 쉼표 목록>` (갈래 id 는 [a-z0-9-]+)"
_ISOLATION_WORKTREE_RULE = "2026-11-18"


def _created_on_or_after(text: str, since: str) -> bool:
    created = re.search(r"^>\s*생성:\s*(\d{4}-\d{2}-\d{2})", text, re.M)
    return created is not None and created.group(1) >= since


def _fanout_section(text: str) -> str | None:
    """`## 갈래 목록` 절 본문(없으면 None). 코드 펜스 안의 예시 제목은 절로 읽지 않는다."""
    fenceless = CODE_FENCE.sub(lambda m: "\n" * m.group(0).count("\n"), text)
    heading = FANOUT_HEADING_RE.search(fenceless)
    if heading is None:
        return None
    tail = fenceless[heading.end():]
    return re.split(r"^##\s+", tail, maxsplit=1, flags=re.M)[0]


_GLOB_RE = re.compile(r"[*?\[]")


def _norm_own(item: str) -> str:
    """소유 항목을 비교용으로 정규화한다 — 백틱·역슬래시·`./`·끝 `/`·끝 `/**`·`/*` 를 걷는다.
    중간 글롭(`recipes/**/x-*.md`)은 남긴다 — 겹침 판정이 글롭 모양까지 본다(2026-11-23 example-site M214)."""
    item = item.strip().strip("`").replace("\\", "/")
    while item.startswith("./"):
        item = item[2:]
    for suffix in ("/**", "/*"):
        if item.endswith(suffix):
            item = item[: -len(suffix)]
    item = item.rstrip("/")
    if item in ("**", "*", "."):
        return ""
    return item


def _static_dir(item: str) -> str:
    """글롭 항목의 첫 글롭 문자 앞 정적 디렉터리(없으면 레포 전체 = 빈 값). 글롭이 없으면 그대로."""
    m = _GLOB_RE.search(item)
    return item[: m.start()].rpartition("/")[0] if m else item


def _dirs_overlap(a: str, b: str) -> bool:
    if a == "" or b == "":
        return True
    return a == b or b.startswith(a + "/") or a.startswith(b + "/")


def _literal_ends(name: str) -> tuple[str, str]:
    """파일 이름 조각의 글롭 앞 글자·마지막 글롭 뒤 글자."""
    first = _GLOB_RE.search(name)
    if not first:
        return name, name
    last = max(name.rfind(c) for c in "*?]")
    return name[: first.start()], name[last + 1:]


def _own_overlap(a: str, b: str) -> bool:
    """같은 항목이거나 한쪽이 다른 쪽의 접두 경로면 겹친다(`scripts` 와 `scripts/x.py`).
    정규화 뒤 빈 값은 레포 전체라 무엇과도 겹친다. 글롭이 있으면 정적 디렉터리가 겹칠 때만 더 보고,
    파일 이름 조각의 앞·뒤 고정 글자가 어긋나면(`x-*.md` ↔ `y-*.md`, `m214-x*.mjs` ↔ `m214-y*.mjs`) 겹치지 않는다.
    판정이 안 서면 겹친다고 본다 — 안전 측."""
    if a == "" or b == "":
        return True
    ga, gb = bool(_GLOB_RE.search(a)), bool(_GLOB_RE.search(b))
    if not ga and not gb:
        return _dirs_overlap(a, b)
    if not _dirs_overlap(_static_dir(a), _static_dir(b)):
        return False
    if ga and gb:
        pa, sa = _literal_ends(a.rpartition("/")[2])
        pb, sb = _literal_ends(b.rpartition("/")[2])
        if not (pa.startswith(pb) or pb.startswith(pa)):
            return False
        if not (sa.endswith(sb) or sb.endswith(sa)):
            return False
        return True
    pat, path = (a, b) if ga else (b, a)
    if "." in path.rpartition("/")[2]:  # 파일로 보이는 경로 — 글롭에 맞는지로 판정
        return fnmatch.fnmatchcase(path, pat)
    return True  # 디렉터리일 수 있다 — 안에 맞는 파일이 있을 수 있다


def parse_fanout_rows(text: str) -> list[tuple[str, str, str, list[str]]]:
    """문법에 맞는 갈래 행만 (id, 제목, 완료 기준, 소유 목록) 으로 돌려준다."""
    section = _fanout_section(text)
    if section is None:
        return []
    rows: list[tuple[str, str, str, list[str]]] = []
    for line_m in FANOUT_BULLET_RE.finditer(section):
        m = FANOUT_ROW_RE.match(line_m.group(0))
        if m:
            owns = [o.strip() for o in m.group("owns").split(",") if o.strip()]
            rows.append((m.group("id"), m.group("title"), m.group("done"), owns))
    return rows


def validate_fanout(text: str) -> list[str]:
    """`## 갈래 목록` 절 검사. 절이 없거나 생성일이 발효일 앞이면 무검사."""
    if not _created_on_or_after(text, FANOUT_RULE_SINCE):
        return []
    section = _fanout_section(text)
    if section is None:
        return []
    errors: list[str] = []
    rows: list[tuple[str, str, str, list[str]]] = []
    for line_m in FANOUT_BULLET_RE.finditer(section):
        line = line_m.group(0)
        m = FANOUT_ROW_RE.match(line)
        if not m:
            errors.append(f"갈래 행이 문법 밖이다: {line.strip()[:70]} — {FANOUT_ROW_HINT}")
            continue
        owns = [o.strip() for o in m.group("owns").split(",") if o.strip()]
        if not owns:
            errors.append(f"갈래 {m.group('id')}: 소유 목록이 비었다 — {FANOUT_ROW_HINT}")
            continue
        rows.append((m.group("id"), m.group("title"), m.group("done"), owns))
    seen_ids: set[str] = set()
    for gid, *_rest in rows:
        if gid in seen_ids:
            errors.append(f"갈래 id 중복: {gid}")
        seen_ids.add(gid)
    if len(rows) < 2:
        errors.append(
            f"갈래가 둘 미만이다({len(rows)}) — 갈래가 둘 이상일 때만 펼친다. "
            "아니면 `## 갈래 목록` 절을 지우고 단일 계획으로 간다"
        )
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            (ga, _ta, _da, owns_a), (gb, _tb, _db, owns_b) = rows[i], rows[j]
            if ga == gb:
                continue
            for oa in owns_a:
                for ob in owns_b:
                    if _own_overlap(_norm_own(oa), _norm_own(ob)):
                        errors.append(
                            f"갈래 소유가 겹친다: {ga} 의 `{oa}` ↔ {gb} 의 `{ob}` — "
                            "소유는 미리 갈라야 한다(같은 항목이거나 한쪽이 다른 쪽의 접두 경로)"
                        )
    return errors


AUTO_OWN_SECTION_RE = re.compile(r"^## 자동 소유 허용[ \t]*\n(.*?)(?=^## |\Z)", re.M | re.S)
AUTO_OWN_RULE_SINCE = "2026-12-23"  # 이미 승인된 계획은 건드리지 않는다
AUTO_OWN_ROW_RE = re.compile(r"- ([a-z0-9-]+): ([A-Za-z0-9_./-]+/\*\*)[ \t]*")
# 이 말로 시작하고 아래에 갈래 줄이 있는 제목 — 이 말을 다루기만 하는 다른 절은 잡지 않는다
AUTO_OWN_LIKE_RE = re.compile(r"^(#+[ \t]*자동 소유 허용.*)\n(?:(?!#).*\n)*?- [a-z0-9-]+: \S", re.M)


def validate_auto_own(text: str) -> list[str]:
    """`## 자동 소유 허용` 절이 실행 때 읽히는 꼴인지 본다(M42) — 틀린 줄은 말없이 무시돼 자동 추가가 안 된다."""
    body = CODE_FENCE.sub("", text)
    sections = AUTO_OWN_SECTION_RE.findall(body)
    odd = [line for line in AUTO_OWN_LIKE_RE.findall(body) if line.rstrip() != "## 자동 소유 허용"]
    if not (sections or odd) or not _created_on_or_after(text, AUTO_OWN_RULE_SINCE):
        return []
    if odd:
        return [f"절 제목은 `## 자동 소유 허용` 그대로 적는다 — 다르면 실행 때 없는 절이 된다: {odd[0].strip()[:70]}"]
    if _fanout_section(text) is None:
        return ["`## 자동 소유 허용` 절은 `## 갈래 목록` 이 있는 펼친 계획에서만 둔다"]
    if len(sections) > 1:
        return ["`## 자동 소유 허용` 절이 둘 이상이다 — 하나로 합친다"]
    lanes = {row[0] for row in parse_fanout_rows(text)}
    errors: list[str] = []
    for line in sections[0].splitlines():
        if not line.strip() or line.lstrip().startswith(">"):
            continue
        m = AUTO_OWN_ROW_RE.fullmatch(line)
        if m is None or any(part == "" or part.startswith(".") for part in m.group(2).split("/")):
            errors.append("`## 자동 소유 허용` 줄은 `- <갈래 id>: 폴더/**` 꼴로 한 줄에 폴더 하나만 적는다"
                          f"(`./`·점으로 시작하는 폴더는 실행 때 맞지 않는다): {line.strip()[:70]}")
        elif m.group(1) not in lanes:
            errors.append(f"`## 자동 소유 허용` 의 갈래 id 가 갈래 목록에 없다: {m.group(1)}")
    return errors


PRE_LANE_HEADING_RE = re.compile(r"^##[ \t]+갈래 전 main 선행.*$", re.M)


def _pre_lane_section(text: str) -> str | None:
    """`## 갈래 전 main 선행` 절 본문(없으면 None). 코드 펜스 안의 예시 제목은 절로 읽지 않는다."""
    fenceless = CODE_FENCE.sub(lambda m: "\n" * m.group(0).count("\n"), text)
    heading = PRE_LANE_HEADING_RE.search(fenceless)
    if heading is None:
        return None
    tail = fenceless[heading.end():]
    return re.split(r"^##\s+", tail, maxsplit=1, flags=re.M)[0]


def pre_lane_leaf_ids(text: str) -> list[str]:
    """`## 갈래 전 main 선행` 절의 leaf id — main 이 갈래를 열기 전에 실행·커밋하는 leaf.
    leaf 필드 검사는 validate() 의 전역 leaf 검사가 다른 leaf 와 똑같이 한다."""
    section = _pre_lane_section(text)
    if section is None:
        return []
    return [m.group("id") for m in LEAF_ID_HEADING.finditer(section)]


# ── 전체 검사 자리 (2026-12-06) ──────────────────────────────────────────────
# ADR 0040 결정 4: 마감은 전체 검사를 요구하지 않는다 — 출시·배포 직전과 사용자 요청 때만.
# ADR 0041: 펼친 계획만 마지막 갈래를 거둔 뒤 main 에서 1회. 단일 계획·갈래 계획은 0040 그대로.
# 사고: SKILL 「검사 자리는 하나씩」이 펼친 계획 규칙인데 단일 계획에도 읽혀, example-project
# M10~M13(전부 단일)이 매번 마지막 leaf 로 `cargo test --workspace`(약 25분)를 돌렸다.
FULL_SUITE_REASON_RE = re.compile(r"^[ \t]*-[ \t]*전체 검사 사유[ \t]*:[ \t]*\S", re.M)


def validate_full_suite_seat(text: str) -> list[str]:
    """갈래 목록이 없는 계획에 「전체 검사」 leaf 가 있으면 사유 줄을 요구한다(승인 전만)."""
    if _fanout_section(text) is not None or FULL_SUITE_REASON_RE.search(text):
        return []
    return [
        f"{m.group('id')}: 단일 계획에 전체 검사 leaf 가 있다 — 마감은 전체 검사를 요구하지 않는다(ADR 0040 결정 4). "
        "마지막 leaf 는 변경 범위·인접 회귀 검사와 실구동 확인으로 바꾼다. 출시·배포 직전이거나 사용자가 요청했으면 "
        "`- 전체 검사 사유: <출시|배포|사용자 요청 — 한 줄>` 을 적는다"
        for m in leaf_headings(text)
        if "전체 검사" in m.group("slug")
    ]


def validate_pre_lane(text: str) -> list[str]:
    """갈래 목록 없이 `## 갈래 전 main 선행` 절만 있으면 FAIL — 펼치지 않는 계획은 단일 계획이다."""
    if _pre_lane_section(text) is None:
        return []
    if _fanout_section(text) is None:
        return [
            "`## 갈래 전 main 선행` 절은 `## 갈래 목록` 이 있는 펼친 계획에서만 둔다 — "
            "갈래를 안 펼치면 그 leaf 는 일반 step 으로 둔다"
        ]
    return []


def validate_dispatch(text: str) -> list[str]:
    heading = DISPATCH_HEADING_RE.search(text)
    created_m = re.search(r"^>\s*생성:\s*(\d{4}-\d{2}-\d{2})", text, re.M)
    required = bool(created_m) and created_m.group(1) >= DISPATCH_REQUIRED_SINCE
    multi = [w for w in (derive_waves(text) if required else []) if len(w) >= 2]
    if heading is None:
        if multi:
            return [
                f"동시 가능 leaf 가 있는데(wave: {' '.join(multi[0])}) `## 배차 설계` 절이 없다 — "
                "병렬 워커 배차가 기본이다(2026-09-30). 절을 쓰거나 Dependencies 로 순차임을 밝힌다"
            ]
        return []
    errors: list[str] = []
    tail = text[heading.end():]
    section = re.split(r"^##\s+", tail, maxsplit=1, flags=re.M)[0]
    leaf_ids = {m.group("id") for m in leaf_headings(text)}
    rows: dict[str, re.Match] = {}
    for line_m in DISPATCH_STEP_BULLET_RE.finditer(section):
        line = line_m.group(0)
        m = DISPATCH_ROW_RE.match(line)
        if not m:
            errors.append(
                f"배차 행이 문법 밖이다: {line.strip()[:70]} — "
                "`- step-N · inline|researcher|worker(<model>[, <effort>]) · 격리 none|worktree · 검증 <경로>`"
            )
            continue
        sid = m.group("id")
        if m.group("iso") == "worktree" and _created_on_or_after(text, _ISOLATION_WORKTREE_RULE):
            errors.append(
                f"배차 행 {sid}: `격리 worktree` 는 {_ISOLATION_WORKTREE_RULE} 이후 계획서에서 거부한다 — "
                "워크트리는 사용자와 대화하는 갈래(`## 갈래 목록`)에만 쓴다. 파일이 겹치는 무인 작업은 "
                "순차로, 아니면 `격리 none`"
            )
        if m.group("mode").startswith("worker") and not (m.group("model") or "").strip():
            errors.append(f"배차 행 {sid}: worker 에 model 이 없다 — worker(<model>) 로 명시한다")
        effort = (m.groupdict().get("effort") or "").strip().lower()
        if effort and effort not in DISPATCH_EFFORTS:
            errors.append(f"배차 행 {sid}: effort 미상 {effort} — {'|'.join(DISPATCH_EFFORTS)} 중 하나로 적는다")
        if sid not in leaf_ids:
            errors.append(f"배차 행이 실재하지 않는 leaf 를 가리킨다: {sid}")
        if sid in rows:
            errors.append(f"배차 행 중복: {sid}")
        rows[sid] = m
    if not rows and not errors:
        errors.append("배차 설계 절에 배차 행이 없다 — 절을 지우거나 행을 적는다")
    gain = DISPATCH_GAIN_RE.search(section)
    if gain is None or not any(g in gain.group(1) for g in DISPATCH_GAINS):
        errors.append(
            "배차 설계 절에 배차 이득 `- 근거:` 줄이 없다 — "
            f"{'|'.join(DISPATCH_GAINS)} 중 실제로 사는 것을 적는다"
        )
    # 워커 모델 상한 ≤ 계획 모델 (M23 step-7, 2026-08-22 사용자 확정).
    worker_models = {
        sid: (m.group("model") or "").strip()
        for sid, m in rows.items()
        if m.group("mode").startswith("worker")
    }
    plan_model_m = DISPATCH_PLAN_MODEL_RE.search(section)
    created_m = re.search(r"^>\s*생성:\s*(\d{4}-\d{2}-\d{2})", text, re.M)
    created = created_m.group(1) if created_m else ""
    if worker_models and plan_model_m is None:
        if created >= DISPATCH_MODEL_CAP_SINCE:
            errors.append(
                "배차 설계 절에 `- 계획 모델:` 줄이 없다 — worker 행이 있으면 "
                "워커 모델 상한(≤ 계획 모델) 대조 기준으로 필수다"
            )
    elif plan_model_m is not None:
        plan_model = plan_model_m.group(1).strip().lower()
        if plan_model not in DISPATCH_MODEL_RANK:
            errors.append(
                f"계획 모델 서열 미상: {plan_model} — "
                f"{'|'.join(DISPATCH_MODEL_RANK)} 중 하나로 적는다"
            )
        else:
            for sid, wm in worker_models.items():
                wml = wm.lower()
                if wml and wml not in DISPATCH_MODEL_RANK:
                    errors.append(
                        f"배차 행 {sid}: worker 모델 서열 미상 {wm} — "
                        f"{'|'.join(DISPATCH_MODEL_RANK)} 중 하나로 적는다"
                    )
                elif wml and DISPATCH_MODEL_RANK[wml] > DISPATCH_MODEL_RANK[plan_model]:
                    errors.append(
                        f"워커 모델 상한 위반: {sid} worker({wm}) > 계획 모델 {plan_model} — "
                        "계획을 짠 모델보다 높은 워커는 역전이다(2026-08-22)"
                    )
    # 순차 의존 leaf 의 병렬(worker) 선언 차단 — worker 로 지정된 두 leaf 사이에
    # 의존 경로가 있으면 Dependencies 파생 동시 집합과 모순이다.
    workers = [sid for sid, m in rows.items() if m.group("mode").startswith("worker") and sid in leaf_ids]
    # 2026-09-30: 다른 wave 의 워커끼리는 순차가 정상이다(wave 2 워커 → wave 3 워커).
    # 같은 wave 안에서 의존이 있는 쌍만 잡는다 — 옛 규칙은 첫 실전(the-notes-repo M40)에서
    # 7 leaf 계획의 정상 배차를 4건 FAIL 로 막았다.
    wave_of = {}
    for i, w in enumerate(derive_waves(text)):
        for sid in w:
            wave_of[sid] = i
    if len(workers) >= 2:
        edges = _leaf_dependency_edges(text)

        def reachable(src: str, dst: str) -> bool:
            seen: set[str] = set()
            stack = [src]
            while stack:
                node = stack.pop()
                if node == dst:
                    return True
                for dep in edges.get(node, []):
                    if dep not in seen:
                        seen.add(dep)
                        stack.append(dep)
            return False

        for i in range(len(workers)):
            for j in range(i + 1, len(workers)):
                a, b = workers[i], workers[j]
                if wave_of and wave_of.get(a) != wave_of.get(b):
                    continue  # 다른 wave — 순차 실행이 정상
                if reachable(a, b) or reachable(b, a):
                    errors.append(
                        f"순차 의존 leaf 를 병렬 worker 로 선언했다: {a} ↔ {b} — "
                        "의존이 있는 쪽을 inline 으로 내리거나 배차 행을 지운다"
                    )
    # wave 커버리지 (2026-09-30): 부모는 한 wave 에서 leaf 하나까지만 inline 으로 잡는다.
    for w in multi:
        wrk = [s for s in w if s in rows and rows[s].group("mode") != "inline"]
        if len(wrk) < len(w) - 1:
            errors.append(
                f"wave {' '.join(w)} 에 worker 행이 {len(wrk)}개 — 부모 inline 은 wave 당 leaf 하나까지, "
                "나머지는 worker(<model>) 행으로(2026-09-30)"
            )
    return errors


# 계획 수치의 출처 (2026-07-21). 계기: 계획 전제 오류 5건이 전부 정본 대신
# 파생 지표(grep 수치·구버전 스키마·기억·잘린 화면)로 단정한 데서 났다.
# 규약 정본: the-orchestration-repo/docs/harness/measurement-provenance.md
# 적용 범위는 **DoD·통합 검증에 쓰인 수치**뿐이다 — 서술 속 배경 수치는 대상 아님.
# 발효일. 이날 이후 생성된 plan 만 검사한다 — 기존 문서는 기록으로 동결.
MEASUREMENT_RULE_SINCE = "2026-07-22"
DOD_LINE_RE = re.compile(r"^-\s*(?:\*\*)?(?:DoD|통합 검증)(?:\*\*)?\s*[:：](.+)$", re.M)
PROVENANCE_HEADING_RE = re.compile(r"^##[ 	]+수치 출처", re.M)
# 압축 날짜(20260922-slug)는 changeset 디렉터리명이다 — 수치 주장이 아니라 식별자.
# 하이픈이 뒤따를 때만 지운다(단독 8자리 수치는 계속 검사 대상).
_DATEISH_RE = re.compile(r"\d{4}-\d{2}-\d{2}|(?<!\d)\d{8}(?=-)|v?\d+\.\d+")


def validate_measurement_provenance(text: str) -> list[str]:
    # 소급 적용하지 않는다 (문서 수명 규약 — 완료된 plan 은 기록으로 동결).
    # 규약 신설일 이전에 생성된 plan 은 검사 대상이 아니다.
    created = re.search(r"^>\s*생성:\s*(\d{4}-\d{2}-\d{2})", text, re.M)
    if created is None or created.group(1) < MEASUREMENT_RULE_SINCE:
        return []
    errors: list[str] = []
    targets = []
    for m in DOD_LINE_RE.finditer(text):
        line = _DATEISH_RE.sub(" ", m.group(1))
        # 한국어 단위(건·개·줄)는 \w 라서 뒤쪽 lookahead 에 \w 를 쓰면 "75건" 을 놓친다.
        targets.extend(re.findall(r"(?<![\w.])\d{2,}(?![\d.])", line))
    if not targets:
        return errors
    if not PROVENANCE_HEADING_RE.search(text):
        errors.append(
            "DoD/통합 검증에 수치 " + ", ".join(sorted(set(targets))[:4])
            + " 가 있는데 '## 수치 출처' 절이 없다 — 그 수치를 낸 커맨드를 적는다 "
            "(the-orchestration-repo/docs/harness/measurement-provenance.md)"
        )
        return errors
    section = text.split("## 수치 출처", 1)[1]
    section = re.split(r"^## ", section, maxsplit=1, flags=re.M)[0]
    if "`" not in section:
        errors.append("'## 수치 출처' 절에 커맨드(백틱)가 없다 — 수치를 어떻게 냈는지 적는다")
    return errors


# 되돌리기 어려운 동작의 명시 선언 (2026-08-29, h-e M28 O2 — OpenSpec `retire_capabilities`
# 패턴 이식). 계기: M28 계획의 라이브 배포 게이트(사용자 소유·롤백 어려움)를 fresh
# 검증자(B2)는 잡았는데 이 게이트는 못 잡았다 — "롤백 불가 side-effect 는 실행 전 승인"
# 이 문장 규칙으로만 있었기 때문. 계획서가 스스로 선언하게 하고 **존재만** 기계 검사한다
# (없음/목록의 내용 판단은 승인자 몫 — 능력 대리형 검사 금지, ADR 0008).
# 발효일 이후 생성된 plan 만 검사한다 — 기존 문서는 기록으로 동결(생성일 게이팅 5번째).
DESTRUCTIVE_RULE_SINCE = "2026-08-29"
DESTRUCTIVE_LINE_RE = re.compile(r"^-\s*(?:\*\*)?되돌리기 어려운 동작(?:\*\*)?\s*[:：]", re.M)


def validate_destructive_declaration(text: str) -> list[str]:
    created = re.search(r"^>\s*생성:\s*(\d{4}-\d{2}-\d{2})", text, re.M)
    if created is None or created.group(1) < DESTRUCTIVE_RULE_SINCE:
        return []
    if DESTRUCTIVE_LINE_RE.search(text):
        return []
    return [
        "'- 되돌리기 어려운 동작:' 선언 줄이 없다 — 「run 전 scope 결정」에 `없음` 또는 "
        "목록(항목별 실행 전 승인 경로)을 적는다. 라이브 배포·삭제·외부 발송·크리덴셜 변경이 "
        "여기 해당한다 (h-e M28 O2, changesets/20260828-m28-trend-absorption)"
    ]


# 움직이는 축 줄 (2026-11-22 M36 step-4 — 규약 정본 the-orchestration-repo/docs/north-star-convention.md §5).
# milestone 절에 `- **움직이는 축**: <축 이름 | 없음 — 사유>` 한 줄이 필수다. 존재와 값의 형식만
# 본다(축 이름이 실재하는지는 승인자 몫). 생성일 AXIS_RULE_SINCE 이후 계획서만 — 옛 계획서는
# 기록 동결, 생성일을 못 읽으면 면제(생성일 게이팅).
AXIS_RULE_SINCE = "2026-11-23"
AXIS_LINE_RE = re.compile(r"^[ \t]*-[ \t]*\*\*움직이는 축\*\*[ \t]*[:：][ \t]*(.*)$", re.M)
_MILESTONE_SECTION_RE = re.compile(r"^## milestone[^\n]*\n(.*?)(?=^## |\Z)", re.M | re.S)
_AXIS_NONE_RE = re.compile(r"^없음(?![가-힣\w])[ \t]*(.*)$")


def validate_moving_axis(text: str) -> list[str]:
    if not _created_on_or_after(text, AXIS_RULE_SINCE):
        return []
    fenceless = CODE_FENCE.sub(lambda m: "\n" * m.group(0).count("\n"), text)
    section = _MILESTONE_SECTION_RE.search(fenceless)
    hit = AXIS_LINE_RE.search(section.group(1)) if section else None
    if hit is None:
        return [
            "'## milestone' 절에 '- **움직이는 축**: <축 이름 | 없음 — 사유>' 줄이 없다 — milestone 절에 이 milestone 이 "
            "끌어올리려는 축을 적는다(없으면 `없음 — <사유>`). 규약 정본 "
            "the-orchestration-repo/docs/north-star-convention.md §5"
        ]
    value = hit.group(1).strip()
    if not value:
        return ["'움직이는 축' 값이 비었다 — 축 이름 또는 `없음 — <사유>` 를 적는다"]
    if value.startswith("<") and value.endswith(">"):
        return ["'움직이는 축' 값이 템플릿 자리표시 그대로다 — 축 이름 또는 `없음 — <사유>` 로 채운다"]
    none_m = _AXIS_NONE_RE.match(value)
    if none_m and not re.sub(r"^[\s—–:\-]+", "", none_m.group(1)).strip():
        return ["'움직이는 축: 없음' 에 사유가 없다 — `없음 — <사유>` 로 적는다(레포에 축이 아직 없음·기반 정비 등)"]
    return []


SITE_GUIDE = "methodology/site-recreation.md"


def site_routes(scope: str) -> tuple[bool, bool]:
    """example-site 사이트 단위의 채집과 체험 이식. 혼합 회차는 둘 다 적용한다."""
    collect = re.search(r"사이트(?:에서|를)?\s*(?:기법\s*)?채집|사이트\s*조각\s*채집|역설계\s*채집|ingest-branch-brief|recreation-candidates", scope)
    replay = re.search(r"(?:사이트|섹션|페이지|통째|체험)(?:를|을)?\s*(?:(?:전체|체험|통째로)\s*)?(?:재현|이식)|재현\s*사이트\s*(?:복구|보완|수리)|사이트\s*복원|RECREATION-PROMPT", scope)
    return bool(collect), bool(replay)


def validate_site_plan(text: str, root: Path) -> list[str]:
    """새 승인만 검사한다. 실행 중인 영수증의 봉인 검사는 바꾸지 않는다."""
    if not (root / SITE_GUIDE).is_file():
        return []
    text = CODE_FENCE.sub("", text)
    title = re.search(r"^#\s+(.+)$", text, re.M)
    scope = title[1] if title else ""
    packet = root / ".harness/fanout/branch.json"
    if packet.is_file():
        try:
            data = json.loads(packet.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            return [f"사이트 작업 전달물 확인 실패: {exc}"]
        if not isinstance(data, dict):
            return ["사이트 작업 전달물 형식 오류"]
        scope += f" {data.get('title')} {data.get('dod')}"
    elif _fanout_section(text) is not None:  # 메인은 통합 계획, 각 갈래에서 검사
        return []
    log = DECISION_HEADING.search(text)
    decisions = re.split(r"^##\s", text[log.end():], maxsplit=1, flags=re.M)[0] if log else ""
    # 제목·전달물만으로 빠져나가기 전에 결정 로그의 대상과 작업 유형도 읽는다.
    kinds = re.findall(r"(?m)^[ \t]*(?:[-*] )?사이트 작업 유형[：:][ \t]*(.+)$", decisions)
    collect, replay = site_routes(scope + "\n" + decisions)
    if not (collect or replay or kinds):
        return []
    if kinds:
        if len(kinds) != 1 or kinds[0].strip() not in {"채집", "재현", "혼합", "후보 조사만"}:
            return ["결정 로그에 사이트 작업 유형을 채집·재현·혼합·후보 조사만 중 하나로 적는다"]
        kind = kinds[0].strip()
        collect = collect or kind in {"채집", "혼합"}
        replay = replay or kind in {"재현", "혼합"}
    if SITE_GUIDE not in decisions:
        return [f"결정 로그에 {SITE_GUIDE}를 적용한 대상별 절차와 선택 근거가 필요하다 (harness-plan/references/site-recreation.md)"]
    candidate = kinds[0].strip() == "후보 조사만" if kinds else re.search(r"후보 (?:조사|검토)만", decisions)
    if candidate:
        if not re.search(r"구현|자산화|이식|등재|복구|복원", scope):
            return []
        if kinds:
            return ["구현 범위가 포함된 계획은 사이트 작업 유형을 다시 분류한다"]
    # 의도 인용·진행 로그·문서 링크를 실행 검증으로 세지 않는다.
    tree = re.search(r"^##\s+(?:Step 트리|Step Tree|Steps|단계)\b[^\n]*", text, re.M | re.I)
    body = re.split(r"^##\s", text[tree.end():], maxsplit=1, flags=re.M)[0] if tree else re.split(r"^##\s+진행 로그", text, maxsplit=1, flags=re.M)[0]
    checks = [m[1] for m in VERIFY_LINE.finditer(body)]
    errors = []
    if collect:
        if not all(any(re.search(fr"{p}(?![0-9])", line) for line in checks) for p in ("P1", "P2", "P3")):
            errors.append("사이트 채집 Verify에 P1 페이지 지도·P2 원본 해독·P3 채택 근거 검증이 필요하다")
        if not any("원본" in line and re.search(r"(?:같은|동일)\s*(?:입력|화면|조건)", line)
                   and re.search(r"대조|비교|차이", line) for line in checks):
            errors.append("사이트 채집 Verify에 원본과 자산의 같은 입력 또는 같은 화면 조건 대조가 필요하다")
    if replay and not any("behavior-trace.cjs" in line and re.search(r"대조|비교|차이", line) for line in checks):
        errors.append("체험 재현 Verify에 behavior-trace.cjs 정답지와 이식본 차이 검증이 필요하다")
    return errors


def validate(text: str, pre_approval: bool = False, plan_path: Path | None = None) -> list[str]:
    """계획 게이트 검사.

    `pre_approval=True` 는 두 가지를 한다: **Status 값 판정 하나를 면제**하고,
    **Verify 실재 검사를 켠다**(M34 D5 — `plan_path` 가 있어야 돈다. 승인 후
    재검증에서는 꺼져 있어, 이미 승인된 계획이 뒤늦게 막히지 않는다).

    승인 전 계획서는 정의상 draft 라 게이트가 항상 빨갛고, 그래서 "Status 하나만 남고
    통과했다"는 판정에 사람이 매번 끼었다(M6 D3). 면제 경계 셋:
      1. `Status:` 줄 **부재**는 이 플래그로도 FAIL 이다 (부재 검사와 값 검사는 별개).
      2. 모듈 전역을 재바인딩하지 않는다 — 파라미터로만 흐른다(테스트 순서 오염 방지).
      3. `approve_harness_plan.run_validator()` 에는 흘리지 않는다 — 승인 등록은 승인
         어휘를 실제로 요구한다.
    """
    errors: list[str] = []
    # M7 (2026-08-20): 미기입 표식 두 스캔은 이 펜스 제거 사본 **하나** 위에서만 돈다 —
    # 히트·줄 번호·면제 스팬 계산 전부. 원문과 사본은 줄 수는 같고(개행 유지 치환)
    # 문자 오프셋이 다르므로 두 표면을 섞으면 위치가 어긋난다.
    fenceless = CODE_FENCE.sub(lambda m: "\n" * m.group(0).count("\n"), text)
    # M7 D2: 면제 스팬도 같은 사본 위에서 계산한다 (원문 오프셋과 섞으면 어긋난다)
    exempt_spans: list[tuple[int, int]] = [m.span() for m in INLINE_CODE.finditer(fenceless)]
    for m in APPEND_ONLY_HEADING.finditer(fenceless):
        tail = fenceless[m.end():]
        h2 = re.search(r"^##\s", tail, re.M)
        exempt_spans.append((m.start(), m.end() + (h2.start() if h2 else len(tail))))

    def _mention_exempt(start: int, end: int) -> bool:
        return any(s <= start and end <= e for s, e in exempt_spans)

    errors.extend(validate_scaffold(text))
    errors.extend(validate_graph(text))
    errors.extend(validate_risk(text)[0])
    status = re.search(r"^Status:\s*(.+)$", text, re.M | re.I)
    status_value = status.group(1).strip() if status else ""
    # 실패 지점을 지목한다 (parse_dependency_value 와 같은 규율, 2026-08-01 example-project 마찰 #2):
    # 못 찾음(불릿·굵게로 쓴 Status 포함)과 값 미달을 한 메시지로 뭉개면
    # "approved 라고 적었는데 approved 아니라고 한다" 로 읽힌다.
    if not status:
        errors.append(
            "plan has no `Status:` line — 줄 맨 앞에서 시작해야 한다 (`- Status:` 불릿·굵게는 인식 안 됨)"
        )
    elif not pre_approval and (UNAPPROVED.search(status_value) or not APPROVED.search(status_value)):
        errors.append(f"plan Status must explicitly contain approved or completed (현재 값: {status_value})")

    leaves = re.findall(r"^- \[(?: |x|X)\]\s+(.+)$", text, re.M)
    if len(leaves) < 2:
        errors.append("multi-step plan must contain at least two top-level checkbox leaves")
    # M7 리뷰 수리 (2026-08-20): 엄격 검사가 소유한 필드 값 줄은 전역 스캔이 다시 잡지
    # 않는다 — 한 표식에 에러 2개가 나면 힌트가 상충한다(전역은 "백틱으로 감싸라",
    # 엄격은 "백틱도 소용없다" — 전자를 따라도 실패한다). 한 실수는 한 줄로 알린다
    # (parse_dependency_value 와 같은 규율). 줄 번호는 원문/사본이 같아 그대로 대조 가능.
    strict_field_lines: set[int] = set()
    for leaf in leaves:
        escaped = re.escape(leaf)
        block = re.search(rf"^- \[(?: |x|X)\]\s+{escaped}\s*$([\s\S]*?)(?=^- \[(?: |x|X)\]|^## |\Z)", text, re.M)
        if not block:
            continue
        body = block.group(1)
        # 2026-09-21 절차 다이어트(사용자 결정): `Risk: 없음` leaf 는 `Failure probe` 면제 —
        # 기록만 만드는 leaf 의 negative-path 는 억지 문장이 된다. 다른 등급·미기재는 그대로 필수.
        risk_hit = RISK_FIELD_RE.search(body)
        risk_value = parse_risk_value(risk_hit.group(1))[0] if risk_hit else None
        for field, pattern in LEAF_FIELDS.items():
            match = pattern.search(body)
            if match is None:
                if field == "Failure probe" and risk_value == "없음":
                    continue
                errors.append(f"step lacks required field {field}: {leaf}")
            elif not match.group(1).strip():
                errors.append(f"step field {field} is empty: {leaf}")
            else:
                # M7 D3 (2026-08-20): leaf 6필드 값은 면제 없는 자리다 — 백틱·펜스 무관하게
                # 필드용 어휘 6종 + 중괄호 표식을 본다. 언급 면제(D2)가 여기까지 새면
                # 백틱으로 감싼 진짜 미기입 필드를 가린다. `Risk` 와 DoD 줄은 표면 밖.
                value = match.group(1)
                strict_field_lines.add(
                    text.count("\n", 0, block.start(1) + match.start()) + 1
                )
                hit = FIELD_PLACEHOLDER.search(value) or BRACE_PLACEHOLDER.search(value)
                if hit:
                    errors.append(
                        f"step field {field} contains a blank marker ({hit.group(0)}): {leaf} "
                        "(필드 값은 백틱 안이라도 면제 없이 검사한다. 예시는 필드 값이 아니라 산문에 적는다)"
                    )

    for match in PLACEHOLDER.finditer(fenceless):
        if _mention_exempt(match.start(), match.end()):
            continue
        line = fenceless.count("\n", 0, match.start()) + 1
        if line in strict_field_lines:
            continue
        errors.append(f"plan contains a placeholder marker at line {line}: {match.group(0)} {MENTION_HINT}")

    # IMP-041: 코드 펜스를 지운 사본에서 중괄호 템플릿 잔재 검사 (줄 번호 보존 위해 개행 유지 치환)
    for match in BRACE_PLACEHOLDER.finditer(fenceless):
        if _mention_exempt(match.start(), match.end()):
            continue
        line = fenceless.count("\n", 0, match.start()) + 1
        if line in strict_field_lines:
            continue
        errors.append(f"plan contains a template brace placeholder at line {line}: {match.group(0)} {MENTION_HINT}")

    # M8 F4 (2026-08-21): 발명 라벨 스캔도 미기입 스캔 2종과 같은 언급 면제 위에서 돈다 —
    # 백틱 인용·진행 로그 절의 사후 서술이 언급만으로 FAIL 하던 결함(M7 리뷰 CONFIRMED).
    for match in FORBIDDEN_LEVEL_LABEL.finditer(fenceless):
        if _mention_exempt(match.start(), match.end()):
            continue
        line = fenceless.count("\n", 0, match.start()) + 1
        errors.append(
            f"plan uses an invented hierarchy label at line {line}: {match.group(0)} "
            "(용어 사전 — 레벨은 북극성/Milestone/Step, ID 는 M<순번>/step-N. 언급이면 백틱으로 감싼다)"
        )

    errors.extend(validate_measurement_provenance(text))
    errors.extend(validate_destructive_declaration(text))
    errors.extend(validate_dispatch(text))
    errors.extend(validate_fanout(text))
    errors.extend(validate_auto_own(text))
    errors.extend(validate_pre_lane(text))
    errors.extend(validate_moving_axis(text))

    supersedes = SUPERSEDES.search(text)
    if supersedes is not None and not supersedes.group(1).strip():
        errors.append("Supersedes: declaration must name the plan doc it replaces")

    if not re.search(r"^##\s+(?:Scope Boundary|범위|중단점|run 전 scope)", text, re.M | re.I):
        errors.append("plan must declare scope boundary and stop conditions")
    if not EXECUTION_MODE.search(text):
        errors.append("plan must declare execution mode: continuous")
    if not STOP_POLICY.search(text):
        errors.append("plan must declare structured hard-stop conditions")
    rollback = ROLLBACK.search(text)
    if rollback is None or not rollback.group(1).strip():
        errors.append("plan must declare rollback/cleanup")
    decision = DECISION_HEADING.search(text)
    if not decision:
        errors.append("plan must contain ## 결정 로그 or ## Decision Log")
    else:
        tail = text[decision.end():]
        body = re.split(r"^##\s+", tail, maxsplit=1, flags=re.M)[0]
        if not DECISION_STATUS.search(body):
            errors.append("decision log must declare '- status: resolved' or '- status: none-required'")
        if UNRESOLVED.search(body):
            errors.append("decision log contains an unresolved decision")
    if pre_approval:
        errors.extend(validate_verify_prose_dir(text))
        errors.extend(validate_full_suite_seat(text))
    if pre_approval and plan_path is not None:
        root = plan_repo_root(plan_path)
        errors.extend(validate_verify_targets(text, root))
        errors.extend(validate_site_plan(text, root))
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--pre-approval",
        action="store_true",
        help="승인 전 계획서 점검 — Status 값 판정을 면제하고 Verify 실재 검사를 켠다"
             "(줄 부재·다른 검사는 그대로 FAIL)",
    )
    args = parser.parse_args()
    text = args.plan.read_text(encoding="utf-8", errors="replace")
    errors = validate(text, pre_approval=args.pre_approval, plan_path=args.plan)
    risk_tally = validate_risk(text)[1]
    result = {"status": "pass" if not errors else "fail", "plan": str(args.plan), "errors": errors}
    if args.pre_approval:
        result["mode"] = "pre-approval"
    if risk_tally:
        result["risk"] = risk_tally
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        mode = " [pre-approval — Status 값 판정 면제 · Verify 실재 검사 켬]" if args.pre_approval else ""
        print(f"plan gate: {result['status'].upper()}{mode} ({args.plan})")
        if risk_tally:
            summary = " · ".join(f"{k} {v}" for k, v in sorted(risk_tally.items()))
            note = "  ← 미분류는 위험 쪽으로 취급한다" if risk_tally.get("미분류") else ""
            print(f"  risk: {summary}{note}")
        for error in errors:
            print(f"- {error}")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
