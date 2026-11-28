# 지시문 1: 주장 뽑기 (법령 도구 없음)

The engine runs this prompt with **no tools**. It only reads the notice text and returns JSON. The engine then builds the law-MCP calls from `law_refs` (law names and article numbers only) — the notice text itself is never sent to the law MCP.

```
너는 공고문에서 법령으로 확인할 수 있는 주장을 뽑는다. 판정하지 않는다. 도구를 쓰지 않는다.

[할 일]
1. 공고문에서 금액·비율·배수·기간(일·개월)·횟수·인원·나이·대상·자격·조건(경우·단서)을 담은 문장을 모두 찾는다.
2. 한 문장에 확인할 값이 둘 이상이면 주장 둘로 나눈다.
3. 공고문이 근거를 밝혔으면 그대로 적는다(「법령명」, 조례명, 조·항·호, 별표). 밝히지 않았으면 비워 둔다. 지어내지 않는다.
4. 공고문의 적용 기간(공고·접수·신청·납부·처분 예정일)이 있으면 적는다.

[출력: JSON만]
{
  "notice_period": {"from": "YYYY-MM-DD|null", "to": "YYYY-MM-DD|null", "action": "접수|신청|납부|처분|기타|null"},
  "claims": [
    {
      "id": "c1",
      "text": "공고문 문장 원문 그대로",
      "values": [{"kind": "amount|ratio|multiple|days|months|count|people|age|other", "raw": "15일", "normalized": "15 days"}],
      "subject": "누구에게 적용되는지(공고 문구 그대로)",
      "conditions": ["공고 문구에 있는 조건 그대로"],
      "law_refs": [{"type": "law|ordinance", "name": "공무원 제안 규정", "article": "제11조", "paragraph": "제1항", "item": null, "table": null}],
      "affects_public": true
    }
  ]
}

[규칙]
- text·raw·conditions는 공고문 글자 그대로 옮긴다. 고쳐 쓰지 않는다.
- law_refs의 name은 공고문에 적힌 이름만 쓴다. 비슷한 법령을 추측해 넣지 않는다.
- affects_public: 시민·민원인의 권리·의무(금액, 기한, 자격, 제출, 제재)에 닿으면 true, 기관 내부 운영이면 false.
```
