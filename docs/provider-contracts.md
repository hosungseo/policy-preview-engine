# 역할별 공급사 계약과 검증 상태

(설계 결정 2026-11-28) 기본 문장 모델은 Claude Haiku 5.5, 판단 모델은 글로벌 업스테이지 Solar Decide입니다. TypeSafe Jev는 실측 전 선택지입니다. 모델·역할·원점은 긍정 허용 목록으로 고정합니다. 키가 있다는 사실과 API 실행 검증은 구분합니다.

## v1 예약 가정

기존 Anthropic과 TypeSafe의 입력 예약은 JSON 입력의 UTF-8 바이트 수 + 1,024라는 **가정**을 유지합니다. Anthropic의 2026-11-28 실제 유료 호출 75건에서는 정산이 예약 이하였습니다. 모든 문자열·미래 토큰화·schema wrapper의 수학적 보장은 아닙니다. 기존 짧은 입력 견적을 유지하고, 같은 입력 상한이 100,000을 넘으면 Haiku의 $0.50/$2.50 구간으로 예약합니다. 무료 토큰 세기 사전 호출은 하지 않습니다.

새 문장 공급사와 Solar 판단은 완성 요청 바이트 + 1,024에 1.5를 곱해 올린 값을 입력 상한 **가정**으로 예약합니다. 출력은 wire에 명시한 작업별 한도이며 Gemini의 생각 토큰도 이 한도와 출력 요금에 포함됩니다. 예상보다 많이 청구되면 실제 사용량을 기록하고 기존 비용 장부에서 후속 호출을 막습니다. 이 여유는 절대 비용 보증이 아닙니다. 향후 공식 tokenizer와 wrapper 상한으로 대체해야 합니다.

Upstage는 할인·Contributor·캐시·Batch 요금을 예약에 쓰지 않습니다. Mini는 $0.10/$0.40, Decide/Flash는 입력 $0.10/출력 무료입니다. 부가세 별도이며 1달러=1,600원의 기존 여유에 세금을 다시 곱하지 않습니다.

## 계약 근거와 아직 확인할 내용

| 역할·공급사 | wire | 가격(백만 토큰, 입력/출력) | 상태 |
|---|---|---|---|
| Anthropic 문장 | Messages, disabled thinking, low effort | $0.10/$0.50, 100k 초과 $0.50/$2.50 | 기존 실측, 이유·검토 구조화 출력 연결 시험 통과(2026-11-28) |
| OpenAI 문장 | Chat Completions, reasoning_effort=none | $0.10/$0.50 | 실측 전(검증 안 됨) |
| Google 문장 | generateContent, thinkingLevel=MINIMAL | $0.30/$2.50 | 실측 전(검증 안 됨), 생각 토큰 포함 |
| Upstage 문장 | Chat Completions, reasoning_effort=none | 예약 $0.10/$0.40 | global 문장 실측 전; KR Closed Beta, 현재 키 미승인 |
| TypeSafe 판단 | System One typed questions | $0.042/$0 | 실측 전(이번 키로 호출하지 않음) |
| Solar 판단 | System One typed questions | $0.10/$0 | global Solar Decide probe-verified (2026-11-28); Flash 실측 전; KR Closed Beta, 현재 키 미승인 |
| OpenAI/Google native Decisions | 공식 요청·응답 예제 미고정 | 입력 $0.10/출력 무료 | contract_pending, 유료 실행 불가 |
| 로컬 tev1:4b | loopback System One typed questions | 외부 API 비용 $0 | 설치 담당자의 모델·서버 확인 필요 |

문장 schema가 있어도 엔진의 원문 인용·칸별 검사·정책값 보존 검사를 생략하지 않습니다. Upstage 공식 구조화 출력 문서에서 response_format/json_schema/strict 필드를 확인해 고정했습니다. Google REST thinkingLevel은 SDK의 소문자가 아닌 MINIMAL enum입니다. 이 필드 확인은 유료 실측과 별개이며 로컬 validator를 유지합니다. OpenAI/Google native Decisions에는 TypeSafe의 wire를 추정해서 보내지 않습니다. 확인된 공식 예제를 고정하기 전에는 전송기를 만들 수 없습니다.

공식 근거(2026-11-28 조사):

- Anthropic: https://platform.claude.com/docs/en/about-claude/pricing · https://platform.claude.com/docs/en/build-with-claude/structured-outputs
- OpenAI: https://developers.openai.com/api/docs/models/gpt-6-luna · https://developers.openai.com/api/docs/guides/structured-outputs · https://developers.openai.com/api/docs/guides/decisions
- Google: https://ai.google.dev/api/generate-content · https://ai.google.dev/gemini-api/docs/thinking · https://ai.google.dev/gemini-api/docs/structured-output · https://ai.google.dev/gemini-api/docs/pricing
- Upstage: https://console.upstage.ai/docs/capabilities/generate/structured-outputs · https://console.upstage.ai/docs/models/solar-mini-4 · https://console.upstage.ai/docs/models/solar-decide · https://console.upstage.ai/docs/guides/region-usage.md

공식 자료를 확인했다는 사실을 실제 계정 접근·한국어 품질 검증으로 바꾸지 않습니다. Google 유료 프로젝트 여부는 사용자 확인이며 엔진이 계정을 보증하지 않습니다. 무료 등급의 학습·사람 검토 정책을 유료 API의 비학습 정책과 혼동하지 마세요.

## 2026-11-28 연결 시험 결과

Anthropic Haiku 5.5의 thinking disabled/low + 정형 이유 JSON은 `end_turn`으로 끝나 로컬 검사를 통과했습니다(입력 1,860·출력 227토큰). 이어진 검토 호출에서는 사용할 수 있는 응답을 받지 못했습니다. Upstage 한국 원점 `kr.api.upstage.ai`의 Solar Mini 4 첫 이유 호출도 응답·usage를 얻지 못해 멈췄습니다. 추가 승인된 Solar Decide KR의 첫 3문항 판단 호출은 HTTP 404로 실패했습니다. 2026-11-28 본문 없는 후속 경로 확인에서 한국 원점은 System One 판단 경로를 제공하지 않고, global 원점에만 해당 경로가 존재하는 것으로 확인했습니다. 한국 리전 Solar Decide·Flash는 사용 가능 목록에 올리지 않습니다. 당시에는 global을 호출하지 않았습니다. 이후 같은 날짜의 추가 승인으로 global Solar Decide의 연결을 확인했으며 현재 기본값은 해외 전송으로 표시합니다. beta 동의 403은 관측하지 않았고 Flash는 호출하지 않았습니다. 재시도나 global 우회는 없었습니다.

이 최초 시험만으로는 모델 전체의 새 계약을 probe-verified로 올릴 근거가 부족해 `check_setup`과 레지스트리의 미검증 상태를 유지합니다. OpenAI·Google은 실측 전, native Decisions는 pending 그대로입니다. 이 시험의 알려진 비용은 $0.0002995이며, 실패한 호출의 사용량 미상 예약을 합친 장부 계산액은 $0.0025880입니다. 실패를 0원으로 정산하지 않았습니다. 응답을 받지 못한 원인은 이번 기록만으로 특정할 수 없고, 추가 유료 시도에는 별도 승인이 필요합니다.

## 2026-11-28 추가 승인 후 상태

글로벌 원점의 Solar Decide는 한 번의 3문항 요청에서 온전한 확률 벡터를 반환했고 로컬 검사를 통과했습니다. 입력 1,164토큰·출력 3토큰, 입력만 과금되어 $0.0001164였고 3.306067초가 걸렸습니다. Flash는 호출하지 않았습니다. 이 확인 뒤 기본 판단 모델을 Solar Decide 글로벌로 바꾸고 날짜를 표시했습니다. 무료 예시는 2026-09-23 Jev로 미리 실행한 보관 결과 그대로입니다.

글로벌 목적지 표시는 **해외 전송(업스테이지 글로벌, 미국 AWS 위탁 가능)**입니다. [업스테이지 개인정보처리방침 제4조](https://www.upstage.ai/privacy-policy)는 미국 Amazon Web Services 위탁을 명시하고, [리전 안내](https://console.upstage.ai/docs/guides/region-usage.md)의 한국 전용 서비스는 Closed Beta로 별도 승인이 필요합니다. 현재 키는 KR 미승인이라 문장·판단 모두 거절합니다. 별도 계약·프로젝트 필요 여부는 설치 담당자가 확인해야 합니다. [Solar Decide 정책](https://console.upstage.ai/docs/models/solar-decide)에 따르면 API 입력은 모델 학습에 사용하지 않으며 서비스 제공에 필요한 경우 외에는 저장하지 않습니다. 이 정책과 출처를 견적·동의의 수신처 세부 항목에 남깁니다.

추가 승인된 진단에서 검토 code의 nullable enum이 HTTP 400 원인임을 확인했습니다. 문자열 enum과 null을 별도 anyOf 분기로 표현하자 최종 설정의 단일 호출이 end_turn으로 완료했습니다(입력 2,470·출력 329토큰, $0.0004115). JSON 검증과 기존 칸별 안전 필터는 유지했습니다. 두 제안 중 하나는 안전 필터에서 제외됐습니다. 이는 연결·응답 형식 확인이며 전체 관점의 품질 보장이 아닙니다.
