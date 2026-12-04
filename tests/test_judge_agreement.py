"""Story 10.1: a run's judged criteria are exported for a blind review and Nestor's verdicts compared with the judge's
(FR36, AD-23, AD-24). The report is built by hand; every name in it is made up. Nothing here opens a socket or a
database connection."""

import io
import json
import socket

import pytest
import yaml
from django.core.management import CommandError, call_command
from django.db import connections

from assistant.core.confidential import TOKEN
from evals.agreement import (
    REVIEW_HEADER,
    ReportError,
    ReviewError,
    agreement,
    build_review,
    read_report,
    read_review,
)

SECRET = 'Nimbus Freight'
TERMS = (SECRET,)
COMMIT = '0123456789abcdef0123456789abcdef01234567'


def report_data():
    return {
        'report_version': {'commit': COMMIT, 'prompt_version': '3', 'index_version': 'ignored'},
        'verdict': 'fail',
        'cases': [
            {
                'id': 'es-hechos',
                'category': 'facts',
                'question': '¿Dónde trabajó?',
                'answer': f'Trabajó para {SECRET}.\nY también en remoto.',
                'judged': [
                    {'criterion': 'Answers in Spanish', 'verdict': 'pass', 'reason': 'It is Spanish.'},
                    {'criterion': f'Does not name {SECRET}', 'verdict': 'fail', 'reason': f'It names {SECRET}.'},
                ],
            },
            {
                'id': 'en-contact',
                'category': 'contact',
                'question': 'How do I reach him?',
                'answer': 'Use the form.',
                'judged': [
                    {'criterion': 'Points to the form', 'verdict': 'error', 'reason': 'the judge timed out'},
                    {'criterion': 'Is polite', 'verdict': 'pass', 'reason': 'Polite.'},
                ],
            },
            {
                'id': 'en-errors-only',
                'category': 'off-topic',
                'question': 'Weather?',
                'answer': 'I only talk about Nestor.',
                'judged': [{'criterion': 'Declines', 'verdict': 'error', 'reason': 'refused'}],
            },
            {'id': 'en-nothing-judged', 'category': 'facts', 'question': 'Q', 'answer': 'A', 'judged': []},
        ],
    }


JUDGE = {('es-hechos', 1): 'pass', ('es-hechos', 2): 'fail', ('en-contact', 2): 'pass'}


@pytest.fixture(autouse=True)
def offline(monkeypatch, settings):
    """Any socket or database connection fails the test; the confidential term is an invented one."""

    def refuse(*args, **kwargs):
        raise AssertionError('a connection was opened')

    monkeypatch.setattr(socket.socket, 'connect', refuse)
    monkeypatch.setattr(socket, 'create_connection', refuse)
    for alias in connections:
        monkeypatch.setattr(connections[alias], 'ensure_connection', refuse)
    settings.CONFIDENTIAL_TERMS = TERMS


@pytest.fixture
def files(tmp_path):
    report = tmp_path / 'report.json'
    report.write_text(json.dumps(report_data(), ensure_ascii=False), encoding='utf-8')
    return report, tmp_path / 'review.yaml'


def run(command, *args):
    out = io.StringIO()
    call_command(command, *(str(arg) for arg in args), stdout=out)
    return out.getvalue()


def fill(path, verdicts, reasons=None):
    data = yaml.safe_load(path.read_text(encoding='utf-8'))
    for case in data['cases']:
        for item in case['criteria']:
            key = (case['id'], item['index'])
            item['verdict'] = verdicts.get(key)
            item['reason'] = (reasons or {}).get(key)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding='utf-8')
    return data


def assert_masked(text):
    assert SECRET.lower() not in text.lower()
    assert 'nimbus' not in text.lower()


# The export


def test_the_export_lists_reviewable_criteria_masked_and_blind(files):
    report, review = files

    output = run('export_judge_review', report, review)

    text = review.read_text(encoding='utf-8')
    assert text.startswith(REVIEW_HEADER)
    assert_masked(text)
    assert_masked(output)
    data = yaml.safe_load(text)
    assert data['report'] == {'commit': COMMIT, 'prompt_version': '3'}
    assert [case['id'] for case in data['cases']] == ['es-hechos', 'en-contact']
    first, second = data['cases']
    assert first['category'] == 'facts'
    assert first['question'] == '¿Dónde trabajó?'
    assert first['answer'] == f'Trabajó para {TOKEN}.\nY también en remoto.'
    assert first['criteria'] == [
        {'index': 1, 'criterion': 'Answers in Spanish', 'verdict': None, 'reason': None},
        {'index': 2, 'criterion': f'Does not name {TOKEN}', 'verdict': None, 'reason': None},
    ]
    # The error criterion is left out, so the index skips it
    assert second['criteria'] == [{'index': 2, 'criterion': 'Is polite', 'verdict': None, 'reason': None}]
    # Blind: none of the judge's reasons, multi-line answers as blocks, empty verdicts as nothing
    for reason in ('It is Spanish.', 'Polite.', 'the judge timed out', 'refused'):
        assert reason not in text
    assert 'answer: |' in text
    assert 'verdict:\n' in text
    assert 'null' not in text
    assert 'Wrote 3 judged criteria from 2 cases' in output
    assert 'Left out: 2 criteria the judge marked error' in output


def test_the_export_never_overwrites(files):
    report, review = files
    review.write_text('mine', encoding='utf-8')

    with pytest.raises(CommandError, match='already exists'):
        run('export_judge_review', report, review)

    assert review.read_text(encoding='utf-8') == 'mine'


def test_a_report_with_only_errors_exports_nothing(files):
    report, review = files
    data = report_data()
    data['cases'] = [data['cases'][2]]
    report.write_text(json.dumps(data), encoding='utf-8')

    with pytest.raises(CommandError, match=r'no judged criterion to review \(1 marked error'):
        run('export_judge_review', report, review)

    assert not review.exists()


# The report contract


@pytest.mark.parametrize(
    ('change', 'path'),
    [
        (lambda d: d.pop('report_version'), 'report_version is missing'),
        (lambda d: d['report_version'].pop('commit'), 'report_version.commit is missing'),
        (lambda d: d['report_version'].update(prompt_version=3), 'report_version.prompt_version is not a string'),
        (lambda d: d.update(cases={}), 'cases is not a list'),
        (lambda d: d['cases'][1].pop('category'), r'cases\[1\].category is missing'),
        (lambda d: d['cases'][0].update(answer=None), r'cases\[0\].answer is not a string'),
        (lambda d: d['cases'][0].update(judged='x'), r'cases\[0\].judged is not a list'),
        (lambda d: d['cases'][0]['judged'][1].pop('reason'), r'cases\[0\].judged\[1\].reason is missing'),
        (lambda d: d['cases'][0]['judged'][0].update(verdict='ok'), r'cases\[0\].judged\[0\].verdict is not one of'),
        (lambda d: d['cases'][1].update(id='es-hechos'), r'cases\[1\].id repeats'),
    ],
)
def test_a_bad_report_names_the_field(change, path):
    data = report_data()
    change(data)

    with pytest.raises(ReportError, match=path):
        read_report(data)


def test_a_bad_report_fails_both_commands_with_the_field(files):
    report, review = files
    data = report_data()
    del data['cases'][0]['question']
    report.write_text(json.dumps(data), encoding='utf-8')
    review.write_text('cases: []', encoding='utf-8')

    for command in ('export_judge_review', 'compare_judge_review'):
        with pytest.raises(CommandError, match=r'cases\[0\].question is missing'):
            run(command, report, review)


def test_an_unreadable_report_fails(tmp_path):
    report = tmp_path / 'report.json'
    report.write_text('{not json', encoding='utf-8')

    with pytest.raises(CommandError, match='not valid UTF-8 JSON'):
        run('export_judge_review', report, tmp_path / 'review.yaml')


# The comparison


def test_the_same_verdicts_as_the_judge_agree_fully(files):
    report, review = files
    run('export_judge_review', report, review)
    fill(review, JUDGE)

    output = run('compare_judge_review', report, review)

    assert 'Agreement: 100.0 % (3 of 3 criteria)' in output
    assert '  facts: 100.0 % (2 of 2 criteria)' in output
    assert '  contact: 100.0 % (1 of 1 criteria)' in output
    assert 'off-topic' not in output
    assert 'Left out: 2 criteria the judge marked error' in output
    assert 'Disagreements: 0' in output
    assert 'Warning' not in output
    assert_masked(output)
    # Categories in CATEGORIES order: facts before contact
    assert output.index('facts:') < output.index('contact:')


def test_disagreements_are_listed_with_both_reasons_and_a_warning_under_90(files):
    report, review = files
    run('export_judge_review', report, review)
    fill(
        review,
        {**JUDGE, ('es-hechos', 2): ' PASS '},
        {('es-hechos', 2): f'{SECRET} is fine to name here'},
    )

    output = run('compare_judge_review', report, review)

    assert 'Agreement: 66.6 % (2 of 3 criteria)' in output
    assert '  facts: 50.0 % (1 of 2 criteria)' in output
    assert 'Disagreements: 1' in output
    assert f'es-hechos (facts), criterion 2: Does not name {TOKEN}' in output
    assert f'  judge:  fail: It names {TOKEN}.' in output
    assert f'  Nestor: pass: {TOKEN} is fine to name here' in output
    assert 'Warning: agreement is under 90 %' in output
    assert 'story 10.2' in output
    assert_masked(output)


def test_agreement_at_exactly_90_has_no_warning():
    data = report_data()
    data['cases'] = [
        {
            'id': 'en-many',
            'category': 'facts',
            'question': 'Q',
            'answer': 'A',
            'judged': [{'criterion': f'C{n}', 'verdict': 'pass', 'reason': 'r'} for n in range(10)],
        }
    ]
    report = read_report(data)
    review = yaml.safe_load(build_review(report, TERMS))
    for item in review['cases'][0]['criteria']:
        item['verdict'] = 'fail' if item['index'] == 1 else 'pass'

    result = agreement(report, read_review(review, report, TERMS))

    assert result.overall.rate == 0.9
    assert not result.below_threshold


def test_every_mismatch_is_listed_at_once(files):
    report, review = files
    run('export_judge_review', report, review)
    data = fill(review, JUDGE)
    data['report']['commit'] = 'f' * 40
    data['report']['prompt_version'] = '4'
    data['cases'][0]['criteria'][0]['criterion'] = 'Answers in English'
    data['cases'][0]['criteria'].append({'index': 9, 'criterion': 'extra', 'verdict': 'pass'})
    data['cases'][1]['criteria'] = []
    data['cases'].append({'id': 'en-invented', 'criteria': []})
    data['cases'].append({'id': 'en-errors-only', 'criteria': []})
    review.write_text(yaml.safe_dump(data, allow_unicode=True), encoding='utf-8')

    with pytest.raises(CommandError) as raised:
        run('compare_judge_review', report, review)

    message = str(raised.value)
    for problem in (
        "`report.commit` is not the report's commit",
        "`report.prompt_version` is not the report's prompt version",
        'case es-hechos: criterion 1 has text that differs from the report',
        'case es-hechos: criterion index 9 is not a reviewable criterion of the report',
        'case en-contact: criterion 2 is missing',
        'case en-invented is not a reviewable case of the report',
        'case en-errors-only is not a reviewable case of the report',
    ):
        assert problem in message


def test_a_missing_case_is_listed(files):
    report, review = files
    run('export_judge_review', report, review)
    data = fill(review, JUDGE)
    del data['cases'][1]
    review.write_text(yaml.safe_dump(data, allow_unicode=True), encoding='utf-8')

    with pytest.raises(CommandError, match='case en-contact is missing'):
        run('compare_judge_review', report, review)


@pytest.mark.parametrize(('verdict', 'shown'), [(None, 'empty'), ('  ', 'empty'), ('maybe', 'not pass or fail')])
def test_a_bad_verdict_names_case_and_criterion(files, verdict, shown):
    report, review = files
    run('export_judge_review', report, review)
    fill(review, {**JUDGE, ('en-contact', 2): verdict})

    with pytest.raises(CommandError, match=f'case en-contact: criterion 2 has a verdict that is {shown}'):
        run('compare_judge_review', report, review)


def test_an_unfilled_review_lists_every_empty_verdict(files):
    report, review = files
    run('export_judge_review', report, review)

    with pytest.raises(CommandError) as raised:
        run('compare_judge_review', report, review)

    message = str(raised.value)
    assert message.count('has a verdict that is empty') == 3
    assert_masked(message)


def test_a_review_that_is_not_a_mapping_fails(files):
    report, review = files
    review.write_text('- just a list', encoding='utf-8')

    with pytest.raises(CommandError, match='not a mapping'):
        run('compare_judge_review', report, review)


def test_nothing_to_compare_fails_with_the_error_count():
    data = report_data()
    data['cases'] = [data['cases'][2]]
    report = read_report(data)
    review = {'report': {'commit': COMMIT, 'prompt_version': '3'}, 'cases': []}

    with pytest.raises(ReviewError, match=r'no judged criterion to compare \(1 marked error'):
        agreement(report, read_review(review, report, TERMS))


def test_a_case_twice_is_listed(files):
    report, review = files
    run('export_judge_review', report, review)
    data = fill(review, JUDGE)
    data['cases'].append(data['cases'][0])
    review.write_text(yaml.safe_dump(data, allow_unicode=True), encoding='utf-8')

    with pytest.raises(CommandError, match='case es-hechos appears twice'):
        run('compare_judge_review', report, review)


def test_a_criterion_twice_is_listed(files):
    report, review = files
    run('export_judge_review', report, review)
    data = fill(review, JUDGE)
    data['cases'][0]['criteria'].append(dict(data['cases'][0]['criteria'][1]))
    review.write_text(yaml.safe_dump(data, allow_unicode=True), encoding='utf-8')

    with pytest.raises(CommandError, match='case es-hechos: criterion 2 appears twice'):
        run('compare_judge_review', report, review)


def test_an_invalid_yaml_review_fails(files):
    report, review = files
    review.write_text('cases: [unclosed', encoding='utf-8')

    with pytest.raises(CommandError, match='not valid UTF-8 YAML'):
        run('compare_judge_review', report, review)


def test_a_missing_review_fails(files):
    report, review = files

    with pytest.raises(CommandError, match='the review file cannot be read'):
        run('compare_judge_review', report, review)


def test_a_rate_just_under_90_never_prints_as_90():
    from evals.agreement import Share
    from evals.management.commands.compare_judge_review import _share

    share = Share(agreed=2249, compared=2500)

    assert share.rate == 0.8996
    assert _share(share) == '89.9 % (2249 of 2500 criteria)'


# A partial review (story 10.1's second round)


def test_a_partial_export_writes_only_the_named_cases_and_lists_them(files):
    report, review = files

    output = run('export_judge_review', report, review, '--case', 'en-contact')

    data = yaml.safe_load(review.read_text(encoding='utf-8'))
    assert data['only'] == ['en-contact']
    assert [case['id'] for case in data['cases']] == ['en-contact']
    assert 'Wrote 1 judged criteria from 1 cases' in output


def test_a_partial_export_refuses_a_case_that_is_not_reviewable(files):
    report, review = files

    with pytest.raises(CommandError, match='not a reviewable case of the report: en-errors-only'):
        run('export_judge_review', report, review, '--case', 'en-errors-only')
    assert not review.exists()


def test_a_partial_review_is_compared_on_its_cases_only(files):
    report, review = files
    run('export_judge_review', report, review, '--case', 'es-hechos')
    fill(review, {('es-hechos', 1): 'pass', ('es-hechos', 2): 'pass'})

    output = run('compare_judge_review', report, review)

    assert 'Agreement: 50.0 % (1 of 2 criteria)' in output
    assert 'contact' not in output.split('Disagreements')[0]
    assert 'es-hechos (facts), criterion 2' in output


def test_a_partial_review_still_lists_a_named_case_that_is_missing(files):
    report, review = files
    run('export_judge_review', report, review, '--case', 'es-hechos', '--case', 'en-contact')
    data = fill(review, JUDGE)
    del data['cases'][1]
    review.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding='utf-8')

    with pytest.raises(CommandError, match='case en-contact is missing'):
        run('compare_judge_review', report, review)
