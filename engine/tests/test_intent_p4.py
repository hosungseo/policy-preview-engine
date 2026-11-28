"""P4 mechanical intent contracts from §9 and the §16-5 proving list."""
import pytest

from pp import intent_check, lines


@pytest.mark.parametrize('category,before,after', [
    ('date', '2026. 11. 27.', '2026년 11월 27일'),
    ('time', '17:30', '오후 5시 30분'),
    ('range', '16일~27일', '16일부터 27일까지'),
    ('money', '70,000원', '7만 원'),
    ('money', '30,000,000원', '3천만원'),
    ('ratio', '50%', '50퍼센트'),
    ('ratio', '50%', '5할'),
    ('target', '서울특별시 거주자', '서울 거주자'),
])
def test_extractor_normalizes_equal_forms(category, before, after):
    assert intent_check.values(before)[category]
    assert intent_check.values(before)[category] == intent_check.values(after)[category]


@pytest.mark.parametrize('category,before,after', [
    ('period', '6개월', '반년'), ('period', '매월 5일', '매월 6일'),
    ('money', '월 5만 원', '5만 원'),
    ('age', '65세 이상', '65세 초과'), ('age', '65세 이상', '65세 넘은'),
    ('age', '만 65세', '65세'), ('age', '20~30세', '20~31세'),
    ('quantity', '1대', '한 대 이상'), ('quantity', '20대', '30대'),
    ('quantity', '2명 3회 4건 5개 6세대', '3명 4회 5건 6개 7세대'),
    ('target', '수급자·차상위', '수급자·차상위 등'),
    ('target', '장애인·한부모 포함', '장애인·한부모'),
    ('condition', '65세 이상', '65세 이하'),
    ('negation', '제출하지 않으면 안 됩니다.', '제출해야 합니다.'),
    ('obligation', '반드시 제출해야 합니다.', '제출합니다.'),
    ('location', '가상시청 민원센터', '가상시청 복지센터'),
    ('location', '마포구 거주자', '강동구 거주자'),
    ('location', '안내로 15, 02-123-4567, https://city.go.kr', '안내로 16, 02-123-4568, https://town.go.kr'),
])
def test_extractor_detects_each_category(category, before, after):
    assert intent_check.values(before)[category] != intent_check.values(after)[category]


def test_extractor_closed_lists_do_not_match_suffix_noise():
    value = intent_check.values('신청 요청 청구 청약 효과 결과 과정 과태료 과목 성과 팀장 신청시 접수시 이용시 방문시 필요시 해당시 제출시 변경시 불편 불러')
    assert value['location'] == [] and value['negation'] == []
    assert intent_check.values('불가 불가능 불허 불인정 불승인 불포함 불이익 미제출 미납 미충족')['negation']
    assert intent_check.values('20대')['age'] == []
    assert intent_check.values('20대')['quantity'] == ['20대']


@pytest.mark.parametrize('addition', ['□ 만 65세', '○ 50퍼센트', '[이용 6개월]', '□ 16일~27일', '○ 정원 2명', '□ 반년'])
def test_intent_heading_values_all_categories(addition):
    value = intent_check.compare('신청서를 창구에 제출합니다.', '신청서를 창구에 제출합니다.\n' + addition)
    assert value['alignment']['new_sentence'] == 1 and value['open_blocks'] == 1
    assert value['items'][0]['item_kind'] == 'new_sentence'
    assert all(c['base_n'] == c['target_n'] for c in value['categories'].values())


def test_split_alignment_preserves_all_values_and_markers():
    original = '접수는 18:00까지 진행하고, 신청서는 창구에 제출합니다.\n문의는 민원센터에서 받습니다.'
    revised = '접수는 18:00까지 진행합니다.\n신청서는 창구에 제출합니다.\n문의는 민원센터에서 받습니다.'
    value = intent_check.compare(original, revised)
    assert value['alignment']['split'] == 1 and value['alignment']['same'] == 1
    assert value['open_blocks'] == 0 and not value['items']


def test_year_is_inherited_from_original_even_after_move_and_weekday_checked():
    original = '공고일 2026. 11. 27.(금)입니다.\n접수 마감은 12. 1.(화)입니다.\n다음 공고는 2027. 1. 1.(금)입니다.'
    revised = '공고일 2026. 11. 27.(금)입니다.\n다음 공고는 2027. 1. 1.(금)입니다.\n접수 마감은 2026년 12월 1일(화)입니다.'
    assert intent_check.compare(original, revised)['open_blocks'] == 0
    wrong = intent_check.compare(original, revised.replace('1일(화)', '1일(수)'))
    assert any(i['category'] == 'date' for i in wrong['items'])
    assert not intent_check.compare('접수 마감 12. 1.(화)', '접수 마감 12. 1.(수)')['items']


@pytest.mark.parametrize('revised', [
    '□ 접수 방법\n다만 우편 접수는 제외합니다.\n신청서를 창구에 제출합니다.',
    '신청서를 창구에 제출합니다.\n□ 접수 방법\n다만 우편 접수는 제외합니다.',
])
def test_condition_detached_when_moved_or_heading_intervenes(revised):
    original = '신청서를 창구에 제출합니다.\n다만 우편 접수는 제외합니다.\n□ 접수 방법'
    value = intent_check.compare(original, revised)
    assert any(i['item_kind'] == 'condition_detached' for i in value['items'])


def test_new_heading_unsupported_word_is_nonblocking():
    value = intent_check.compare('신청서를 제출합니다.', '□ 무료 대상\n신청서를 제출합니다.')
    assert value['open_blocks'] == 0
    assert any(i['item_kind'] == 'heading_new_word' and i['severity'] == 'fix' for i in value['items'])


def test_unreadable_and_too_large_fail_closed():
    value = intent_check.compare('접수는 창구에서 안내합니다.', '접수는 창구에서 � 안내합니다.')
    assert any(i['item_kind'] == 'unreadable_line' for i in value['items'])
    value = intent_check.compare('가나다 원문 내용입니다.\n라마바 원문 안내입니다.\n사아자 원문 기간입니다.', '전혀 다른 짧은 글입니다.')
    assert value['open_blocks'] and any(i['item_kind'] == 'too_large' and not i['allowed_release'] for i in value['items'])


def test_duplicate_line_and_repeat_heading_use_neighbours():
    original = '□ 신청\n유의사항\n서류를 제출합니다.\n□ 납부\n유의사항\n요금을 납부합니다.'
    revised = '□ 납부\n유의사항\n요금을 납부합니다.\n□ 신청\n유의사항\n서류를 제출합니다.'
    pairs, new = intent_check.align(lines.split(original), lines.split(revised))
    assert pairs[1] == 4 and pairs[4] == 1 and not new
    value = intent_check.compare('신청서를 제출합니다.', '신청서를 제출합니다.\n신청서를 제출합니다.')
    assert any(i['item_kind'] == 'line_duplicated' for i in value['items'])


@pytest.mark.skip(reason='R1 skipped: authorized pilot original and revision 2 are unavailable; Q6 permits URL/hash only in the repository')
def test_r1_authorized_pilot_intent_reproduction():
    pass


def test_missing_values_still_count_in_original_totals():
    value = intent_check.compare('첫 접수는 17:30까지입니다.\n다른 접수는 18:00까지입니다.', '첫 접수는 17:30까지입니다.')
    assert value['categories']['time']['base_n'] == 2
    assert value['categories']['time']['target_n'] == 1


def test_marker_comparison_counts_equivalent_obligation_spelling():
    assert not intent_check.compare('신청서를 제출하여야 합니다.', '신청서를 제출해야 합니다.')['items']


@pytest.mark.parametrize('kind', ['value_changed', 'value_added', 'value_missing', 'marker_changed', 'condition_detached', 'line_duplicated',
                                 'line_missing', 'new_sentence', 'unreadable_line', 'unaligned', 'too_large', 'heading_new_word'])
@pytest.mark.parametrize('source,in_original', [('fix:2', True), ('edited', True), ('fix:2', False), ('law:법2', True), ('unknown', True)])
def test_release_table_all_item_source_cells(kind, source, in_original):
    severity = 'fix' if kind == 'heading_new_word' else 'block'
    item = dict(item_kind=kind, severity=severity, new_value_in_original=in_original)
    expected = [] if kind in {'unaligned', 'too_large', 'heading_new_word'} else ['dept_confirmed']
    if kind in {'value_changed', 'value_added', 'value_missing', 'marker_changed', 'condition_detached', 'line_duplicated'} and source in {'fix:2', 'edited'} and in_original:
        expected = ['intended', 'dept_confirmed']
    assert intent_check.allowed_releases(item, source) == expected


@pytest.mark.parametrize('text', ['3년', '6개월', '2주', '30일', '24시간', '매월 5일'])
def test_all_period_units_are_periods_not_times(text):
    value = intent_check.values(text)
    assert value['period'] and not value['time']


def test_province_alias_comparison_is_equal():
    assert not intent_check.compare('서울특별시 거주자입니다.', '서울 거주자입니다.')['items']


def test_date_and_time_ranges_preserve_end_semantics():
    assert intent_check.values('2026. 11. 16.~2026. 11. 27.')['range']
    assert intent_check.values('17:30~18:00')['range']
    a = intent_check.values('17:30~18:00')['range']
    assert a == intent_check.values('17:30부터 18:00까지')['range']
    assert a != intent_check.values('17:30부터 18:00 미만')['range']


def test_heading_numbers_are_structure_and_bare_tail_is_not_a_heading():
    original = '신청서를 제출합니다.'
    value = intent_check.compare(original, '1. 신청 방법\n' + original)
    assert value['alignment']['new_heading'] == 1 and value['open_blocks'] == 0
    value = intent_check.compare(original, original + '\n주차장 무료 이용')
    assert any(i['item_kind'] == 'new_sentence' for i in value['items'])


def test_new_sentence_can_reuse_original_value_but_still_requires_department():
    original = '이용 시간은 24시간입니다.'
    value = intent_check.compare(original, original + '\n다른 주차장은 하루 24시간 이용합니다.')
    item = next(i for i in value['items'] if i['item_kind'] == 'new_sentence')
    assert item['new_value_in_original']
    assert item['allowed_release'] == ['dept_confirmed']


@pytest.mark.parametrize('before,after', [('1588-1234', '1588-5678'), ('city.go.kr', 'town.go.kr')])
def test_public_phone_and_bare_site_changes_are_location_values(before, after):
    assert intent_check.values(before)['location']
    assert intent_check.values(before)['location'] != intent_check.values(after)['location']


def test_open_target_list_marker_without_space_is_not_lost():
    assert intent_check.values('수급자·차상위')['target'] != intent_check.values('수급자·차상위등')['target']
    assert intent_check.values('외국인 등록')['target'] == ['등록', '외국인']


def test_money_cycle_alias_and_unreadable_date():
    assert intent_check.values('월 5만 원')['money'] == intent_check.values('매월 50,000원')['money']
    value = intent_check.compare('접수 기한은 2026. 2. 30.입니다.', '접수 기한은 2026. 2. 30.입니다.')
    assert any(i['item_kind'] == 'unreadable_line' for i in value['items'])


def test_phone_and_contact_identifiers_are_not_invalid_dates():
    text = '휴대전화 010-1234-5678, 대표전화 1588-1234'
    assert intent_check.values(text)['date'] == []
    assert not intent_check.compare(text, text)['items']
