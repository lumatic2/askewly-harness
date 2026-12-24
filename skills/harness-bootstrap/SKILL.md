---
name: harness-bootstrap
description: 새 git 레포에 AI-readiness 하네스를 부팅하는 설치 스킬. "하네스 깔아줘", "프로젝트 부트스트랩", "AI-readiness 세팅", "신규 레포 초기화", "/harness-bootstrap"에 사용한다. CLAUDE.md·AGENTS.md·ROADMAP.md·docs/BACKLOG.md·docs/adr·changesets를 깔고, 실행 규칙의 정본은 /harness-plan·/harness-run·/harness-done 3종과 스킬 원본 문서다.
---

# /harness-bootstrap — 신규 프로젝트 하네스 부팅 (설치기)

레포에 harness 인프라를 깐다. 이 스킬은 `init-ai-readiness.sh` 의 **interactive wrapper — 설치만 담당**한다. 작업 규칙(산출물 계약·문서 수명·배포 검증 게이트)의 정본은 `/harness-plan`·`/harness-run`·`/harness-done` SKILL.md 3종과 스킬 원본 문서이며, **여기에 복제하지 않는다** (2026-07-06 HU2 — 정책 복제가 drift 원인이었음).

핵심 로직: 번들 `scripts/init-ai-readiness.sh` (이 스킬 디렉터리에 동봉 — Codex·CI 등 어디서든 호출 가능). 경로는 §3 의 해석 사슬로 찾는다 — 번들 경로(플러그인 설치 위치) → `$AO_ROOT`(opt-in). **이 스킬은 그 스크립트 없이는 부팅할 수 없다**(설계 — 정책·템플릿 복제가 drift 원인이었음). 없으면 명시적으로 실패한다.

## 1) 상황 파악 (조용히, 사용자에게 묻기 전)

```bash
git rev-parse --git-dir > /dev/null 2>&1 || echo "NOT_GIT"
[ -f ./CLAUDE.md ]      && echo "HAS_CLAUDE_MD"
[ -f ./ROADMAP.md ]     && echo "HAS_ROADMAP"
[ -f ./.harness/manifest.json ] && echo "HAS_HARNESS_MANIFEST"
[ -f ./package.json ]   && python -c "import json; d=json.load(open('package.json',encoding='utf-8')); print(','.join(sorted({**d.get('dependencies',{}),**d.get('devDependencies',{})})))" 2>/dev/null
[ -d ./src ] && ls ./src 2>&1 | head -5
```

- `NOT_GIT` → `git init` 자동 실행 후 진행 (한 줄 알림). 묻지 않음.
- 이미 부팅됨(HAS_HARNESS_MANIFEST) → **묻지 않고** 멱등 재실행. 기존 파일 보존(`[skip]`), `packs_added` 누적.
- 스택 감지 결과는 **보고에만** 쓴다(§4). 이걸로 무엇을 깔지 정하지 않는다 — 부팅은 언제나 코어만.

## 2) 무엇이 깔리나 — 묻지 않는다

**아무것도 묻지 않고 코어만 깐다** (2026-07-23 OI1). 코어 8개(계획·보고 템플릿은 2026-09-21 부터 레포에 깔지 않는다 — `harness-plan`·`harness-done` 스킬 디렉터리가 정본):

```
CLAUDE.md · AGENTS.md · ROADMAP.md · docs/BACKLOG.md · docs/adr/README.md
changesets/{README,CHANGESET_TEMPLATE}.md
.harness/manifest.json
```

그 밖의 **모든 것은 lazy** — 폴더도 파일도 미리 깔지 않고, 첫 문서를 만드는 쪽이 만든다.
배치 규약 정본 = `/harness-plan` 배치 규약 표. 계획은 `plans/`, 리서치는 `research/`,
완료·동결 기록은 `archive/`.

산출물별 파일은 **그 문서가 실제로 필요해지는 시점**에 받는다:

| 필요해질 때 | 커맨드 | 깔리는 것 |
|---|---|---|
| PRD·아키텍처를 쓸 때 | `--add product` | `docs/PRD.md` · `docs/ARCHITECTURE.md` |
| 모바일 UI 를 만들 때 | `--add ui-mobile` | `docs/UI_GUIDE.md` |
| 첫 레포 분석을 쓸 때 | `--add analysis` | `references/` + ANALYSIS_TEMPLATE(5섹션) |
| 첫 실험·메모 | `--add experiments` / `--add notes` | `experiments/` / `notes/` |
| 첫 playbook 을 쓸 때 | `--add workflow` | `docs/DOMAIN.md` · `playbooks/` · `config/sources.md` · `data/`·`outputs/`(gitignored) |

**§1 의 스택 추정은 묻기 위한 재료가 아니라 보고용 한 줄**이다 — 부팅은 추정과 무관하게 코어만 깐다.

## 3) 실행 — **Git Bash** (WSL 아님)

```bash
# 스크립트 위치를 해석한다 — 홈 배치를 전제하지 않는다(MM8, 2026-07-21).
# 없으면 조용히 넘어가지 않고 즉시 실패한다: 부트스트랩은 반쯤 되면 더 나쁘다.
AO_ROOT="${AO_ROOT:-/nonexistent}"
INIT=""
ASKEWLY_ROOT="$(set +u; printf "%s" "${CLAUDE_PLUGIN_ROOT}")"; [ -n "$ASKEWLY_ROOT" ] && [ -d "$ASKEWLY_ROOT/skills" ] || ASKEWLY_ROOT="$(ls -d "${CODEX_HOME:-$HOME/.codex}"/plugins/cache/*/askewly/*/ 2>/dev/null | sort -V | tail -1)"; [ -d "${ASKEWLY_ROOT%/}/skills" ] || echo "askewly 플러그인 설치 위치를 못 찾았다 — 플러그인이 설치됐는지 확인하라" >&2
for c in "${ASKEWLY_ROOT%/}/skills/harness-bootstrap/scripts/init-ai-readiness.sh" "$AO_ROOT/scripts/init-ai-readiness.sh"; do
  [ -f "$c" ] && INIT="$c" && break
done
[ -n "$INIT" ] || { echo "init-ai-readiness.sh 를 못 찾았다 — askewly 플러그인이 설치됐는지 확인하라(Claude Code `/plugin` · Codex `codex plugin list`)"; exit 1; }

bash "$INIT" "$PWD" --full
```

- 팩은 나중에 `bash "$INIT" "$PWD" --add <pack>` 로 하나씩(복수 지정 가능). 부팅 시점에는 주지 않는다.
- ⚠ **WSL 경로 변환(`/mnt/c/...`) 금지** — 이 환경의 bash 는 Git Bash 다. 구버전의 `/mnt/c` 지시가 실제 에러 원인이었다(2026-07-06 사용자 보고). PowerShell 에서 부르면 `bash -c "..."` 로 감싼다.
- 출력의 `[ok]`/`[skip]`/`[warn]` 라인을 모아 보고에 사용.

디자인 작업은 사용자 요청이 있을 때 별도로 진행한다.

## 4) 보고 (한 메시지)

1. 생성/스킵 파일 목록 (`[ok]`/`[skip]` 요약). 감지한 스택이 있으면 한 줄로 알리되 **분류로 쓰지 않는다**.
2. 다음 단계 2~3줄: CLAUDE.md 스택/규칙 채우기 → **북극성 세우기(§5)** → ROADMAP milestone 채우기 → 결정이 있거나 무감독으로 길게 갈 일이면 사용자가 `/harness-plan` 을 친다, 그 외는 그냥 진행 (빈 spec 은 계획 인터뷰(§2)가 사용자와 채운다 — 지금 다 채울 필요 없음).
3. 산출물별 파일은 **아직 없다**는 것과, 필요해질 때 `--add <pack>` 로 받는다는 것을 한 줄로 알린다. 웹 화면 디자인은 팩이 아니라 별도 디자인 스킬의 몫이다.

계획과 실행, 마감은 함께 설치한 세 스킬을 따른다.

## 5) 북극성 세우기 (설치 직후 — 건너뛰지 않는다)

설치가 끝나면 `CLAUDE.md` 맨 위 「북극성」 절이 채워졌는지 확인하고, **비어 있으면 이 절에서 직접 북극성 인터뷰를 한다**(`/harness-plan` 은 사용자가 이름을 불러야 켜지므로 모델이 스스로 들어가지 않는다). 부팅만 하고 북극성 없이 남겨두지 않는다 — 뒤따르는 milestone·계획서가 전부 이 절을 백링크한다. (2026-07-23 재조립 C4 로 구 `OBJECTIVE.md` 는 은퇴 — 스캐폴드가 이 절을 빈 채로 깔아 준다.)

- **인터뷰 순서**: ① README·기존 문서에서 읽을 수 있는 건 먼저 읽고, 레포가 무엇이고 누가 쓰는지 사용자에게 1~2문 묻는다 ② 후보 북극성 문구 1~3개를 대화로 제안한다 ③ 사용자가 고른·고친 문구를 되읽어 확인한다 ④ 명시 승인 뒤에만 `CLAUDE.md` 「북극성」 절에 그대로 기록한다.
- **문구는 사용자 소유**: 에이전트는 후보 북극성 문구를 대화로 제안하고, **사용자가 명시 승인한 뒤에만** 파일에 기록한다. 승인 전 자율 작성 금지 (북극성 소유권, 2026-07-19).
- 부팅 직후라 재료가 얇으면 북극성 설계의 **재료 수집(리서치) 단계**가 기본이다 — 생략은 "조사 불요 — <이유>" 명시 시만.
- **한 줄과 축을 함께 세운다**: 한 줄은 한 문장·80자 안팎, 수치·도구·주소·경로·백틱 없이 영역 이름만(규약 §1). 이어서 **움직이는 축 2~4개**(이름 + 무엇을 재나 — 문서·스크립트 수 같은 메커니즘 지표가 아니라 결과 쪽 측정값, 규약 §2)를 후보로 제안한다. 확정되면 `CLAUDE.md` 「북극성」 절을 규약 §3.1 양식(`### 북극성` 아래 한 줄 · `### 움직이는 축` 아래 `**이름** — 무엇을 재나`)으로 채운다. 승인된 문구와 축 이름을 대조한다.
- **상세 파일**: `docs/vision/NORTH-STAR-detail.md` 를 규약 §3.2 양식으로 깐다 — `# 북극성 상세` / `## 움직이는 축` / 축마다 `### <이름>` 아래 `지금 값`·`재는 법`·`좋아지는 방향`·`측정일` 네 칸(값을 모르면 `미측정`). 축 이름은 `CLAUDE.md` 와 글자 그대로 같게. 축 정의도 사용자 소유라 승인 후에만 기록한다.
- **설치 직후만이 아니다**: 이후 어느 세션이든 `CLAUDE.md` 에 「북극성」 절이 없거나 본문이 `(미정…)` 이면, 다른 일에 들어가기 전에 이 절의 인터뷰를 먼저 시작한다. 이때도 문구를 에이전트가 지어 넣지 않는다(승인 후에만 기록).
- 사용자가 "지금 말고"라고 하면 보고 마지막 줄에 남은 숙제로 한 줄 남기고 끝낸다.

## 주의

- **멱등 + additive**: 재실행해도 기존 파일 보존. 팩 추가는 manifest `packs_added` 에 누적된다 — 이건 *기록*이지 레포 분류가 아니다(분류 개념은 2026-07-23 폐지).
- repo 가 크거나 구조가 바뀌면 nested `AGENTS.md`/`CLAUDE.md` landmark 후보를 보고에 남긴다 (자동 생성은 없다. 무엇을 적는지는 프로젝트 규약 §1).

## 짝 스킬

- `/harness-plan` → `/harness-run` → `/harness-done` — 부팅 후 실제 작업 흐름(계획→구현·렌더 검증→마감)
- `/skill-creator` — 부팅 후 프로젝트 전용 스킬

## 출처

- jha0313/harness_framework 템플릿 흡수 (2026-05-14)
