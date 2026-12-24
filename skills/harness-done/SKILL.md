---
name: harness-done
description: >-
  하네스 흐름 3/3 — 완료. milestone DoD 확인 → 코드 리뷰(위험 leaf 만) → 완료 노트 → 마감 감사(계획서가 정하면) → 닫기(report_close·ROADMAP, push 없음) → 다음 milestone 연쇄까지의 마감을 담당한다. 진입은 사용자가 `/harness-done` 을 직접 치거나 `/harness-run` 이 milestone DoD 를 충족한 완료 경계에서 넘길 때뿐이다 — 하네스 진입점은 /harness-plan(사용자가 슬래시나 말로 이름을 부른다)이고 이 스킬은 그 연속 단계라 모델이 잇는다. "마감해줘" 같은 자연어만으로 새로 켜지 않는다. 예외는 중단 종결 하나 — 사용자가 `/harness-done drop <id>` 를 치거나 "이 milestone 접자"·"M1 중단하자"처럼 외부 결과로 milestone 을 접겠다고 명시하면 중단 갈래로 진입한다(모델이 스스로 중단을 판정하지는 않는다). 실행은 /harness-run, 새 계획은 /harness-plan.
---

# /harness-done — DoD 확인 → 마감 → 연쇄

> 3종 세트: `harness-plan` → `harness-run` → **`harness-done`**. 기계장치 경로·세션 초점:
> ```bash
> ASKEWLY_ROOT="$(set +u; printf "%s" "${CLAUDE_PLUGIN_ROOT}")"; [ -n "$ASKEWLY_ROOT" ] && [ -d "$ASKEWLY_ROOT/skills" ] || ASKEWLY_ROOT="$(ls -d "${CODEX_HOME:-$HOME/.codex}"/plugins/cache/*/askewly/*/ 2>/dev/null | sort -V | tail -1)"; [ -d "${ASKEWLY_ROOT%/}/skills" ] || echo "askewly 플러그인 설치 위치를 못 찾았다 — 플러그인이 설치됐는지 확인하라" >&2
> HARNESS_SCRIPTS="${ASKEWLY_ROOT%/}/skills/harness-run/scripts"
> HARNESS_ROOT="$(python "$HARNESS_SCRIPTS/harness_focus.py" resolve)"
> ```
> 의식은 줄여도 **검증 실행은 줄이지 않는다** — 검증은 실행 중(step 마다·마지막 재확인)에 실제로 돌리고, 마감은 그 기록을 확인한다.

## 완료 경계 순서

0. **발견 목록 처분** (2026-12-10 사용자 결정) — 계획서 `## finding 큐` 의 줄마다 `고침`·`기각`·`넘김 — <사유>` 가 붙어 있는지 본다. 처분 없는 줄이 있으면 **지금 고친다**(규칙은 `/harness-run` 「작업 중 찾은 것은 그 milestone 안에서 고친다」 — 리뷰·감사 지적과 같은 처분이다). `넘김` 사유는 다섯뿐이다: 날짜 · 데이터 축적 · 사용자 결정 · 다른 런타임·남의 레포 소유 · 정지 4종. 넘긴 줄만 HANDOFF 「이어서 할 일」/「기다리는 일」에 적고, 마감 보고에 `추가 작업: n건 고침 · m건 넘김(<사유>)` 한 줄로 올린다. 감사·리뷰가 「다음 세션이 볼 자리에 적으라」고 권해도 지금 고칠 수 있는 것은 고친다.
1. **DoD 확인** — 계획서 진행 로그에 `/harness-run` 이 마지막 step 뒤 자동으로 남긴 `reverify_steps.py` 재확인 한 줄(`재확인: 통과 n/m · 실패 없음 …` — 전 step Verify 재실행 결과)에 실패가 없는지 본다. `기계가 확인한 것 없음` 이면 단계마다 진행 로그의 확인 기록을 대조한다. 「확인 필요」·「건너뜀」으로 센 단계는 통과로 치지 않고 진행 로그의 확인 기록을 대조한다. **마감 단계는 아무것도 다시 돌리지 않는다**(결정 마감-2). 사용자 확인이 DoD 면 받은 원문을 확인한다 — 원문이 있어야 충족이다. 그 자리에서 1문: 계획·결정 로그 대비 벗어남(확장·누락)이 없나.
   - 펼친 계획의 메인에서는 마지막 갈래를 거둔 뒤 통합 단계에서 실행한 전체 검사 기록을 확인한다(ADR 0041). 출시·배포 직전이나 사용자가 별도 실행을 요청한 전체 검사는 해당 절차에서 실행한다.
2. **코드 리뷰 — 위험 leaf 가 있을 때만**(결정 마감-3). 계획서에 `Risk: 위험` leaf 가 있고 소스가 세션 레포 안이면 `/code-review medium <milestone 시작 직전 커밋>..HEAD`(강도는 **medium 고정**, 2026-11-17 사용자 결정) 에 계획서 경로와 사용자 합격선 한 줄, 그리고 **「테스트 품질도 본다 — 계획서 `Verify` 의 단언이 테스트에 실제로 있는가, 구현을 그대로 베낀 단언·경계값 누락·약화된 기존 테스트가 있는가」** 를 붙여 돌린다. 계획서에 `테스트 없음` leaf 가 있으면 그 사유가 맞는지도 리뷰 대상이다. 계획서 `마감 감사:` 가 **`안 함`일 때만** 프롬프트에 **명세 축 세 질문**도 붙인다(`함`이면 감사자가 같은 것을 본다): ① 계획서 leaf `Artifact` 가 요구한 것 중 **빠졌거나 반만 된 것** ② 계획서가 **요청하지 않은 변경** ③ 구현된 것처럼 보이지만 **동작이 틀린 것**. 지적 처분은 완료 노트에 축별로 적는다. 위험 leaf 가 없거나 소스 변경이 없으면 생략한다. 소스가 세션 레포 밖이면 내장은 구조적으로 못 보므로 **생략하고 4단계 감사자의 `교차` 축이 받는다**.
   - **같은 커밋을 두 번 리뷰하지 않는다** (ADR 0041, 2026-11-25 사용자 결정 — M213 은 갈래 6곳을 각각 리뷰한 뒤 메인이 전 범위를 다시 리뷰했다). **갈래**는 자기 커밋만: `$(git merge-base HEAD <base 브랜치>)..HEAD`(rebase 로 들어온 다른 갈래 커밋이 빠진다), 갈래당 1회. **펼친 계획의 메인**은 자기 커밋만: `git log --first-parent --format=%h <시작 직전 커밋>..HEAD` 목록을 대상으로 적고 「연속 범위가 아니다 — 각각 `git show --cc <sha>` 로 본다」를 붙인다(깨끗한 병합은 빈 diff, 손으로 푼 충돌만 남는다). 위험 leaf 가 있는지도 메인 계획서의 leaf 만 센다. 리뷰 반영 뒤에는 고친 부분의 관련 검사만 다시 돌리고 리뷰를 다시 걸지 않는다.
   - **지적은 판결이 아니라 주장이다.** 리뷰어는 대화를 못 봤다 — 반영 전에 지적마다 계획서 결정 로그·사용자 합격선·레포 실물과 대조하고, 어긋나는 지적은 **기각 + 이유 한 줄**(노트 `리뷰:` 에). 기각은 정상 처분이다(경위 `references/rationale.md`).
   - **맞다고 확인된 지적은 전부 마감 전에 고친다** (2026-11-17 사용자 결정 — 넘기면 계속 밀리고 안 한 것이 남는다). 처분은 `반영`·`기각` 둘뿐이다 — 노트 §2·finding 큐·다음 milestone 으로 이월하지 않는다. 대조해서 틀린 지적만 기각한다. 마감 감사(4단계) 지적도 같다. `--fix` 자동 적용은 기본이 아니다.
3. **완료 노트** — 리뷰 반영 커밋이 끝나 **HEAD 가 멈춘 뒤** 쓴다. **세 줄**이면 된다(결정 마감-5): `한 것:` · `못 한 것:`(없으면 없음) · `확인 방법:`(다시 확인하는 커맨드·절차). 절 제목은 요구하지 않는다. changeset 은 따로 쓰지 않는다(디렉터리를 새로 요구하지 않음). 실행 중 적은 Ruling 이 있으면 `한 것:` 끝에 `Ruling: 계획서 진행 로그 Ruling 1~n` 처럼 **가리키기만** 한다 — 본문을 다시 옮겨 적지 않는다(정본은 진행 로그 한 곳). 사용자가 뒤집을 수 있게 목록 본문은 마감 보고(채팅)에 올린다 — 뒤집히면 그 step 은 재실행 대상. 사용자가 볼 양을 정한 결정·사용자 소유 문서에 쓸 내용·앞으로 작업을 막는 새 규칙에 걸린 Ruling 은 목록 맨 위에 `확인 필요:` 로 올린다(멈추지 않는다 — 표시만). **이 스킬 디렉터리의 `templates/REPORT_TEMPLATE.md`** 를 바탕으로 `archive/reports/<date>-<id>-<slug>.md`. **짧게** — 논거·경위는 커밋에 있다.
   - **기계 사실은 손으로 쓰지 않는다**: 커밋 범위·HEAD·커밋 수·트리 상태·완료 step `Files` 의 git 추적은 `python <이 스킬 Base directory>/bin/report_evidence.py --root "$HARNESS_ROOT" --base <milestone 시작 직전 커밋> --plan <계획서> --write <노트>` 가 자동 블록으로 쓴다. exit 1 이면 블록의 경고(미커밋·추적 안 된 산출물)를 고치고 다시 돌린다. 커밋이 더 생기면 다시 돌린다 — `report_close` 가 블록 HEAD 를 현재 HEAD 와 대조해 거부한다.
   - 선택 줄: `리뷰:`(돌렸을 때 처분) · `감사:`(4단계 뒤, 있으면 원장에 옮겨짐) · `구현됨·미검증:` · `수확:`(kg 후보 ≤2).
   - **노트를 쓰며 둘을 맞춘다**:
     1. **게이트가 덮은 만큼만 주장한다** — 「전부 된다」고 쓰기 전에 그 게이트가 실제로 돈 입력(실물·fixture·일부·수동)을 본다. 6종 중 1종만 돌렸으면 1종이라고 쓴다. 돌리지 않은 검증은 `못 한 것:` 에.
     2. **못 채운 DoD 는 잔여로 적는 것만으로 닫히지 않는다** — 사용자 답을 받아 DoD 를 바꿨거나 받을 milestone 의 ROADMAP 블록으로 옮긴 뒤에만(답 원문은 계획서 진행 로그에) `못 한 것:` 에 적는다. 결정 로그나 정한 규칙에서 벗어난 것도 사용자 답이 있어야 한다 — Ruling 은 승인 범위 안의 구현 방법에만 쓴다. 사용자가 뺀 단계(진행 로그 `제외` 줄)는 단계 이름으로 적는다 — 빠지면 `report_close` 가 거부한다.
4. **마감 감사** — 계획에 감사가 있으면 완료 노트를 쓴 뒤 독립 검토를 받는다. 검토자가 없으면 사용자와 감사 방법을 정하고, 검토 전에는 닫지 않는다.
   - 넘기는 것 5개: 소스 레포 경로(교차면 레포·범위 쌍 전부) · 커밋 범위 · 계획서 경로 · **완료 노트 경로** · 사용자 합격선 한 줄. 하나라도 빠지면 감사자가 그 축을 `미확인` 으로 돌려준다.
   - 완료 조건, 규약, 문서와 구현의 일치, 실제 호출 경로, 관련 저장소를 대조한다.
   - **지적 처분은 2단계와 같다** — 대조 후 기각은 정상. 다만 `완료` 축의 막는 지적은 대개 **노트를 고쳐서** 닫는다(아직 `report_close` 전이라 수정이 정상 경로다). 반영으로 커밋이 생기면 `report_evidence.py --write` 를 다시 돌린다.
   - 결과를 노트 `감사:` 줄에 적는다. 감사자의 `판정하지 않은 것` 줄은 줄마다 넘길지 다시 볼지 정해 같은 줄에 붙인다 — 조용히 버리지 않는다. 안 돌렸으면 `감사: none — <계획 결정 | 조건 미해당 | 사용자 생략>`.
   - 위임했다면 작업자가 남긴 우려와 검증 결과를 확인한다.
   - 이 milestone 이 명령·필드·파일·스킬을 은퇴시켰으면 `python "$HARNESS_SCRIPTS/../../harness-done/bin/retire_check.py" --path <바꾼 경로> -- "<옛 이름>"…`(바꾼 레포 안에서, 범위를 좁혀) 가 잔존 0 이어야 마감한다 — 잔존이 있으면 고치거나 남길 이유를 완료 노트에 적는다.
   - **마감 보고(채팅)의 고정 두 줄** (2026-12-05 — 12-03 규칙 이행 점검: 회고 4건 중 2건만 온전, 환경 탓으로 못 돌린 검사에 줄이 없었다). 값이 없어도 줄을 빼지 않는다: `워커 회고: <찾은 것 한 줄 + 적은 곳 | 없음 | 워커 안 띄움>` · `못 돌림: <step-N · 명령 · 이유 | 없음>`. `못 돌림` 은 진행 로그와 맞춘다 — 네트워크·의존성·환경 탓으로 실행하지 못한 Verify·대신 확인 명령이 있는데 진행 로그에 `- 못 돌림 step-N: …` 줄이 없으면 지금 적고 올린다.
5. **닫기 + ROADMAP — 한 명령**: `python <이 스킬 Base directory>/bin/close_milestone.py --root "$HARNESS_ROOT" --report <노트> --task-id <id> --session <runtime:UUID> --milestone <ID> --summary "<사용자용 한 문장>" --plan <계획서>`. `report_close` → `roadmap_sync complete` → 계획서 `archive/plans/` 이동 → `repair-plan-pointers` → ROADMAP 이 150줄을 넘을 때만 `compact` → **`tmp/` 확인**(오래된 항목을 보고만 하고 자동 삭제하지 않는다. 건너뛰려면 `--keep-tmp`) 을 차례로 부르고, 실패하면 그 단계에서 멈춰 이름을 찍는다(고치고 같은 명령을 다시 — 끝난 단계는 건너뛴다). 그 뒤 스크립트가 끝에 찍은 `git add`·`git commit` 명령을 그대로 실행한다 — **push 는 하지 않는다**(결정 마감-7: push 는 사용자가 말할 때와 session-end 에서만). 경로를 손으로 다시 적지 않는다. 계획 승인 없이 마커가 `pending` 으로 남은 milestone 은 roadmap 단계가 거부한다 — 사용자가 마감을 승인했을 때만 `--force-roadmap` 을 더한다.
   - `report_close` 가 거부하는 것: 빈 노트·세 줄(`한 것:`·`못 한 것:`·`확인 방법:`) 누락·템플릿 표식 그대로인 줄, §3 자동 블록 없음·다른 커밋 기준. 평가 못 한 검사는 `평가 못 함: <왜>` 로 표면화한다 — 통과가 아니다. 미커밋 수정은 잡지 못한다.
6. 후속 작업이 승인 범위에 포함되는지 확인하고, 새 목표는 별도로 승인받는다.

**high-risk**(보안·결제·마이그레이션·대규모 diff·배포면)만 spec/quality 2축 + near-miss 기록으로 `ledger_append.py close` 경로를 탄다. 이 경로에는 전체 검사 대조가 없으니 필요하면 `suite_gate.py` 를 직접 돌려 결과를 확인하고 닫는다.

**크기 회고 한 줄** — 계획서 step 이 1개로 닫혔으면 그건 milestone 이 아니라 step 이었다. 노트에 적는다.

## 중단 종결 — 외부 결과로 접을 때 (2026-11-03 M24)

공모전 미선발·외부 일정 취소처럼 **바깥 결과로 milestone 을 접는** 경로다. 완료 경계 순서(1~6)를 타지 않는다 — 완료가 아니므로 DoD 확인·코드 리뷰·마감 감사는 없고, 「완료」로 기록되면 안 된다. 계획서·work-id 가 없는 milestone(ROADMAP 에만 있던 것)도 같은 흐름이다.

진입: 사용자가 `/harness-done drop <id>` 를 치거나 「이 milestone 접자」·「M1 중단하자」처럼 중단을 **명시**할 때만. 모델이 실패·지연을 보고 스스로 중단을 판정해 접지 않는다.

1. **중단 노트** — 이 스킬 디렉터리의 `templates/DROP_TEMPLATE.md` 로 `archive/reports/<date>-<id>-중단.md`. 세 절(중단 사유 · 동결 산출물 · 재개 조건)과 `근거:` 줄(외부 결과의 출처). 미커밋 변경·워크트리·브랜치는 **경로만 적고 손대지 않는다** — 정리는 사용자 별도 지시.
2. **기록** — `python "$HARNESS_SCRIPTS/report_close.py" <노트> --task-id <work-id 또는 milestone-id> --root "$HARNESS_ROOT" --drop [--milestone-id <id>]`. ledger 에 `task_dropped` 한 건만 남고, work 가 있으면 status `dropped`(이어가기 기록이 붙어 있으면 주인 세션이 달라도 함께 닫힌다), 없으면 ledger 기록만.
3. **ROADMAP** — `python "$HARNESS_SCRIPTS/roadmap_sync.py" drop --milestone <id> --evidence <노트> --reason "<한 줄>"` — 마커 `dropped` + 블록을 종결 섹션으로. 계획서가 있으면 `archive/plans/` 로 옮기고 `roadmap_sync.py repair-plan-pointers`.
4. **연쇄 후속** — `python "$HARNESS_SCRIPTS/harness_work_state.py" chain-remaining --root "$HARNESS_ROOT" --milestone-id <id>`. `remaining` 이 비어 있지 않으면 목록을 보여주고 **함께 접을 것을 사용자가 고른다**(선택 창 한 번, 복수 선택). 고른 것마다 1~3 을 같은 사유로 반복한다. 안 고른 것은 그대로 두되 **자동 연쇄(`next-chained`)를 돌리지 않는다** — 다음 착수는 사용자 지시로.
5. **커밋** — 노트·ROADMAP(·계획서 이동)을 `chore(roadmap): <id> dropped — <사유 한 줄>` 로 pathspec 커밋(push 없음 — push 는 사용자 요청·session-end, M33).

재개는 같은 id 로 되살리지 않는다 — 다시 하면 `/harness-plan` 으로 새 milestone 을 열고 중단 노트를 링크한다.

## ROADMAP 규칙

`ROADMAP.md` 는 milestone 상태만 관리하는 상위 장부(≤150줄)이고, 진행의 쓰기 정본은 계획서 체크박스다. 마커 형식(`harness:goal` 줄 + `harness:milestone` 블록의 `DoD`·`Evidence`·`Gap`·`Status`)은 `harness-run/scripts/roadmap_sync.py` 와 `session-end/bin/roadmap_parse.py` 가 읽는다 — 태그명·필드 키워드를 바꾸지 않는다.

- `DoD`·`Evidence` 없는 milestone 은 완료 처리하지 않는다. checkbox 만으로 완료 판단하지 않는다.
- `blocked`/`error` 는 완료 처리하지 않는다 — `- Blocked by:` 를 남기고 멈춘다.
- 150줄 초과 시 완료된 것부터 `docs/BACKLOG.md` 로 3~5줄 압축(`compact`). active/pending 은 자동 삭제 금지.
- 단일 컴포넌트·좁은 smoke 는 milestone 이 아니라 step 이다.

사용자 결정은 현재 런타임에서 직접 묻는다. 전용 검토자가 없으면 별도 검토가 필요한지 사용자에게 확인한다.
