# 공개 수치 재현하기

**실제 사람 응답 0명, 여론 아님.** 아래 무료 예시는 공개된 가상 정책을 2026-09-23 Jev로 미리 실행한 보관 결과입니다. 모델에 새로 묻거나 실제 주민을 조사하지 않습니다. 발표 전 초안·개인정보는 필요하지 않습니다.

## 준비

Python 3.12 이상과 Git을 준비하고 저장소 루트에서 실행합니다. 설치에는 인터넷이 필요합니다. 이미 설치했다면 다시 설치할 필요는 없습니다.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r engine/requirements.txt -e '.[test]'
```

## 키 없이 무료 예시와 60대 재집계

```sh
.venv/bin/python docs/media/record-demo.py capture
```

이 명령은 MCP SDK로 실제 stdio 서버를 시작하고 `try_example(example="subway-free-ride")` → `get_run(id, view="full")` → `slice_results(id, filters={"age_band":"60대"})`를 호출합니다. 서버의 키·사용자 설정을 전달하지 않으며 임시 자료 폴더를 씁니다. `socket.connect`를 차단하므로 외부 연결을 시도하면 실패합니다. 가짜 모델 응답을 만드는 `mock` 실행이 아닙니다. 첫 화면에 대상·질문 카드를 먼저 놓도록 실제 응답의 일부 필드와 순서만 골라 표시합니다. 자연어 입력 표시는 호출의 뜻을 설명하는 표지이며, AI 앱 대화를 녹화한 것은 아닙니다.

기대 출력에 다음 줄이 들어 있습니다.

```text
먼저 만날 사람·질문
대상: 60대 · 70세 이상 · 단순노무 종사자
먼저 물을 질문(편집 초안): 무임에서 할인으로 바뀌면 평소 이동과 생활비에 어떤 변화가 생기나요?
AI가 합성 인물 5,000명의 반응을 추정 · 실제 사람 0명, 여론 아님
찬성 쪽 47% · 반대 쪽 17% · 모름 36% · 실제 사람 0명, 여론 아님
열람 비용 0원 · 새 모델 호출 0회
[대표 패널] 60대: 합성 인물 893명 중 찬성 쪽 39% · 반대·유보 61% (전체 대비 찬성 쪽 -8%p) (흔들림 폭 미측정) · 실제 사람 0명, 여론 아님
재집계 비용 0원 · 모델 호출 0회
```

47% / 17% / 36%는 [패키지 보관 자료](../engine/pp/data/examples/subway-free-ride.json)의 `numbers.overall.rates`인 0.4693 / 0.1718 / 0.3588을 정수 퍼센트로 반올림한 값입니다. 판단 모델 대상은 합성 인물 5,000명이며 실제 사람 수가 아닙니다. 60대 기록은 보관된 집단 표의 찬성 / 반대·유보 두 구분입니다. 이를 반대 / 모름 세 구분으로 만들어 내지 않습니다. 흔들림 폭이 없어 집단 차이는 찾아갈 곳의 우선순위 근거로 강조하지 않습니다.

캡처 파일은 `docs/media/demo-output.json`에 생깁니다. 같은 출력만 다시 보려면 다음 명령을 씁니다.

```sh
.venv/bin/python docs/media/record-demo.py show
```

## 공개 정확도 기록 확인

다음 명령은 저장된 측정값을 읽습니다. 새 평가 실행이나 독립 검증은 아닙니다.

```sh
.venv/bin/python -c 'import json; from pathlib import Path; d=json.loads(Path("engine/ppservice/data/persona-accuracy/holdout-2026-11-10.json").read_text()); print(d["measured_on"]); [print(k, v["fwd"]["new"]["mae_pp"], "%p", "n=" + str(v["n_adults"])) for k,v in d["models"].items()]'
```

```text
2026-11-10
jev 11.0 %p n=300
solar 10.7 %p n=150
tev1 10.3 %p n=100
```

통계청 「2024 사회조사」의 20세 이상 성인 분포에 주민등록 연령대 가중치를 적용한 비교입니다. 새 5문항은 `items.*.group == "new"`이며, 위 값은 `fwd`(공표 선택지 순서)입니다. `avg`는 선택지 역순과 평균 낸 별도 값입니다. 측정 시점 이후에는 이미 결과를 본 문항이므로 개선안의 최종 독립 평가로 쓰지 않습니다.

공개 파일에는 당시 모델별 원응답 전체·실행 환경·모든 중간 집계가 없습니다. 따라서 여기서 확인 가능한 범위는 저장된 값과 정의까지입니다. 같은 오차를 새 모델 호출로 재현할 수 있다고 주장하지 않습니다. 과거 진단과 출처 검증의 제한은 [자료 안내](../engine/ppservice/data/persona-accuracy/README.md)와 [한계](../LIMITATIONS.md)를 함께 읽으세요.

## 오프라인 전체 시험

저장소 루트에서 실행합니다. 하위 프로세스도 이 체크아웃의 코드를 읽도록 경로를 지정합니다.

```sh
PYTHONPATH="$PWD/engine" .venv/bin/python -m pytest -o addopts='' engine/tests -q
```

유료 API 키는 필요하지 않습니다. 시험마다 모의 전송을 설정하므로 `PP_JEV_PROVIDER`·`PP_LLM_PROVIDER`는 전역으로 지정하지 않습니다. 기본 2만 명 패널은 설치에 포함되며, 별도의 원본 DB 등 선택 자료를 요구하는 시험은 건너뜁니다. 무료 보관 예시와 시험용 `mock`의 가짜 응답은 서로 다릅니다.

## 실제 모델 실행에 드는 비용

무료 예시 열람·재집계·견적은 모델 호출 0회, 0원입니다. 내 공개·가상 문안의 검토·재검토·미리 묻기를 실제 API로 실행하면 선택한 제공자의 키와 비용 동의가 필요합니다. 기본 문장 모델 Claude Haiku 5.5는 Anthropic 키(`ANTHROPIC_API_KEY`), 기본 판단 모델은 **국내 기업 업스테이지의 판단 모델 Solar Decide(글로벌, 해외 전송·미국 AWS 위탁 가능)**이며 Upstage 키(`UPSTAGE_API_KEY`)를 씁니다. OpenAI·Gemini·Upstage 문장 모델은 **실측 전**입니다. 새 제공자는 [역할별 검증 상태](provider-contracts.md)를 확인합니다.

저장소 비용표의 계획용 근삿값은 다음과 같습니다. 새 실행의 견적이나 실제 청구액을 보장하지 않습니다.

| 작업·기록 | 예상 비용 | 출처·조건 |
|---|---:|---|
| 2,000자 문안, 다섯 관점 검토 | 약 9원, 예약 28원 | [설계 비용표 11-10](design/egm-review-loop.md#11-10-계산-예시), Haiku 5.5, 1달러=1,600원 |
| 같은 문안의 선택 근거 대조, 주장 6개 | 약 7원, 예약 117원 | 같은 표. 서버에서 기능을 켰을 때만 가능 |
| 기본 미리 묻기, Solar Decide 글로벌, 판단 3,000명·이유 200명 | 약 $3.8466(6,155원), 견적 상단 $7.6932(12,310원) | 같은 설계 표. 실행당 기본 한도 $10(16,000원)은 별도 |
| 2026-11-10 비교 실험의 해외 구성 | 약 $0.13 | [README 비용 예시](../README.md#6-비용-예시), 판단 300명×세 판, 별도 이유 400명. 기본 규모 견적이 아님 |
| 같은 실험의 국산 구성 | 판단 약 $0.12 + 문장 비용 별도 | 같은 표. 당시 문장 청구 단가 미확인으로 총액 없음 |

API 호출을 다시 하면 모델 버전·질문·인물 자료·단가 때문에 출력과 비용이 바뀔 수 있습니다. 현재 견적에서 보내는 곳·예상·예약 금액을 확인하고 동의한 뒤 실행하세요. 비공개 실험 문안은 재현 예제에 포함하지 않습니다.

## README 영상 다시 만들기

[무료 예시 GIF](media/free-example.gif)와 [MP4](media/free-example.mp4)는 실제 MCP 응답을 발췌해 같은 순서로 10초씩 재생한 30초 영상입니다. 데스크톱 채팅 앱의 화면 녹화는 아닙니다. 첫 장면은 대상·질문 카드이며, 숫자가 보이는 줄에는 ‘실제 사람 0명, 여론 아님’을 붙였습니다. 캡처와 렌더를 분리하여 기다리는 시간을 분석 시간처럼 보이게 하지 않습니다.

FFmpeg, Pillow, 한글 글꼴이 필요합니다. Pillow는 영상 제작에만 씁니다.

```sh
.venv/bin/python -m pip install Pillow==11.3.0
.venv/bin/python docs/media/record-demo.py capture
.venv/bin/python docs/media/record-demo.py render --font "$DEMO_FONT"
```

`DEMO_FONT`에는 설치된 한글 TrueType/OpenType 글꼴 파일 경로를 지정하세요. 렌더는 `free-example.mp4`와 `free-example.gif`를 만듭니다. MP4는 GitHub 첨부용, GIF는 README에서 상대 경로로 바로 표시할 수 있습니다. 글꼴 파일은 저장소에 재배포하지 않습니다.
