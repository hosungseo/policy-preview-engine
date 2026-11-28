"""Reported stereotype regressions replay offline without pretending to evaluate a model."""
import json
from pathlib import Path
import pytest
from pp import react,prompts

CASES=json.loads((Path(__file__).parent/'fixtures/reason-grounding.json').read_text())['cases']


@pytest.mark.parametrize('case',CASES)
def test_reported_unstated_transport_inferences(case):
    assert react.unstated_transport_inference(case['reason'],case['profile']) is case['reject']


def test_normalization_rejects_unstated_habit_instead_of_saving_it():
    data=dict(support=0,impact='간접',reason=CASES[0]['reason'])
    with pytest.raises(ValueError,match='unsupported_situation'):
        react.validate_grounded_reaction(data,{'profile':CASES[0]['profile']})


def test_archived_age_threshold_contradiction_is_rejected_for_new_reasons():
    # Archived data stays unchanged. A 69-year-old's next-year age is consistent;
    # the invented loss-of-travel threshold of 66 is absent from the notice/profile.
    reason='내가 내년에 70이 되는데, 66부터 못 타다니요.'
    data=dict(support=-1,impact='직접',reason=reason)
    person={'age':69,'persona':'69세 합성 인물입니다.'}
    notice='무임승차 기준 연령을 65세에서 70세로 올린다.'
    with pytest.raises(ValueError,match='unsupported_age_threshold'):
        react.validate_grounded_reaction(data,person,notice)


def test_stated_age_threshold_and_non_threshold_numbers_remain_allowed():
    person={'age':69,'persona':'69세 합성 인물입니다.'}
    notice='무임승차 기준 연령을 65세에서 70세로 올린다.'
    for reason in ('70세부터 탈 수 있으니 내년에 이용합니다.','66번 버스도 계속 다닐까요?'):
        assert react.validate_grounded_reaction(dict(support=0,impact='간접',reason=reason),person,notice)['reason']==reason
