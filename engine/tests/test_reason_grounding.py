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
