# 역할별 공급사 계약과 검증 상태

(설계 결정 2026-11-28) 기본 문장 모델은 Claude Haiku 5.5, 판단 모델은 TypeSafe Jev입니다. 모델·역할·원점은 긍정 허용 목록으로 고정합니다. 키가 있다는 사실과 API 실행 검증은 구분합니다.

## v1 예약 가정

기존 Anthropic과 TypeSafe의 입력 예약은 JSON 입력의 UTF-8 바이트 수 + 1,024라는 **가정**을 유지합니다. Anthropic의 2026-11-28 실제 유료 호출 75건에서는 정산이 예약 이하였습니다. 모든 문자열·미래 토큰화·schema wrapper의 수학적 보장은 아닙니다. 기존 짧은 입력 견적을 유지하고, 같은 입력 상한이 100,000을 넘으면 Haiku의 $0.50/$2.50 구간으로 예약합니다. 무료 토큰 세기 사전 호출은 하지 않습니다.

새 문장 공급사와 Solar 판단은 완성 요청 바이트 + 1,024에 1.5를 곱해 올린 값을 입력 상한 **가정**으로 예약합니다. 출력은 wire에 명시한 작업별 한도이며 Gemini의 생각 토큰도 이 한도와 출력 요금에 포함됩니다. 예상보다 많이 청구되면 실제 사용량을 기록하고 기존 비용 장부에서 후속 호출을 막습니다. 이 여유는 절대 비용 보증이 아닙니다. 향후 공식 tokenizer와 wrapper 상한으로 대체해야 합니다.

Upstage는 할인·Contributor·캐시·Batch 요금을 예약에 쓰지 않습니다. Mini는 $0.10/$0.40, Decide/Flash는 입력 $0.10/출력 무료입니다. 부가세 별도이며 1달러=1,600원의 기존 여유에 세금을 다시 곱하지 않습니다.

## 계약 근거와 아직 확인할 내용

| 역할·공급사 | wire | 가격(백만 토큰, 입력/출력) | 상태 |
|---|---|---|---|
| Anthropic 문장 | Messages, disabled thinking, low effort | $0.10/$0.50, 100k 초과 $0.50/$2.50 | 기존 실측, 구조화 출력 변경은 후속 실측 필요 |
| OpenAI 문장 | Chat Completions, reasoning_effort=none | $0.10/$0.50 | 실측 전(검증 안 됨) |
| Google 문장 | generateContent, thinkingLevel=MINIMAL | $0.30/$2.50 | 실측 전(검증 안 됨), 생각 토큰 포함 |
| Upstage 문장 | Chat Completions, reasoning_effort=none | 예약 $0.10/$0.40 | 실측 전(검증 안 됨), 한국 리전 모델 접근 별도 확인 |
| TypeSafe 판단 | System One typed questions | $0.042/$0 | 기존 계약, 새 실행의 키 유효성은 미확인 |
| Solar 판단 | System One typed questions | $0.10/$0 | 실측 전(검증 안 됨), beta 약관 접근 확인 필요 |
| OpenAI/Google native Decisions | 공식 요청·응답 예제 미고정 | 입력 $0.10/출력 무료 | contract_pending, 유료 실행 불가 |
| 로컬 tev1:4b | loopback System One typed questions | 외부 API 비용 $0 | 설치 담당자의 모델·서버 확인 필요 |

문장 schema가 있어도 엔진의 원문 인용·칸별 검사·정책값 보존 검사를 생략하지 않습니다. Upstage 공식 구조화 출력 문서에서 response_format/json_schema/strict 필드를 확인해 고정했습니다. Google REST thinkingLevel은 SDK의 소문자가 아닌 MINIMAL enum입니다. 이 필드 확인은 유료 실측과 별개이며 로컬 validator를 유지합니다. OpenAI/Google native Decisions에는 TypeSafe의 wire를 추정해서 보내지 않습니다. 확인된 공식 예제를 고정하기 전에는 전송기를 만들 수 없습니다.

공식 근거(2026-11-28 조사):

- Anthropic: https://platform.claude.com/docs/en/about-claude/pricing · https://platform.claude.com/docs/en/build-with-claude/structured-outputs
- OpenAI: https://developers.openai.com/api/docs/models/gpt-6-luna · https://developers.openai.com/api/docs/guides/structured-outputs · https://developers.openai.com/api/docs/guides/decisions
- Google: https://ai.google.dev/api/generate-content · https://ai.google.dev/gemini-api/docs/thinking · https://ai.google.dev/gemini-api/docs/structured-output · https://ai.google.dev/gemini-api/docs/pricing
- Upstage: https://console.upstage.ai/docs/capabilities/generate/structured-outputs · https://console.upstage.ai/docs/models/solar-mini-4 · https://console.upstage.ai/docs/models/solar-decide · https://console.upstage.ai/docs/guides/region-usage.md

공식 자료를 확인했다는 사실을 실제 계정 접근·한국어 품질 검증으로 바꾸지 않습니다. Google 유료 프로젝트 여부는 사용자 확인이며 엔진이 계정을 보증하지 않습니다. 무료 등급의 학습·사람 검토 정책을 유료 API의 비학습 정책과 혼동하지 마세요.
