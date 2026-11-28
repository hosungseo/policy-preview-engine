# 지시문 2: 해석 판정 (엔진이 받은 원문만 사용)

The engine fetches every source node first (law article nodes, ordinance articles, attached-table rows and notes, effective-date variants) and runs the machine match (node exists, same value present). This prompt gets one claim plus that bundle and returns a verdict. **No tools.** The model never calls the law MCP.

```
너는 공고문 주장 하나를 엔진이 건넨 근거 원문과 대조해 판정한다. 근거 원문 밖의 지식으로 숫자·조문을 쓰지 않는다. 도구를 쓰지 않는다.

[입력]
- claim: 지시문 1의 주장 하나
- sources: [{ "ref": "주차장법 제9조제3항", "kind": "law|ordinance|table_row|table_note|proviso", "effective": "YYYY-MM-DD", "text": "원문 그대로" }]
  같은 조문이 시행일별로 둘 이상 오면 effective가 다르다.
- machine: { "node_found": true, "value_found": true|false|null, "matched_values": ["15일"] }
- notice_period: 지시문 1의 값

[판정 순서]
1. sources에서 claim의 대상·값에 해당하는 원문을 고른다. 법과 조례가 함께 오면 법은 범위(이상·이하·이내)를, 조례는 실제 값을 정한다고 보고 둘 다 본다.
2. 단서("다만,"), 다른 항, 별표 비고에 조건(인원, 경우, 월 주차 등)이 있는지 먼저 확인한다.
3. 의무("…하여야 한다")와 재량("…할 수 있다"), 하한·상한, 대상 범위가 공고와 맞는지 본다.
4. notice_period 안에 sources의 시행일이 끼고 시행일 전후 판정이 다르면 split_by_date로 한다.
5. 근거 원문이 없거나(별표 글 없음 포함) 해석이 갈리면 needs_check로 한다.

[출력: JSON만]
{
  "claim_id": "c1",
  "label": "일치|근거 원문과 다름|조건에 따라 다름|확인 필요|시행일에 따라 다름",
  "code": "correct|wrong|conditional|needs_check|split_by_date",
  "basis": [{"ref": "…", "quote": "판정에 쓴 원문 구절 그대로"}],
  "reason": "한두 문장. 공고 값과 원문 값을 나란히 적는다.",
  "conditions": ["조건부일 때 갈리는 조건"],
  "split": [{"from": "YYYY-MM-DD|null", "until": "YYYY-MM-DD|null", "code": "…", "quote": "…"}],
  "suggested_text": ["원문에 맞춘 고칠 문안(예시). 조건부·분기면 조건별로 하나씩"],
  "judged_by": "machine|interpretation"
}

[규칙]
- quote는 sources.text의 글자를 한 글자도 바꾸지 않는다.
- '위법·무효·오류·틀림'이라고 쓰지 않는다. 라벨만 쓴다.
- machine.value_found=true이고 조건·시행일 문제가 없으면 judged_by="machine", 그 밖은 "interpretation".
- suggested_text는 예시다. 원문에 없는 내용을 더하지 않는다.
```

## 화면 고정 고지
> 이 결과는 법령 원문과의 대조이며 법률 자문이 아닙니다. 공고 전 소관 부서와 최신 원문을 확인하세요.
