# policy-preview-engine v1.0.0: 역할별 BYOK 공급사 설계

작성일: 2026-11-28 · 상태: v1 구현 계약, 유료 probe는 별도 승인
구현 기준: `feat/egm-p1`, `f7a5cdd`. 기존 단계와 아래 역할별 BYOK 결정은 함께 적용한다.
아래 코드 연결점은 구현 함수의 현재 위치로 다시 연결했다. 줄 번호는 변경될 수 있으므로 함수 이름과 계약을 함께 확인한다.

## 1. 결정과 범위

2026-11-28 설계 결정으로 문장 역할과 판단 역할 모두 공급사별 사용자 키(BYOK)를 허용한다. 기본값은 문장 Anthropic `claude-haiku-5-5`(thinking disabled, effort low), 판단 글로벌 업스테이지 `solar-decide`다(2026-11-28 추가 승인·연결 확인). TypeSafe `jev-latest`는 실측 전 선택지다. 문장 역할은 이유 수집·정리, 관점 다섯 개, `law_extract`, `law_judge`를 맡는다. 여기서 `law_judge`는 문장 역할이며 찬반 판단 역할과 다르다. 판단 역할은 합성 인물 한 명의 찬성/반대/모름과 기본·대조 문장·역순 변형을 맡는다.

후속 설계 결정(같은 날짜)이 최초 요청보다 우선한다. v1 공급사는 Anthropic·OpenAI·Google·Upstage, 판단 전용 기존 TypeSafe와 로컬 tev1이다. Upstage 한국 리전은 Closed Beta, 승인 필요(현재 키 미승인, 2026-11-28)로 사용할 수 없다. 국내 표시는 처리 위치를 뜻하며 회사 국적이나 호스트 철자가 근거가 아니다. 기존 설계의 “문장 모델은 Anthropic만”과 Q13은 이번 결정으로 대체한다(`docs/design/egm-review-loop.md:211`). Q11의 고정 주소 원칙과 로컬 tev1 예외는 유지한다(관련 함수 참조). 찬반 다시 묻기·찾기 시험의 출시 범위와 플래그는 확대하지 않는다(관련 함수 참조).

공급사 근거는 docs/provider-contracts.md의 공식 자료 목록과 2026-11-28 조사표의 확인된 내용만 사용한다. 조사표가 “확인 필요”라고 한 항목은 이 문서에서 확정으로 바꾸지 않는다. 모델 기능과 실제 계정·리전 접근 성공도 구분한다. 별도 무료 모델 목록 조회 기록도 참조한다(§10). 확인되지 않은 wire 계약은 guessed JSON으로 구현하지 않고 §12의 계약 확정 작업으로 닫는다.

| 검토했으나 v1에서 제외 | 이유·후속 조건 |
|---|---|
| Naver CLOVA Studio / HyperCLOVA X / `HCX-DASH-002` | **설계 결정 2026-11-28**. 활성 레지스트리·선택 메뉴·키 설정·시험 조합·README·마케팅에 넣지 않는다. 이 제외 기록만 남긴다. 재도입은 새 설계 결정과 조사표의 요금 단위·학습 이용·처리 보장·logprobs 등 미확인 항목 해소 뒤 별도 설계한다. |
| LG EXAONE `k-exaone_v2.5`, `api.exaone.ai` | 조사표 §4: 비상업 전용, 제3자가 호출하는 제품 연동 금지, 입력·결과 학습 이용(거부 전), 키 30일, thinking 기본 max이며 off 미문서화. v1 배포물의 호출 분기를 삭제하고 설정 단계에서 거절한다. 상용 계약·추론 최소화·처리 위치를 새로 검증해야 한다. |
| KT Mi:dm, SKT A.X, Kakao Kanana | 공식 일반 상용 API 요금과 국내 처리 확인 부족. 해외 중개(OpenRouter)를 국내 처리로 표시하지 않는다. 후속 연구 후보로만 남긴다. |
| 중국 계열 공급사·모델, 범용 중개, `-contributor` 모델 | 확정된 중국 계열 제외 및 학습 비동의 원칙. 회사·모델·실제 제공 원점을 모두 긍정 허용 목록으로 통제한다. 가격이 싸다는 이유로 자동 추가하지 않는다. |

## 2. 구현 코드 연결점

| 현재 코드 | 역할 |
|---|---|
| `engine/pp/service.py:40` (`Credentials`) · `engine/pp/service.py:194` (`_api_transport`) · `engine/pp/service.py:411` (`model_prices`) | 선택한 역할의 비밀 필드, 고정 어댑터, 레지스트리 가격 shim |
| `engine/pp/providers.py:207` (`resolve_config`) · `engine/pp/providers.py:267` (`PreparedRequest`) | 불변 설정·허용 목록·준비 상태·계약 pin·가격/상한 가정 |
| `engine/pp/llm.py:44` (`use_transport`) · `engine/pp/llm.py:238` (`complete_json`) | 동일 prepared 요청의 예약과 발송, 기존 JSON·업무 검증 유지 |
| `engine/pp/mcp_setup.py:83` (`preflight`) · `engine/pp/mcp_setup.py:141` (`model_transport`) · `engine/pp/mcp_setup.py:171` (`check_setup`) | 역할별 키 요구, 읽기 전용 준비 확인과 실측 전 표시 |
| `engine/pp/provider_adapters/sentence.py:9` (`prepare`) · `engine/pp/provider_adapters/sentence.py:46` (`parse`) | 네 공급사 정형 요청, 완료 사유·usage 정규화 |
| `engine/pp/jev.py:72` (`ask_transport`) · `engine/pp/jev.py:370` (`evaluate`) | 기존 facade와 선택 명료성 TypeSafe 분리 |
| `engine/pp/decision.py:27` (`normalize`) · `engine/pp/decision.py:52` (`from_logprobs`) · `engine/pp/decision.py:59` (`from_word`) | 엄격한 벡터·동률 정책, 명시적 향후 측정 방식 |
| `engine/pp/numbers.py:86` (`plan`) · `engine/pp/numbers.py:132` (`judge`) · `engine/pp/numbers.py:173` (`distribution`) | 세 문항·표본·집계 유지, 실패한 전체 분포 숨김 |
| `engine/pp/budget.py:229` (`Budget.attempt`) | prepared 가격·토큰 상한·호출별 fsync·실제 비용 초과 기록 |
| `engine/pp/recipients.py:46` (`review`) · `engine/pp/recipients.py:52` (`law_check`) · `engine/pp/recipients.py:61` (`ask`) | 같은 설정의 단계별 실제 보내는 곳과 실측 상태 |
| `engine/pp/run_plans.py:12` (`environment`) · `engine/pp/run_plans.py:40` (`Plans.resolve`) | 계약·모델·리전·가격·마스킹·출력 규칙 변경 시 재견적 |
| `engine/pp/review_experience.py:15` (`estimate`) · `engine/pp/review_experience.py:81` (`ReviewExperience.start_review`) | 검토 견적과 큐 설정 고정 |
| `engine/pp/law_check.py:49` (`estimate`) · `engine/pp/law_check.py:566` (`policy`) | 법령 최대 입력과 세 번 재시도 여유의 큰 값 예약 |
| `engine/pp/provider_http.py:13` (`validate_url`) · `engine/pp/provider_http.py:47` (`connect_socket`) · `engine/pp/provider_http.py:98` (`send`) | 정확한 원점, 검증 IP 연결·TLS 호스트 유지, redirect·proxy 금지 |

최종 출시 결정(2026-11-28): 배포되는 모든 경로에 같은 공급사·마스킹·동의·사전 예약 경계를 적용하거나 유료 실행을 끈다. `ppservice` 유료 경로는 기본 비활성이고 운영자 플래그만으로 재활성화되지 않는다. 심층 `pipeline.Run`은 저장 견적의 `plan_id`와 공통 월 장부 사전 예약을 요구한다. 유료 compare·series는 v1에서 비활성이다.

## 3. 단일 레지스트리와 요청 계약

### 3.1 자료형 및 실행 흐름

새 `engine/pp/providers.py`에는 immutable `ProviderSpec`, `ModelSpec`, `PriceSpec`, `TokenBoundSpec`와 `resolve_config()`만 둔다. 실제 전송은 `engine/pp/provider_adapters/sentence.py`와 `native_decision.py` 및 `engine/pp/provider_http.py`, 판단 공통 계약은 `engine/pp/decision.py`에 둔다. 기존 `llm.complete_json`·`jev.evaluate` API는 유지할 수 있으나 전역 env를 매 호출 다시 읽지 않는다.

```python
ProviderSpec(id, allowed_origins, auth_env, sentence_models, decision_models,
             region_options, destination, contract_version)
ModelSpec(id, role, adapter, thinking, schema_mode, output_caps,
          measurement_kind, price_id, token_bound_id, readiness)
PriceSpec(id, currency, input_per_million, output_per_million,
          reservation_input_per_million, reservation_output_per_million,
          tax_policy, valid_from, valid_until, source_revision)
ResolvedConfig(sentence, decision, mode, optional_clarity, fingerprint)
PreparedRequest(provider, role, model, origin, path, body, output_cap,
                schema_hash, token_bound, price_id, adapter_version)
# secret/header는 PreparedRequest의 저장·repr·fingerprint 대상이 아니다.
```

흐름은 `공개 확인 → 마스킹 → resolve_config → prepare → 견적/수신처 → plan 저장 → 사용자 동의 → 동일 설정 재검증 → 월 예약 → 호출별 예약/fsync → 원점 검사/발송 → usage/출력 정규화 → 기존 검증/안전 관문 → 정산`이다. 견적의 prepare는 네트워크 없는 순수 함수다. worker thread에는 기존 context 복사 executor를 써 설정·예산·키 문맥을 함께 전파한다(`engine/pp/budget.py:49`).

`readiness`는 `contract_pending | probe_pending | verified | disabled`로 나눈다. offline 구현·가짜 전송 검증은 미확인 계약도 설계된 인터페이스 수준에서 진행할 수 있으나, guessed fixture만으로 verified로 승격하지 않는다. 공개 실행은 계약·가격이 확인되고 §6.2의 예약 가정을 고지한 항목만, 국내 사용 가능 문구는 해당 모델·리전의 실제 probe까지 통과한 항목만 사용한다. 키 존재는 verified가 아니다.

### 3.2 공급사 × 역할 레지스트리

아래 호스트는 설정 가능한 URL이 아니라 코드 상수다. HTTPS, 443, 정확한 hostname·정해진 path만 허용한다. 표의 `/v1` 등은 전체 path의 prefix이며 arbitrary suffix를 받지 않는다. OpenAI의 한국 저장 원점은 v1에서 지원하지 않아 기본 해외 원점만 둔다. Upstage만 `global|kr` 선택을 제공한다.

| 공급사 × 역할 | 모델 ID | 허용 호스트·path / wire | 인증 env → header | 목적지 라벨 |
|---|---|---|---|---|
| Anthropic × sentence(기본) | `claude-haiku-5-5` | `api.anthropic.com` `/v1/messages`, native Messages | `ANTHROPIC_API_KEY` → `x-api-key`, 고정 `anthropic-version` | `해외 서버 전송(Anthropic, 미국)` |
| Anthropic × decision | 없음 | v1 비지원, 다른 역할로 몰래 재사용하지 않음 | 해당 없음 | 해당 없음 |
| OpenAI × sentence | `gpt-6-luna` | `api.openai.com` `/v1/chat/completions`, OpenAI native Chat Completions(base `https://api.openai.com/v1`) | `OPENAI_API_KEY` → Bearer | `해외 서버 전송(OpenAI)` |
| OpenAI × decision | `gpt-6-luna` | `api.openai.com` `/v1/decisions`, native Decisions | `OPENAI_API_KEY` → Bearer | `해외 서버 전송(OpenAI)` |
| Google × sentence | `gemini-3.5-flash-lite` | `generativelanguage.googleapis.com` `/v1beta/models/gemini-3.5-flash-lite:generateContent`, native. 공식 호환 base `https://generativelanguage.googleapis.com/v1beta/openai/`는 조사된 사실이나 이 설계의 기본 경로로 쓰지 않음 | `GEMINI_API_KEY` → `x-goog-api-key`(URL query 금지) | `해외 서버 전송(Google)` |
| Google × decision | `gemini-decision-1` | 같은 호스트 `/v1beta/decisions`, native, **beta** 표시. GA 여부 확인 필요 | `GEMINI_API_KEY` → `x-goog-api-key` | `해외 서버 전송(Google)` |
| Upstage × sentence | `solar-mini-4`, 고정 snapshot 선택 `solar-mini-4-260922` | `kr.api.upstage.ai` 또는 `api.upstage.ai`, `/v1/chat/completions`, OpenAI 호환 base `https://{host}/v1` | `UPSTAGE_API_KEY` → Bearer | KR: 현재 키 미승인으로 사용 불가; global: `해외 전송(업스테이지 글로벌, 미국 AWS 위탁 가능)` |
| Upstage × decision(기본 글로벌) | `solar-decide`, `solar-decide-flash` | 같은 두 호스트 `/v1/systemone`, native System One(**beta**) | `UPSTAGE_API_KEY` → Bearer | 위와 같음 |
| TypeSafe × sentence | 없음 | v1 비지원 | 해당 없음 | 해당 없음 |
| TypeSafe × decision(선택) | `jev-latest` | `api.typesafe.ai` `/v1/systemone`, 기존 native | `TYPESAFE_API_KEY` → Bearer | `TypeSafe(서버 위치 확인 필요)` |
| local × decision | `tev1:4b` | 기존 `PP_JEV_URL`로 지정한 loopback 주소의 기존 typed System One 호환 계약, §8.2의 예외 검증 필요 | 선택 `PP_JEV_API_KEY`만. hosted 키 금지 | `로컬 주소(기관 내부 처리 여부는 설치 담당자 확인)` |
| mock × 두 역할 | `mock` | 네트워크 없음, 전역 체험이 최우선 | 키 읽기 불필요 | `외부 전송 없음(0원 체험)` |

`jev-latest`는 기존 alias 그대로 두되 반환 model 또는 version을 허용된 영수증 필드에 기록하고, alias 응답을 불변 snapshot이라고 주장하지 않는다. `solar-jev`는 카탈로그에 있어도 v1 허용 목록에 넣지 않는다(§12).

### 3.3 문장 요청 모양·추론·구조화 출력

공통 출력 상한 `C(task) = min(사용자 Limits.max_output_tokens, 작업 상한, 모델의 확인된 출력 상한)`을 실제 wire에 명시한다. 기존 작업 상한은 `review_lens=3000`, `law_extract=2000`, `law_judge=1000`, `react=1024`, reader 계열 512이고 미지정 작업은 현행 16384를 유지한다(`engine/pp/budget.py:41`). 모델의 지원 최대치가 작업에 부족하면 실행 준비 불가로 표시하거나 사전에 명시한 더 작은 상한으로 새 견적한다. 호출 도중 출력 길이를 늘리지 않는다.

| 문장 공급사 | 요청 모양(설계) | thinking/reasoning | structured output / json_schema | logprobs |
|---|---|---|---|---|
| Anthropic | `{model, system, messages:[{role:'user',content:prompt}], max_tokens:C, thinking:{type:'disabled'}, output_config:{effort:'low'}}` | 병행 변경의 disabled+low를 그대로 유지. low만으로 disabled를 대체하지 않음 | 공식 structured-outputs의 output_config.format 계약으로 react와 review_lens JSON schema를 고정. 기존 실측과 새 schema 실측은 구분하며 로컬 validator 유지 | 이 역할에 불필요, 미요청/미확인 |
| OpenAI | `{model,messages:[system,user],reasoning_effort:'none',max_completion_tokens:C,response_format:...}` | **반드시 `reasoning_effort:'none'`**. Responses의 `reasoning.effort`와 혼용하지 않음 | structured outputs 확인됨. `response_format:{type:'json_schema',json_schema:{name,strict:true,schema}}` 사용 계획, 해당 모델의 정확한 Chat 필드와 schema subset은 fixture로 확정 | none일 때 사용 가능 확인. 문장 역할에서는 요청하지 않음 |
| Google | `{systemInstruction,contents,generationConfig:{maxOutputTokens:C,thinkingConfig:...,responseMimeType:'application/json',responseJsonSchema:S}}`의 native 계약으로 구현 | 조사표에서 기본 minimal만 확인, 완전 off는 미확인. REST `thinkingLevel:'MINIMAL'`을 공식 generateContent 참조와 모델별 thinking 표로 확인해 고정(2026-11-28). **0 budget=off라고 추정하지 않음** | structured outputs 지원 확인. 위 세부 키·지원 schema subset은 계약 확정 대상. JSON MIME과 로컬 validator를 같이 사용 | 확인 필요. 기능 false/unknown으로 취급, 요청하지 않음 |
| Upstage | `{model,messages:[system,user],reasoning_effort:'none',max_tokens:C,response_format:...}` | none은 off로 확인됨. 생략·null·minimal도 off지만 wire는 none으로 통일 | structured output Supported는 확인. 공식 structured-outputs 문서의 response_format/json_schema/name/strict/schema 예제를 2026-11-28 확인해 고정. 로컬 validator 유지 | 확인 필요. 요청하지 않음 |

Google의 minimal은 “추론을 완전히 없앰”이라는 뜻이 아니다. thinking 토큰이 나오면 출력 비용과 한도에 포함한다. `maxOutputTokens`가 reasoning+visible 총량을 제한하는지, usage에서 두 값이 중복되는지 확인하기 전에는 §6.2의 전체 출력 상한을 예약한다. includeThoughts=false는 내용 표시 제어일 수 있으므로 thinking-off로 취급하지 않는다. schema 미지원·필드 400이 나오면 즉석에서 필드를 제거해 다른 계약으로 재시도하지 않는다. 계약을 수정하고 재견적한다.

`complete_json`의 JSON 파싱과 업무 validator는 모든 공급사에서 필수다(`engine/pp/llm.py:238`). strict schema도 법령 인용·원문 값 보존·개인정보 검사 대체가 아니다. 완료 사유가 `length`, `max_tokens`, `MAX_TOKENS`이면 JSON이 우연히 파싱되어도 성공으로 처리하지 않는다. 정해진 재시도 한도 내 같은 cap으로 재시도하고, 실패하면 검토는 format_error/미완료, law_extract는 실패, law_judge는 해당 주장 확인 필요로 기존 정책을 따른다(`engine/pp/review_lenses.py:119`, `engine/pp/law_check.py:400`). refusal·safety block·빈 content도 고정 내부 오류 코드로 바꾸고 원문을 저장하지 않는다.

## 4. 판단 어댑터

### 4.1 엔진 계약과 Jev 호환

기존 `jev.evaluate(state, questions, label=...)`가 내는 `{model, answers:{qid:{type:'choice',choice,probabilities}}, usage:{input_tokens,output_tokens}}` 형태를 경계 계약으로 유지한다(`engine/pp/jev.py:370`). `numbers.judge`가 만드는 `base/control/reversed`, 선택지 설명과 인물 설정, 마스킹, 표본/seed는 공급사별로 바꾸지 않는다(`engine/pp/numbers.py:130`). `noul`·score를 새 범용 모델로 어림 구현하지 않는다. 기존 TypeSafe clarity는 계속 TypeSafe 전용 capability이며 그 수신처·요금도 별도 표기한다(`engine/pp/service.py:203`).

`probabilities`는 `support,oppose,unknown` 세 키만, 유한한 [0,1], 합이 1±0.002일 때만 정규화한다. 음수·NaN·누락 선택지·임의 질문 ID·크게 틀린 합은 오류다. 현재 sanitizer가 범위까지 보장하지 않으므로 공통 decision 경계에서 추가 검사한다(`engine/pp/provider_safety.py:34`, `engine/pp/numbers.py:132`). `choice`는 유효 벡터 argmax이며 동률은 unknown 우선, 다음 support/oppose 고정 순서로 처리하고 tie 정책 버전을 기록한다. 현재 `max(STANCES,...)`의 동률 규칙도 이와 일치시킨다(`engine/pp/numbers.py:132`). confidence는 API가 정의한 값만 보존하고 자체 확률 최대치를 confidence로 위장하지 않는다.

안전한 추가 메타데이터 `measurement_kind = native_distribution | constrained_logprobs | one_hot`, `provider/model/adapter_version`, `question_variant`, `finish_status`, `refused_n/failed_n/requested_n/completed_n`을 별도 허용 목록으로 저장한다. 현재 provider_safety가 임의 필드를 제거하므로 명시 확장이 필요하다(`engine/pp/provider_safety.py:34`). 캐시에는 sanitized 결과만 들어간다. cache key는 원점+공급사+모델+adapter/schema/prompt/measurement 버전+직렬화 요청+선택지 **순서**다. 같은 JSON이라도 공급사가 다르면 공유하지 않는다(기존 원점 분리 `engine/pp/jev.py:370`). 사용자 키 원문은 캐시에 넣지 않고 요청 키를 사용하는 공개 실행은 기존처럼 디스크 캐시를 끈다(관련 함수 참조).

### 4.2 native Decisions 우선

| 어댑터 | wire/호출 단위 | 결과 변환 | 비용·예약 |
|---|---|---|---|
| TypeSafe Jev | 현행 `{state,model,questions}` 한 요청에 3문항 | 현행 typed choice 벡터 검증 | 입력 $0.042/M, 출력 무료. 실제 직렬화 body의 입력 상한만 예약 |
| Solar Decide/Flash | `/v1/systemone`, 현행과 같은 한 요청에 3문항(`engine/pp/jev.py:370`) | typed 결과를 동일 검사. beta opt-in 오류 별도 처리 | 입력 $0.10/M, 출력 무료. 할인 추측 없음 |
| OpenAI Decisions | `/v1/decisions`, `gpt-6-luna`, native 범주형 선택지와 state. v1 구현은 문항당 1요청, 인물당 3요청으로 고정해 비용 계획 | 범주 label을 내부 stance key로 명시 매핑. 확률/정규화 점수의 공식 의미를 확인한 전용 parser | 입력 $0.10/M, 출력 무료(조사표 확인). state가 3번 전송되면 3번 예약. “3문항을 1번 보냄” 가격으로 잡지 않음 |
| Google Decisions | `/v1beta/decisions`, `gemini-decision-1`, beta, 문항당 1요청(3/person) | 전용 native parser, TypeSafe 형식이라고 가정하지 않음 | 입력 $0.10/M, 출력 0. usage 누락은 0원이 아니라 예약액 유지 |
| local tev1 | 현행 typed System One 호환, 모델 `tev1:4b`만 | 현행과 동일. hosted 모델과 캐시 분리 | 외부 API 비용 0, 전력·기기 비용 제외. 출력 크기·호출·시간 한도는 유지 |

조사표가 확정한 신규 native API 정보는 endpoint/model/가격까지다. OpenAI·Google의 정확한 request key, 범주 schema, 확률 필드, usage field, refusal 표식, 다문항 기능·길이 제한은 **확인 필요**다. 이를 `state/questions` JSON으로 임의 전송하지 않는다. 구현 첫 단계에서 공식 request/response 예제를 문서 근거와 함께 fixture에 고정하고 `render_native_question`·`parse_native_decision`을 완성한다. 최소 계약은 3개의 명시 label, 그 label과 대응하는 확률/정의된 점수, usage다. native가 선택 하나만 반환한다면 그 결과는 one_hot로 분류한다. native 사용 실패를 이유로 문장 API로 조용히 전환하지 않는다.

### 4.3 판단 특화 API가 없는 경우의 확장 계약

현재 활성 v1 hosted 판단 공급사는 모두 native API를 우선한다. 다만 미래 공급사 추가와 native 대체를 **명시적으로 선택한 계약**을 위해 아래 두 capability를 구현 가능한 독립 모듈로 둔다. 그 capability가 검증되기 전 env로 활성화하지 않는다. Anthropic을 새로운 판단 선택지로 추가하는 작업은 이번 범위가 아니다.

1. **constrained_logprobs**: 세 답을 tokenizer에서 각각 단일 토큰인 `A/B/C`에 매핑한다. 해당 모델 tokenizer·공백 변형·토큰 ID를 공식 계약으로 확인하고, 실제 유효 답 공간을 세 토큰으로 제한할 수 있을 때 `max_tokens` 또는 `max_completion_tokens=1`, reasoning off, logprobs/top_logprobs를 사용한다. logit_bias만으로 완전 제약됐다고 주장하지 않는다. 세 label의 logprob가 모두 있으면 안정적 softmax `p_i=exp(l_i-m)/Σexp(l_j-m)`으로 내부 stance 벡터를 만든다. 순서 변형에서는 문자 위치가 아닌 매핑된 뜻으로 되돌린다. 예: log(0.6), log(0.3), log(0.1) → 0.6/0.3/0.1. top-k에서 빠진 label은 0으로 채우지 않는다. 제약되지 않은 vocabulary에서 조건부 정규화했다면 `conditional_on_allowed_labels`를 기록하며 native와 동일 보정이라고 표현하지 않는다. 토큰 분할·누락이 있으면 실패 또는 사전에 선택한 one_hot 모드로 **새 견적**한다.
2. **one_hot**: 공급사가 강제 1토큰/logprobs를 제공하지 않으면 `찬성|반대|모름` 한 단어만 답하게 한다. 짧은 답도 한국어 여러 토큰일 수 있으므로 출력 cap은 **16토큰**(전체 추론 포함이 검증된 모델만), reasoning off/minimal 조건을 충족해야 한다. 앞뒤 whitespace만 제거하고 정확한 세 값만 받는다. 추가 문장·설명·코드블록·refusal을 모름으로 바꾸지 않는다. 선택의 벡터는 해당 항목 1, 나머지 0이다. 이는 단일 선택 빈도이지 모델 확률 추정이 아니다.

두 방식 모두 입력+출력 과금으로 예약한다. output rate=0인 native와 같은 input-only 공식을 쓰지 않는다. logprob 요청 자체에 별도 요금이 있으면 PriceSpec에 가산하며, 미확인 요금이면 활성화하지 않는다.

### 4.4 모름·거부·집계의 비교 가능성

“정보 부족/입장 미정”이라는 **유효 선택**만 unknown이다. content filter·refusal·timeout·인증 실패·유효하지 않은 확률은 별도 실패다. v1은 기존 전체 판단 실패 정책을 보존해 분포 단계가 완성되지 않으면 성공 표본만 골라 정상 분포로 표시하지 않는다. 이미 쓴 비용을 정산하고 `decision_incomplete`, 실패/거부 수, requested/completed 수를 제공한다. 일부 결과를 진단에 보존하더라도 전체 분포/흔들림 수치는 숨긴다. 다른 모델·문장 소표본으로 자동 대체하지 않는다. 판단 미설정 때의 기존 문장 소표본 fallback은 견적에 명시된 경우에만 별도 source로 유지한다(`engine/pp/numbers.py:91`).

현재 확률 평균은 `Σpersona p_i / N`, 기본·대조·역순 간 최대 차이, 최소 3%p·7%p 불안정 문턱이다(`engine/pp/numbers.py:169`). native/logprobs에서도 이를 유지한다. one_hot도 같은 평균식을 계산할 수 있지만 `count_kind='selected'`, “단일 선택 건수”로 표시하도록 기존 source만 보는 `count_kind` 분기를 바꾼다(관련 함수 참조). 공급사/측정 방식이 다른 결과는 전후 효과나 정밀도 개선으로 해석하지 않는다. 비교 화면·저장본은 provider, model, method, prompt version을 나란히 표시하고 동일 표본·문항·seed·옵션 순서의 보정을 거친 경우에만 비교한다. 로컬 tev1도 형식 호환이 성능 동등성을 보장하지 않는다.

## 5. 선택 UX와 키

### 5.1 환경변수와 우선순위

| 변수 | 기본값/허용 값 | 규칙 |
|---|---|---|
| `PP_SENTENCE_PROVIDER` | `anthropic`; `openai|google|upstage` | 실제 활성화된 sentence 모델만. URL 인자 없음 |
| `PP_SENTENCE_MODEL` | 공급사 표의 기본 모델 | 해당 공급사×역할 모델 허용 목록에서만 선택 |
| `PP_DECISION_PROVIDER` | `typesafe`; `openai|google|upstage|local` | 미설정이면 Jev. `none`을 명시 지원하여 이유만 실행할 수 있음 |
| `PP_DECISION_MODEL` | `jev-latest`; 선택 공급사 기본 | `solar-decide-flash`와 검증된 snapshot만 추가 선택 |
| `PP_UPSTAGE_REGION` | 기존 `global`; `kr` | 국내를 원하면 사용자가 명시 `kr`. 실패 시 global로 자동 전환 금지 |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `UPSTAGE_API_KEY`, `TYPESAFE_API_KEY` | 없음 | 선택한 역할에 해당하는 키만 사용. 여러 역할이 같은 공급사면 같은 키 가능 |
| `PP_GOOGLE_BILLING_TIER` | 미확인; `paid` 사용자 확인 | 실제 유료 계정 상태를 보증하지 않으며 비학습 정책 고지에 사용(§7) |
| `PP_JEV_URL`, `PP_JEV_API_KEY` | 기존 local 예외 | §8.2 검증 통과 때만; 다른 공급사 키 fallback 금지 |
| `PP_LLM_PROVIDER=mock` | 기존 체험 진입 | 새 선택 변수·유효한 키보다 항상 우선, 두 역할 모두 mock |

마이그레이션은 한 resolver에서 한다. 새 변수 미설정 시 기존 `PP_JEV_PROVIDER=api`→typesafe, `upstage`→upstage, 기존 local URL+모델→local, `PP_JEV_MODEL`→판단 모델 alias로 읽는다. 새 변수와 기존 변수가 함께 있고 정규화 결과가 다르면 `provider_config_conflict`로 거절한다. 기존 `PP_LLM_PROVIDER=openai`가 임의 호환 서버를 뜻했던 경우 공식 OpenAI로 자동 해석하지 않는다. `PP_LLM_BASE_URL`·`PP_LLM_API_KEY`·`UPSTAGE_BASE_URL`은 공개 v1 유료 경로에서 임의 URL로 쓰지 못한다. 기존 Upstage base가 정확히 표의 두 `/v1` 상수 중 하나면 region으로 정규화할 수 있고 충돌하면 거절, 다른 주소는 `unsupported_endpoint`다. CLI/EXAONE의 구식 분기도 새 단계에 우회 진입하지 못한다. 이 제한은 기존 운영자·연구 경로에도 적용한다.

Credentials는 기존 positional `(anthropic, typesafe)` 호환을 유지한 채 openai/gemini/upstage를 `repr=False`로 추가하거나 immutable private mapping을 둔다. `Credentials.require(role, resolved)`는 선택된 key만 검사한다. request-local 자격증명은 해당 공급사에만 우선하며, 요청 키를 주었는데 비었다고 다른 공급사·디스크 키로 돌아가지 않는다. env 읽기는 요청 시작에 한 번, 저장/예외/로그/계획에는 원문 키를 넣지 않는다. 공급사 선택이 달라져도 `jev.use_key`가 TypeSafe로 강제하는 현행 부작용을 새 decision 문맥에서는 제거한다(`engine/pp/jev.py:161`).

국내 구성 예시(README는 실제 probe 통과 뒤 게시):

```sh
export PP_SENTENCE_PROVIDER=upstage
export PP_DECISION_PROVIDER=upstage
export PP_UPSTAGE_REGION=kr
# UPSTAGE_API_KEY는 설치 담당자가 로컬 비밀 설정에 연결한다.
# 키를 대화·명령 기록·Desktop JSON에 붙여 넣지 않는다.
```

### 5.2 check_setup

기존 `check_setup`은 오프라인·읽기 전용으로 유지한다(`engine/pp/mcp_setup.py:163`). `/models`나 유료 ping을 자동 실행하지 않는다. 새 `roles.sentence/decision`에 provider, model, destination, region, key_env, key_present(bool), configuration_ready, contract_status, probe_status, measurement_kind, issues를 준다. key_valid는 네트워크 없이 알 수 없으므로 `unknown`이다. 설정 없는 역할은 `none`, mock에서는 두 역할 모두 mock이다. key env 이름은 코드 상수만 출력한다.

`ready_by_kind.review`는 sentence만, `law_check`는 sentence+기존 법령 pin/플래그, `ask`는 sentence+패널+선택한 판단 역할 준비 상태를 본다. 판단 none 또는 미설정 키의 기존 fallback은 실행 전 견적에 명시한다. 명시적으로 선택한 판단 공급사가 잘못된 키/미지원 모델이면 fallback하지 않는다. TypeSafe clarity가 켜져 있으면 별도 준비 상태와 수신처가 나타난다. all-Upstage를 골라도 clarity가 켜져 있으면 “Upstage만 전송”이라고 하지 않는다.

### 5.3 오류 문구

모든 오류는 engine 소유 고정 template와 provider/role의 허용된 상수만 조합한다. `GUIDANCE`에 등록하고 `error_payload`의 message/next_action/free_alternative 형태를 유지한다(`engine/pp/mcp_setup.py:19`). key 형식을 추측해 “틀린 키”로 단정하지 않으며 401은 인증 실패, 403은 권한/계약 미충족으로 나눈다.

| 공급사 | 키 없음 / 401(인증 실패) 안내 | 403·접근 권한 안내 |
|---|---|---|
| Anthropic | “문장 모델 Anthropic 키가 없습니다. 설치 담당자에게 ANTHROPIC_API_KEY 연결을 요청하세요.” / “Anthropic 인증에 실패했습니다. 해당 API 키의 만료·폐기·워크스페이스를 확인하세요.” | 선택한 Haiku 모델 접근 권한·잔액 확인 |
| OpenAI | “OpenAI 키가 없습니다. OPENAI_API_KEY를 연결하세요.” / “OpenAI 인증에 실패했습니다. 프로젝트 API 키와 상태를 확인하세요.” | 선택한 Chat/Decisions 모델·프로젝트 권한 확인. 한국 저장 endpoint로 우회하지 않음 |
| Google | “Google 키가 없습니다. GEMINI_API_KEY를 연결하세요.” / “Google 인증에 실패했습니다. Gemini API 키·API 제한·프로젝트를 확인하세요.” | 유료 프로젝트·모델/beta 권한 확인. 무료 사용으로 자동 전환하지 않음 |
| Upstage | “Upstage 키가 없습니다. UPSTAGE_API_KEY를 연결하세요.” / “Upstage 인증에 실패했습니다. 조직 키와 해당 리전 권한을 확인하세요.” | 일반 403은 한국 리전 접근·모델 권한 확인. opt-in 표식이 있을 때만 아래 특별 안내 |
| TypeSafe | “판단 모델 Jev 키가 없습니다. TYPESAFE_API_KEY를 연결하거나 판단 사용 안 함으로 새 견적하세요.” / “TypeSafe 인증에 실패했습니다. Jev API 키와 계정 상태를 확인하세요.” | 계정·모델 권한 확인 |
| local | 선택적 로컬 인증 실패 시 “로컬 tev1의 PP_JEV_API_KEY와 서버 설정을 확인하세요.” | 외부 제공자 키 안내를 하지 않음 |

Solar의 **403 + 허용된 `model_opt_in_required`**: “Solar Decide 베타 약관 동의가 필요합니다. Upstage **조직 소유자**가 콘솔의 model-access에서 베타 약관에 동의한 뒤 같은 설정으로 새 견적하세요. 무료 예시·고치기·취지 확인은 계속 사용할 수 있습니다.” 고정 안내 목적지 문자열은 `https://console.upstage.ai/model-access`다. 조사표 일정은 **2026-12-23부터**이며 작성일보다 미래다. 그 전에 같은 오류를 받더라도 동일 안내를 쓰고, 모든 403을 beta 미동의라고 단정하지 않는다. 기존 분기와 연결한다(`engine/pp/jev.py:370`, `engine/pp/net.py:20`). 401/403/400과 예산 초과는 자동 재시도하지 않는다. 429/5xx/timeout은 사전에 예약한 재시도만 허용한다.

### 5.4 README·제품 문구

현재: “기본은 Claude Haiku 5.5와 국내 기업 업스테이지의 Solar Decide입니다. 보내는 곳은 글로벌 주소로 해외 전송(미국 AWS 위탁 가능)이며, 한국 리전은 현재 키 미승인으로 사용할 수 없습니다.”

2026-11-28 후속 확인으로 KR은 현재 키 미승인 상태여서 문장·판단 실행을 막는다. 글로벌 Solar Decide의 3문항 연결·형식 시험 통과 뒤 기본 판단 모델로 선택했다. 공개 문구는 “국내 기업 업스테이지의 판단 모델”이며, 보내는 곳은 **해외 전송(업스테이지 글로벌, 미국 AWS 위탁 가능)**이다. 한국 서비스 접근은 별도 승인·계약 확인 전 보장하지 않는다. Flash·글로벌 문장·다른 공급사의 실측 상태는 승격하지 않는다.

## 6. 가격·예약 상한·월 장부

### 6.1 공급사별 가격표

단위는 백만 토큰당 USD, 조사표의 2026-11-28 확인값이다. 실제 가격과 예약 단가를 구분하고 PriceSpec의 revision을 계획에 고정한다. Batch/Flex·캐시 적중·학습 opt-in 할인을 예약 상한에 넣지 않는다.

| 공급사·역할 | 입력 / 출력 실제 표준 단가 | 예약 단가·tier 처리 |
|---|---|---|
| Anthropic Haiku 5.5 sentence | $0.10 / $0.50, 입력 100,000토큰 이하 | 바이트 상한이 100,000을 넘으면 입력 $0.50 / 출력 $2.50로 예약(설계 결정 2026-11-28) |
| OpenAI Luna sentence | $0.10 / $0.50 | standard만. Batch/Flex 50% 할인 미사용. 한국 저장 원점 10% 할증은 v1 미지원 endpoint이므로 예약에 불필요 |
| OpenAI Decisions | $0.10 / $0 | input-only, 문항별 반복 입력 모두 포함 |
| Google Flash-Lite sentence | $0.30 / $2.50 | 생각 토큰도 출력 가격. 무료 tier 혜택을 비용 계산/학습 비동의 근거로 사용하지 않음 |
| Google Decisions | $0.10 / $0 | input-only, beta 가격 변경 시 새 revision/재견적 |
| Upstage Solar Mini 4 sentence | 할인 $0.05 / $0.20, 정가 $0.10 / $0.40 | 예약은 **정가 $0.10 / $0.40**, 할인 유효기간·실제 계정 적용을 확인했을 때만 알려진 usage 정산에 할인 사용. 알 수 없으면 정가 유지 |
| Upstage Decide / Flash | $0.10 / $0 | input-only. VAT 별도임을 표시 |
| TypeSafe Jev | $0.042 / $0 | 기존 코드 확인값(`engine/pp/jev.py:29`), 신규 공식 변경 확인 전 유지 |
| local tev1 / mock | $0 / $0 | 외부 API 비용만 0. 유료 hosted 가격과 혼합하지 않음 |

Upstage는 VAT 10% 별도 확인됨. 설계 결정의 **1달러=1,600원**은 기존 설계상 환율·수수료·부가세 여유를 포함한다(`docs/design/egm-review-loop.md:1264`). 이 구현은 환산 방식과 상한을 바꾸지 않고 세금 1.1을 다시 곱해 중복 계상하지 않는다. 다만 1,600이 실제 결제액의 절대 보증은 아니므로 카드 청구액과 장부 모델 원가를 구별한다. 향후 원화 과금 공급사 지원은 currency-aware PriceSpec으로 확장하고 USD로 왕복 반올림하지 않는다. 현재 활성 v1 공급사는 위 USD 가격만 쓴다.

### 6.2 입력/출력 토큰 상한

(설계 결정 2026-11-28) v1은 단계별 **가정**을 명시하고 실행 사용량·월 장부를 보완책으로 사용한다. 공식 tokenizer와 서버 wrapper의 수학적 상한 증명은 후속 작업이며, 표본 실측을 보편적 증명이라고 부르지 않는다. 토큰 세기 사전 API 호출은 v1에서 하지 않는다.

- 기존 Anthropic Haiku 5.5와 TypeSafe Jev는 승인된 입력 JSON 바이트 + 1,024 가정을 유지한다. 2026-11-28 Anthropic 실제 유료 호출 75건 모두 정산이 예약 이하였다는 증거를 가정 옆에 기록한다. 기존 검토·법령 견적은 유지한다.
- Haiku의 같은 바이트 상한이 100,000 이하이면 $0.10/$0.50, 넘으면 $0.50/$2.50로 예약한다. 긴 입력 구간 자체를 v1에서 차단하지 않는다.
- 새 문장 공급사와 Solar 판단은 **완성 요청 UTF-8 바이트 + 1,024에 1.5를 곱해 올린 값**을 입력 상한 가정으로 사용한다. schema·system·선택지·JSON framing을 포함한다. 출력은 실제 wire에 설정한 작업 한도이며 Gemini의 생각 토큰도 이 한도·요금에 포함한다.
- Anthropic의 새 구조화 출력 계약, OpenAI 문장, Google 문장, Upstage Mini/Decide 한국 리전은 실측 전임을 setup·견적·README에 표시한다. OpenAI·Google 문장과 Upstage는 이 가정 아래 선택할 수 있다. KR은 실제 모델 접근과 토큰/바이트가 1.5 여유 안인지 M7에서 확인한 뒤 probe-verified로 올린다.
- OpenAI Decisions·Google native Decisions는 공식 요청·응답 예제를 고정할 때까지 contract_pending이며 전송하지 않는다. 다른 공급사의 wire 필드를 추정하지 않는다.
- 실제 과금이 가정을 넘으면 실제 금액을 기록하고 해당 실행의 후속 호출을 중지한다. 월 잔액이 0 이하이면 새 실행을 막는다. 가정·여유·예산 관문은 청구액 절대 보증이 아니다.

usage는 공급사 어댑터에서 한 번 정규화한다. Gemini는 candidatesTokenCount와 thoughtsTokenCount를 더하거나 totalTokenCount에서 입력을 빼고, 이미 포함된 생각 토큰을 다시 더하지 않는다. 불완전한 usage는 0원이 아닌 예약 전액 유지다. 입력 전용 native는 입력 usage만으로 정산할 수 있다.

### 6.3 예약 공식과 불변식

호출 j의 입력 상한 `B_j`, 과금 출력 상한 `O_j`, 예약 단가 `r_in/r_out`일 때:

```text
U_j = (B_j*r_in + O_j*r_out)/1,000,000
native input-only: r_out=0; O_j=0 (API 결과 크기 제한은 별도)
constrained logprobs: O_j=1 (전체 과금 출력이 1 이하임을 검증했을 때만)
one-word: O_j=16 (추론 포함 cap 의미 검증 필수)
review_high = ceil_0.0001(sum(5개 렌즈 U_j) + max(2,ceil(렌즈수*.2))*max(U_j))
law_high = ceil_0.0001(U_extract + 12*U_judge_max + 3*max(U_extract,U_judge_max))
decision_high = ceil_0.0001(실제 wire 호출별 U_j 합 + 예약한 retry 호출별 U_j 합)
reservation_krw = ceil(총 high USD * 1600)
```

review의 현행 5+2 여유 정책을 보존한다(`engine/pp/review_experience.py:15`). law의 현행 extract+15 judge 공식(`engine/pp/law_check.py:49`)은 추출 재시도보다 judge가 작을 수 있는 새 공급사에서는 상한을 보장하지 않으므로 위처럼 여유 3회에 더 큰 값을 사용한다. 이것은 모든 가능한 재시도를 보장하는 금액이 아니다. 전체 재시도 pool(검토 2회·법령 3회 등)이 다 소진되거나 잔액이 부족하면 남은 호출을 보내지 않고 미완료로 끝낸다. 최악의 재시도를 모두 보장하려면 호출별 허용 횟수만큼 따로 예약하는 옵션이 필요하며 몰래 추가하지 않는다.

동적으로 커지는 이유 정리/법령 입력은 wire body의 byte ceiling 또는 실제 준비된 body로 bound한다. judge 12건 이후에도 법령 응답이 무한히 늘어나지 않게 기존 `JUDGE_BYTES` 검사와 노드 길이 상한을 유지한다(`engine/pp/law_check.py:400`). 입력을 잘라 의미를 바꾸는 자동 축약은 하지 않는다. `ask`는 현재처럼 사용자 실행 한도를 월 예약으로 묶는 경로를 보존할 수 있지만, mid/high의 공급사 가격·3배 wire 수는 정확히 표시해야 한다(`engine/pp/run_plans.py:26`, `engine/pp/service.py:125`). 전체 실행 최대 지출은 승인된 예약 한도이며 이를 넘는 호출을 예약하지 못한다.

가격·토큰 곱과 실행 합계는 Decimal 또는 정수 최소 단위로 계산하고, 호출별 비용을 소수 넷째 자리로 반올림해 0으로 만들지 않는다. USD 상한의 0.0001 올림은 합산 뒤, KRW 올림은 최종 예약/정산 때만 적용한다. 각 attempt는 PreparedRequest와 같은 PriceSpec·TokenBoundSpec을 받아 전송 전에 예약/fsync한다. 현행처럼 `llm`/`jev` 두 단가 tuple만 context에 넣으면 **선택적 clarity의 TypeSafe 가격**과 다른 decision 공급사의 가격이 섞인다. `budget.attempt(..., prepared=...)`에 실제 provider/model/price를 명시하고 `service.model_prices`의 2-role 표는 마이그레이션 shim으로만 둔다. OpenAI/Google의 인물당 3호출, Solar/Jev의 인물당 1호출, one_hot 3호출을 견적과 actual 모두 같은 함수에서 센다.

장부에는 provider, role, model, price revision, token bound version, reserved input/output, usage 및 fixed status만 추가한다. 비밀·문안·임의 URL·오류 원문을 추가하지 않는다. 상한은 **건당 10,000원, 월 50,000원, 환율 1,600원/USD** 그대로이고 기존 설정 변경 기능도 이 작업으로 확대하지 않는다(`engine/pp/monthly.py:39`). 사용량 미상·timeout은 예약을 남기고 프로세스 종료·월 경계·중복 시작·정산 실패 복구도 그대로다(관련 함수 참조). 공급사가 실제 cap을 어겨 비용이 예약을 넘으면 실제 금액을 기록하고 즉시 중지하며 “상한이 보장됐다”고 숨기지 않는다(`engine/pp/budget.py:55`, `docs/design/egm-review-loop.md:1348`).

## 7. 견적·동의·수신처

레지스트리의 동일 ResolvedConfig로 견적 `model`, stages, recipients, destinations, transfer_notice, price breakdown을 만든다. `recipients`는 현행 stage/provider/label/payload/optional 필드를 보존한다(`engine/pp/recipients.py:71`). 모델·role·region·training_policy와 계약 상태를 허용 필드로 추가한다. 회사별 한 줄로 뭉개지 말고 실제 단계를 모두 보여 준다.

```text
AI 합성 반응이며 실제 시민 의견이 아닙니다.
예상 X원 · 예약 Y원 · 이번 건 누계 A/10,000원 · 이번 달 누계 B/50,000원
문장: Solar Mini 4 · 해외 전송(업스테이지 글로벌, 미국 AWS 위탁 가능)
  반응 수집·정리 / 검토 관점 / 법령 주장 추출·해석 중 이번 실행 단계
판단: gpt-6-luna Decisions · 해외 서버 전송(OpenAI)
  가린 문안·이름을 뺀 합성 인물 설정·세 문항 선택지
선택 명료성: TypeSafe · 서버 위치 확인 필요 (켜진 경우만)
법령 원문 조회: 국가법령정보센터 · 서버 위치 확인 필요 (law_check일 때만)
  제한된 법령 이름·조문 번호·시행일 등, 공고 본문 전송 안 함
보내기 전 가린 항목 N개 · 제공사별 학습 이용/보관 안내
동의한 뒤 이 견적으로 실행
```

위 첫 줄은 실행 종류에 맞는 엔진의 기존 AI/합성 고지로 맞추며 무료 mock 표시와 혼동하지 않는다. review/law_check에 사용하지 않는 decision 공급사를 수신처로 표시하거나 전송하지 않는다. TypeSafe와 법령 MCP는 국내라고 확인된 원점 목록에 없으므로 위치 확인 필요를 유지한다(`engine/pp/recipients.py:8`). 법령 공급사를 바꿀 수 있게 하지 않는다. 법령 MCP의 가드·무료 요금·공고 전송 제한은 그대로다(`engine/pp/law_mcp.py:61`).

OpenAI는 한국 저장 주소를 쓰더라도 처리는 국내가 아니라는 조사 결과에 따라 해외다. Google도 해외다. Upstage global은 한국 회사라고 국내라 하지 않는다. Upstage KR 국내 표시와 비학습 정책은 일반 Solar 모델에만 사용하며 contributor는 선택 자체를 거절한다. Google은 유료 API의 비학습 정책과 무료 API의 학습/사람 검토 정책이 다르므로 `PP_GOOGLE_BILLING_TIER=paid`의 사용자 확인을 고지와 준비 상태에 기록한다. 이 값은 엔진의 계정 보증이 아니며 billing 상태를 실제로 확인할 수 없다면 `unverified`로 표시한다. 무료 데이터 정책에 침묵한 채 paid라고 단정하지 않는다. 잘못된 키·잔액·무료 계정 때문에 API가 다른 tier로 동작하면 자동 fallback하지 않는다.

계획 fingerprint에는 provider, role, model, origin/region, adapter/contract/schema/prompt version, thinking fields, output caps, measurement kind, prices/예약가격·token bound revision, mock mode, 선택 clarity, Google billing 확인 상태, 기존 마스킹/법령 pin·환율·상한을 넣는다. 저장 계획에 비밀값을 넣지 않는다. env 변경·registry 가격 갱신·출력 계약 변경이면 start에서 재견적을 요구한다(`engine/pp/run_plans.py:40`). 자격증명은 실행 직전 공급사별로 다시 require하고 새 키도 해당 origin 밖으로 보내지 않는다. 큐에 넣은 뒤에는 ResolvedConfig를 고정해 env 재독해로 목적지가 달라지지 않게 한다. 실행 결과·내보내기에는 **그 실행 때** 수신처/가격 snapshot을 넣고 현재 env로 과거를 다시 계산하지 않는다(`engine/pp/review_export.py:9`).

## 8. 안전 불변식

### 8.1 기존 공개/PII/출력 규칙

모든 공급사·role·retry·cache miss에 동일하게 `service.validate` 공개·가상 문안 문턱과 `public_check`, PII 마스킹, 합성 실명 제거를 적용한다(`engine/pp/service.py:73`, `engine/pp/review_lenses.py:119`). 국내 모델 선택은 발표 전 내부 문안을 허용하는 기능이 아니다. 마스킹 대응표는 요청 안에만 두고 공급사·로그·캐시·장부로 보내지 않는다. JSON schema 유무와 관계없이 인용 확인, 정책값 보존, law pin·법령 가드, public_rules와 review_safety를 통과시킨다.

`PP_SAFETY_GATE=off/report/block`와 선택적 loopback 출력 검사도 기존대로다(`engine/pp/safety_gate.py:283`). 새 외부 안전 검사 공급사를 추가하지 않는다. 원문·검증 인용과 생성 설명의 경로 구분은 유지한다. 공급사 오류를 사용자 문장으로 그대로 노출하지 않는다.

### 8.2 G10: 고정 원점·매 발송 검사·redirect 금지

공개 hosted 모델 경로는 **vendor×model×role×region**을 허용 목록으로 조회한 뒤, 생성한 URL이 해당 상수 origin/path와 같은지 각 발송 직전에 검사한다. 다른 hostname·임의 port·userinfo·fragment·임의 query·http·IP literal·suffix 속임수·punycode 유사 호스트를 거절한다. 환경변수로 주소를 받지 않는다. DNS는 호스트 철자만 믿지 않고 hosted 연결에서 loopback/private/link-local로 해석되는 대상을 거절하며 연결 시 검증된 주소와 TLS hostname을 유지하는 connector로 DNS 재해석/TOCTOU를 막는다. DNS 변경이 있어도 다른 원점 키 전달은 안 된다.

모든 transport는 `follow_redirects=False`, 3xx는 실패다(`engine/pp/net.py:36`). 매 retry도 새로 검증한다. “매 hop 검사”는 redirect를 따라간다는 뜻이 아니라 각 실제 통신의 origin을 검사하고 redirect hop을 **아예 만들지 않는 것**이다. SDK·표준 라이브러리·MCP의 숨은 요청에도 같은 원칙을 적용한다. proxy/netrc/env auth 상속으로 credentials가 빠지지 않게 새 hosted client는 `trust_env=False`; 특정 origin용 헤더를 매번 새로 생성하고 전역 session에 키를 기본값으로 두지 않는다. Google 키는 URL query로 넣지 않는다. 법령 MCP가 반환한 임의 URL은 모델 요청 destination으로 쓰지 않는다.

유일한 기존 **모델 주소 예외**는 local tev1의 `PP_JEV_URL`이다. 새 단계에서는 `localhost`, `127.0.0.0/8`, `::1` loopback으로만 제한하고 localhost가 실제 loopback으로 해석되는지 매 연결 확인한다. RFC1918 주소/사내 DNS/`kr.*`만으로 local 또는 국내라고 인정하지 않는다. 조사된 기존 `recipients.local_address`가 사설 IP도 허용하는 것은 **라벨 함수**이며 전송 허용 근거가 아니다(`engine/pp/recipients.py:20`). 기존 사설망 설치는 새 v1 유료 단계에서 거절하고 별도 검증/정책 결정 없이는 확장하지 않는다. 모델은 `tev1:4b`만 허용, HTTP는 loopback에서만, redirect 금지, `PP_JEV_API_KEY`만 해당 원점에 사용한다. TypeSafe/Upstage/그 밖의 hosted 키는 절대로 주지 않는다. 기존 loopback 안전 관문은 별도 기존 기능이지 새 모델 endpoint 예외가 아니다.

### 8.3 G02: 저장 전 최소화

`net.HTTPError`는 현행처럼 HTTP code·숫자 retry header와 허용된 opt-in enum만 보존한다(`engine/pp/net.py:19`). 원격 error message/body·headers 전체·request URL with key·exception repr·provider debug trace를 로그/Jobs 실패 파일/캐시/장부/JSON/Markdown에 저장하지 않는다. 모든 자격증명(요청별 값 포함)을 성공 응답에도 redact한다(`engine/pp/provider_safety.py:10`). 식별이 필요한 오류는 고정 enum만 만들며 body 일부를 quote하지 않는다. refusal 텍스트도 원문 저장 대신 고정 상태·개수로 남긴다. `usage`는 비음수 정수 허용 필드만 받는다. SDK 기본 자동 retry/telemetry/debug logging은 끄고 엔진 예산 경계 안에서만 재시도한다.

긍정 허용 목록은 모델 lineage도 포함한다. 허용된 미국/한국 호스트에서 중국 계열 모델 이름을 요청하는 것, arbitrary model override, contributor 접미사, 중개 API 주소 모두 거절한다. 로컬 tev1 예외도 명시 모델 밖의 arbitrary model string을 허용하지 않는다.

## 9. 오프라인 시험 계획

코드 구현자는 실제 키·네트워크 없이 계약 시험을 작성한다. 가짜 HTTP/stdlib 전송 경계에서 완성 body와 origin을 검사하고, 상위 함수를 모두 mock해서 adapter를 건너뛰지 않는다. `engine/tests/test_launch_hardening.py:155`, `engine/tests/test_egm_p3.py:261`, `engine/tests/test_law_real_fake.py:13`, `engine/tests/test_monthly.py:16`의 fake transport·실제 모드 예산 시험 방식을 확장한다.

| 시험 파일(신규 제안) | 필수 확인 |
|---|---|
| `test_provider_registry.py` | 공급사×역할×모델×origin 긍정 목록, defaults Haiku/Solar Decide 글로벌, legacy alias 충돌, arbitrary URL/model·중국 계열·contributor 거절, mock 최우선, EXAONE 공개 경로 차단 |
| `test_provider_sentence_contracts.py` | Anthropic disabled+low, OpenAI none와 올바른 Chat cap/schema, Google minimal 명시 계약/미확인 시 준비 불가, Upstage none, 작업별 3000/2000/1000/1024 cap. 성공 JSON·누락·refusal·빈 text·length stop·usage 형태 |
| `test_provider_decision_contracts.py` | Jev/Solar 3문항 1wire, OpenAI/Google 3wire/person, native 공식 fixture request/parser. 각 순서 label 매핑, 벡터 합·NaN·음수·누락 거절, native choice-only는 one_hot 표시 |
| `test_decision_distribution.py` | logsumexp 수학, 누락 top-k를 0으로 채우지 않음, 다중 토큰 label 거절, 한 단어 exact match와 one_hot, valid unknown와 refusal 구별, 동률 규칙, selected/expected 표기, 기존 3%p/7%p·소집단 숨김 |
| `test_provider_budget.py` | 공급사별 실제/예약 단가, 정가 상한·할인 정산, 입력전용 vs 출력포함, Google thinking 중복/누락, wrapper/schema 포함 bound, emoji/한글/JSON escape/adversarial UTF-8, usage 없음 예약 유지, usage가 bound 초과하면 중지·실제 금액 기록 |
| `test_provider_security.py` | 301/302/303/307/308 모두 원점 2로 0회, retry마다 검사, URL userinfo/suffix/port/query 거절, DNS private/rebinding 거절, 크로스 origin auth·proxy 상속 없음, request-local key canary가 성공/실패/캐시/장부 어디에도 없음, opt-in 고정 메시지만 남음 |
| `test_provider_consent.py` | quote/start/queued worker/result/export의 공급사·가격·수신처 동일, env/region/schema/price 변경 시 재견적, key 존재≠유효, optional TypeSafe clarity 별도 가격·고지 |
| `test_multi_provider_mock_e2e.py` | 아래 전 조합에서 공개 확인→견적→동의→실행→저장·정산, retry/실패·환불, 무료 고치기/취지 확인에 0네트워크 |

mock e2e를 두 종류로 나눈다. (a) **무료 체험**: 실제 키를 닮은 canary와 모든 공급사 env가 있어도 전역 mock에서 socket/HTTP/stdlib 호출 0회, 장부 폴더 0개. (b) **실제 모드+가짜 전송**: sentence 4개(Anthropic/OpenAI/Google/Upstage) × decision 6개(TypeSafe/OpenAI/Google/Upstage Decide/Upstage Flash/local) = **24개 기본 조합**, snapshot과 Upstage global/KR 파라미터 추가. 이 시험은 adapter request/parser와 실제 월 장부를 모두 통과해야 한다. decision none, no-key fallback, TypeSafe clarity on/off도 별도 조합으로 붙인다. 모든 sentence에서 review 5관점·재검토·law_extract/law_judge(고정 law stub)도 실행한다.

네트워크는 socket 수준에서 기본 금지하고 fake transport 호출만 허용한다. temp HOME/CODEX_HOME/PP_DATA_DIR로 사용자 설정을 격리한다. 가짜 키로 진짜 endpoint를 호출하지 않는다. 월 경계·두 프로세스 동시 예약·프로세스 종료·queue 대기·일지 깨짐/복구·정산 실패는 기존 시험을 유지하며 공급사 혼합 상태의 원가 합만 추가 검증한다. 새 검증이 필요한 범위 밖으로 무의미한 전수 반복을 늘리지 않는다.

## 10. 소액 실제 probe: 키 제공 후 별도 승인 실행

**M0–M6 구현 단계에서는 실행하지 않았다.** 키 보유는 유료 실행 승인과 다르므로 별도 승인 전에 아래 견적을 확인한다. 실제 probe 도구도 엔진의 가격·TokenBound·reservation·G02/G10 경계를 사용하고 SDK 자동 retry를 끈다. 각 probe 묶음은 **$0.05 미만**이며 샘플은 사람이 만든 공개·가상 문안/가상 인물만 쓴다. 실패 시 사용량 미상 예약을 유지하며 한도 내라고 자동 재시도하지 않는다.

구현된 `scripts/provider-probes.py`는 기본 동작이 네트워크 없는 견적이다. `anthropic` 3회는 **$0.0028 / 5원**, `upstage` KR 8회는 **$0.0069 / 12원**을 예약한다. 완성 요청과 §6.2의 바이트 가정으로 계산한 값이며, 4,000토큰 가정을 사용하지 않는다. 두 묶음 모두 호출별 출력 cap, 무재시도, 60초 timeout, 묶음당 $0.05 관문을 둔다. `--run-approved`는 별도 승인 후에만 사용한다.

아래 표는 최초 설계의 **4,000토큰 가정에 따른 비교 예산**이며 실행 견적이나 토큰 상한 증명이 아니다. 준비된 Anthropic·Upstage probe에는 위 구현 견적을 사용한다. 키가 없는 OpenAI·Google 및 계약 대기 native Decisions는 실행하지 않는다.

| 공급사 | 작은 유료 시험 묶음 | 보수적 계산(USD) / 통과 증거 |
|---|---|---|
| Anthropic | 문장 3회: 짧은 이유 JSON, review JSON, law_extract+judge 계약 대표 JSON(법령 판단의 업무 e2e는 offline). 각 입력≤4000, 출력≤1000 | `3*(4000*.10+1000*.50)/1e6=$0.0027`. disabled/low wire와 usage·stop·JSON·모델 ID |
| OpenAI | Chat JSON 3회(각 4000in/1000out), Decisions 기본·대조·역순 각 1회(총 3회, 각 4000in) | `$0.0027+$0.0012=$0.0039`. 구조화 JSON, none, native 범주/usage, 세 변형 매핑 |
| Google | generateContent JSON 3회(각 4000in/**thinking 포함** 1000out), Decisions 3회(4000in) | `3*(4000*.30+1000*2.50)/1e6+3*4000*.10/1e6=$0.0123`. minimal 및 thought usage/cap·paid tier, beta 범주 계약. thinking 포함 1000 cap을 보장 못 하면 재견적 |
| Upstage **KR** | 아래 고정 순서: Solar Mini 4 문장 4회(각 4000in/3000out 상한), Decide 3회+Flash 1회(각 4000in) | 정가 `4*(4000*.10+3000*.40)/1e6 + 4*4000*.10/1e6 = $0.0080`(환산 12.8원, 예약 올림 13원). 할인 기대하지 않아도 $0.05 미만. 계약·리전·short JSON·3문항·usage 확인 |
| TypeSafe | 기존 Jev 동일 작은 가상 state의 기본/대조/역순 3문항 한 요청 | `4000*.042/1e6=$0.000168`. 기존 baseline 회귀 확인 |
| local tev1 | 동일 typed 계약, 네트워크 loopback만 | 외부 API 비용 $0. 키·공급사 원점 예외와 출력 제한 검증 |

Upstage 구체 절차:

1. 무료 조회 증거(무료 모델 목록 조회 확인, 2026-11-28): global `/v1/models`는 solar-mini-4(및 dated), solar-decide, solar-decide-flash, **solar-jev** 등을 반환했다. KR `/v1/models`는 200이지만 목록은 비었다. **KR 지원 판정을 `/models` 응답에 의존하지 않는다.** 빈 목록 때문에 global로 우회하지 않는다.
2. 견적 카드에 원점 `kr.api.upstage.ai`, 모델·문장 4회/판단 4회, 구현 견적 최대 $0.0069/12원(장부 설정 1600), retries=0을 먼저 제시한다. 실제 bound/계약 cap이 다르면 이 견적은 무효이며 다시 계산한다.
3. Mini 4 네 요청은 짧은 이유 JSON(1024 cap), 검토 한 관점(3000), 법령 주장 추출(2000), 주어진 짧은 법령 원문에 대한 해석 JSON(1000)으로 나눈다. 위 표는 모든 요청을 3000으로 잡은 더 큰 예약값이다. max_tokens 미지정 호출은 금지한다.
4. Decide는 가상 인물 한 명의 base/control/reversed 세 문항을 **하나의 body**에 넣어 3회(정상 계약·반복·순서) 확인한다. Flash는 같은 3문항 body 1회로 한국 리전 접근을 별도 확인한다. 온전한 벡터·모름 처리·usage·목적지·오류 축소를 검사한다. beta consent 403이면 멈추고 §5.3 안내를 보여 주며 global 재시도하지 않는다.
5. `solar-jev`는 TypeSafe Jev와 같다고 추정하지 않는다. 먼저 공식 모델 문서에서 한국 리전·endpoint·typed 계약·가격·출력 과금·모델 관계를 확인한다. 확인된 input-only 단가가 **$0.10/M 이하**이고 같은 bound인 경우에만 **추가 1회 $0.0004**, 합계 **$0.0084**의 새 견적을 제시할 수 있다. 단가가 더 높으면 그 단가로 재산정하고 총액<$0.05를 확인한다. 미확인 가격이면 0회, 선택 목록에 넣지 않는다.
6. 성공 기록은 모델/리전/날짜/계약 버전/입출력 usage·금액·JSON validator 결과만 남긴다. 실제 body의 무해한 고정 fixture와 해시를 사용하고 키·provider metadata/error 원문은 저장하지 않는다. 성공 모델만 KR probe_verified로 바꾸고 README 근거로 사용한다.

이 작은 probe는 접근·추론 최소화·응답 계약·한글 JSON 성공만 검증한다. 한국어 검토 품질(R4), 근거 대조 품질(R6), 실제 시민 반응/모델 간 보정까지 검증했다고 주장하지 않는다(`docs/design/egm-review-loop.md:661`). 유료 품질 세트 실행이 필요하면 별도 비용 견적과 기존 승인 범위를 따른다. 키를 새로 받은 다른 공급사도 동일하게 견적부터 제시한다.

2026-11-28 M7 후속 기록: Anthropic 이유 JSON은 통과했으나 검토 호출은 실패했고, Solar Mini4 KR 첫 문장 호출도 실패했다. 별도 승인된 Solar Decide KR 첫 3문항 호출은 HTTP 404였으며 beta 동의 403은 아니었다. 재시도·global 우회·Flash 호출 없이 멈췄고 probe-verified 승격이나 기본 판단 모델 변경은 하지 않았다. 2026-11-28 본문 없는 후속 경로 확인에서 KR은 System One 판단 경로를 제공하지 않음이 확인됐다. global 판단은 해외 처리이며 별도 결정 전에는 호출하지 않는다. 자세한 상태는 `docs/provider-contracts.md`를 따른다.

## 11. 구현 단계와 공수

한 명의 Python 엔진 개발자 기준 순수 구현·오프라인 검증 공수다. 키 발급·공식 답변 대기는 제외하고, 기존 Haiku 5.5 변경과 충돌 없이 그 위에서 진행한다. 구현자는 각 단계 끝의 통과 조건까지 마친다.

| 단계 | 작업·통과 조건 | 예상 |
|---|---|---:|
| M0 계약 확정 | 조사표의 확인 필요를 유지한 채 공식 native schema·thinking minimal·usage·토큰 상한·가격 revision 자료를 확보, fixture·지원 상태 확정. 불명은 해당 모델 pending으로 보존 | 0.5~1.5일 + 외부 답변 대기 |
| M1 registry/resolver | 역할·모델·원점 allowlist, env 호환/충돌, immutable config, Credentials·mock 우선순위, excluded 모델 차단 | 1일 |
| M2 문장 어댑터 | Anthropic 기존 전송 이동, OpenAI/Google/Upstage request·schema·usage·length/refusal parsing, complete_json 연결. 모든 작업 cap 시험 | 1.5~2일 |
| M3 판단 어댑터 | Jev/Solar facade 보존, native OpenAI/Google, shared vector 검증·one_hot/logprob 확장 계약·집계 metadata/캐시/명료성 분리 | 1.5~2.5일 |
| M4 예산·계획·동의 | 공급사별 PriceSpec/TokenBound, prepared quote=dispatch, 3wire 비용, retry pool, 가격/설정 fingerprint, ledger·수신처·export snapshot | 1.5~2일 |
| M5 안전·setup·문서 | origin/DNS/redirect/auth 경계, G02, 역할별 setup와 오류, README는 probe 상태대로, 기존 AGENTS 안내와 일치 | 1일 |
| M6 통합 검증 | 24조합 real-mode fake transport + mock e2e, law/review/free loop, 장부 고장/동시성·기존 회귀, 실패 수정 | 1~1.5일 |
| M7 승인된 실제 probe | 공급사별 사전 견적→제공 키로 소액 계약 검증→지원 상태·README 근거 갱신, 실패면 해당 모델 pending 표시 | 공급사별 0.25일, 키 대기 제외 |

합계 약 **8~11.5 개발일 + 공급사별 probe/대기**. M2/M3는 M1 뒤, M4는 M2/M3의 prepared contract 확정 뒤, M6는 M4/M5 뒤다. v1의 목표 공급사를 단순 누락해 완료 처리하지 않는다. 미확인 API 계약/가격/키가 남으면 offline 구현 상태와 실제 지원 검증 상태를 따로 인계하고, 해당 미완료 조건을 출시 판단에 드러낸다.

## 12. 미확정 항목과 닫는 조건

| ID | 확인 필요 | 닫는 증거 / 미해결 때 동작 |
|---|---|---|
| O1 | OpenAI Decisions와 Google Decisions의 정확한 request/response/usage/refusal·범주 schema, 모델/입력 제한, batching 가능 여부 | 공식 예제·필드 설명+sanitize한 계약 fixture, 이후 소액 probe. 임의 TypeSafe JSON 재사용 금지, pending |
| O2 | Gemini minimal의 정확한 모델별 native field/value와 완전 off 가능 여부, thinking 포함 출력 cap/usage 의미 | 공식 3.5 Flash-Lite 계약·probe에서 thought/visible 사용량 검증. minimal=off로 쓰지 않음, cap 보장 없으면 전체 ceiling 예약 |
| O3 | Google decision 모델의 GA 여부 | beta endpoint 사실은 유지, GA 확인 전 계속 beta 라벨 |
| O4 | Google/Upstage logprobs 및 constrained decoding 지원 | 공식 모델 capability/응답 계약. unknown은 logprob mode 비활성, native 우선 |
| O5 | 정형 출력의 실제 모델별 수락 여부 | Upstage json_schema/strict와 Google MINIMAL/responseJsonSchema, OpenAI Chat cap/schema는 공식 자료와 pin fixture로 고정했다. 실제 계정 수락은 M7 전까지 실측 전이며 로컬 validator를 유지한다 |
| O6 | 모델/endpoint별 tokenizer·wrapper·schema 과금의 보편적 상한 증명 | 후속 작업. v1은 §6.2의 명시적 바이트 가정과 사용량 초과 중지 정책으로 실행한다. 가정과 표본 실측을 수학적 증명이라고 부르지 않는다 |
| O7 | Upstage KR Mini/Decide/Flash 계정 접근과 실제 처리 계약 | KR 직접 유료 probe. `/models` 빈 목록은 판정 근거 아님, global fallback 금지 |
| O8 | `solar-jev`의 TypeSafe Jev와의 관계, KR 가용성, endpoint·가격·출력 비용 | 공식 문서/공급사 답변 우선, 가격 확인 후 §10 추가 probe. 카탈로그 존재만으로 동일 모델·같은 가격이라고 하지 않음 |
| O9 | Upstage 할인 종료·계정별 할인, VAT 정산 세부 | 공식 유효기간/계정 청구 근거. 예약 정가 유지, unknown 비용은 낮추지 않음 |
| O10 | OpenAI·Upstage 개인 키 발급 조건·공공기관 약관, Google 프로젝트 유료 상태 확인 방식과 연령 조건의 서비스 적용 | 오너/설치 담당자의 공식 약관·계정 확인. Google 유료 비학습 사실과 무료 학습 사실은 혼동하지 않음 |
| O11 | Haiku 구조화 출력 실측 | exact output_config/schema·disabled+low·가격 tier는 계약 pin과 오프라인 시험으로 고정했다. 새 schema의 유료 수락은 M7 전까지 실측 전 |
| O12 | local tev1 typed 응답/모델 고정과 기존 사설망 설치 호환 | loopback 가짜/실제 로컬 fixture, 사설망 확대는 별도 결정. local 예외로 hosted key/중국 계열 모델 우회 금지 |
| O13 | 공급사별 한국어 이유·5관점·law JSON 품질과 model 간 판단 보정 | R4/R6 등 기존 품질 기준의 승인된 실제 평가. 작은 probe나 offline fixture만으로 동등 품질 광고 금지 |
| O14 | 선택 제외 후보와 후속 연구 | §1 제외 표 및 조사표 §4의 미확인 사항을 보존. 사용자가 다시 포함 결정하기 전 코드·키·문서 메뉴 추가 금지 |

조사표의 대안 `gemini-3.1-flash-lite` 정식 여부, Solar Mini 4.5 preview의 예정 할인(2026-12-16) 등도 확인 필요/미지원 후보로 남긴다. 이를 현재 기본 모델이나 가격으로 쓰지 않는다. 법령 MCP 기존 이용 조건 미확인과 공개 자료/기관 보안·법률 고지는 이 변경으로 해결됐다고 취급하지 않는다.

## 13. 구현 인계 상태

M0–M6의 레지스트리, 문장·판단 계약, 예산·동의·수신처, 안전 경계와 오프라인 통합 시험을 구현했다. OpenAI·Google native Decisions는 공식 예제가 없어 `contract_pending`이며 wire를 만들거나 발송하지 않는다. M0–M6 인계 때 준비된 M7은 견적만 계산했다. 이후 승인된 M7 실측은 위 §10 후속 기록처럼 일부 실패하여 전체 검증을 완료하지 못했다.

오프라인 fixture는 공급사 실측 증거가 아니다. 새 구조화 출력·신규 공급사·한국 리전은 `실측 전` 상태로 인계한다. 국내 광고 대상 모델은 KR 실제 probe 증거가 필요하며, 한국어 품질과 법령 품질은 작은 계약 probe와 별도로 검증한다. 현재 코드 연결점은 §2, 토큰 상한 가정은 §6.2, 남은 계약·검증 항목은 §12를 따른다.

## 14. M7 후속 승인 결과(2026-11-28)

기본 판단은 글로벌 Solar Decide이며 probe-verified 날짜를 기록한다. KR은 Closed Beta, 현재 키 미승인으로 역할 둘 다 사용 불가이며 `korean` 프로필도 실행하지 않는다. 기본 목적지와 API 입력 비학습·저장 제한 정책 및 출처는 `docs/provider-contracts.md`를 따른다. 보관 무료 예시의 Jev/2026-09-23 기록은 변경하지 않는다. Anthropic 리뷰 schema는 nullable enum을 문자열 enum과 null의 별도 분기로 고친 뒤 승인된 단일 호출에서 통과했다. 로컬 검증과 안전 필터는 유지하며 연결 시험을 품질 검증으로 확대하지 않는다.
