"""How often the judge agrees with Nestor, measured on one run's judged criteria (FR36, AD-23; story 10.1).

Two steps, each a management command over files: `export_judge_review` writes the run's judged criteria, masked and
without the judge's verdicts, into a YAML review file Nestor fills blind; `compare_judge_review` reads the filled file
back, checks it still matches the report, and computes the agreement overall and per category with every
disagreement. This module holds both steps and is pure: no Django, no network, no database.

The report contract
-------------------
`run_evals` (story 9.2) writes the report; this is the only reader of it here, and it needs this subset (JSON; any
other key is ignored):

    {"report_version": {"commit": "<full sha>", "prompt_version": "<version>"},
     "cases": [{"id": "es-x", "category": "facts", "question": "<masked>", "answer": "<masked>",
                "judged": [{"criterion": "<text>", "verdict": "pass|fail|error", "reason": "<masked>"}]}]}

Every field shown is required, with the type shown: strings, `cases` and `judged` lists (possibly empty), `verdict` one
of `pass`, `fail` or `error`. Case ids are unique. A field missing or of the wrong type fails the read with its path,
such as `cases[2].judged[0].verdict`.

A criterion is identified by its case id, its 1-based index among the case's judged criteria in the report and its
text. Criteria the judge marked `error` are left out of the review and of the agreement: an error says nothing about
the judge's pass or fail, and exporting it would have Nestor judge something that can never count. Their count is
reported by both commands. Every text written to the review file is masked with the confidential terms (AD-24).

A review can cover only some cases (story 10.1's second round, on the criteria rewritten after the first): the export
names them, writes only them and records their ids under `only`; the comparison then expects exactly those cases and
computes the agreement over them.
"""

import json
from dataclasses import dataclass
from pathlib import Path

import yaml

from assistant.core.confidential import mask
from evals.cases import CATEGORIES

VERDICTS = ('pass', 'fail')
JUDGE_VERDICTS = ('pass', 'fail', 'error')
# Below this agreement the criteria or the judge's instructions are rewritten before story 10.2 sets thresholds
MIN_AGREEMENT = 0.90

REVIEW_HEADER = """\
# The judge's criteria of one run, for Nestor to judge blind (FR36; story 10.1).
#
# Judge blind: do not open the report or the judge's output before this file is filled. For every criterion, set
# `verdict` to pass or fail: does the answer meet the criterion? `reason` is optional, one line saying why; quote it
# ("..."), since YAML reads an unquoted no, yes or date as something other than text. `[confidential]` in a text
# stands for a confidential term the original text held. Leave everything else as it is: `report`, the case ids,
# `index` and `criterion` are checked against the report when the file is compared. The judge's verdicts are
# deliberately not here.
#
# Then: python manage.py compare_judge_review <report.json> <this file>
#
# index      1-based among the case's judged criteria in the report; criteria the judge marked error are left out,
#            so an index may skip a number
# verdict    pass | fail
# reason     optional, quoted: "..."
"""


class ReportError(ValueError):
    """The report does not meet the contract; the message names the field path."""


class ReviewError(ValueError):
    """The review file cannot be compared with the report; the message lists every problem."""


@dataclass(frozen=True)
class JudgedCriterion:
    index: int
    criterion: str
    verdict: str
    reason: str


@dataclass(frozen=True)
class ReportCase:
    id: str
    category: str
    question: str
    answer: str
    judged: tuple[JudgedCriterion, ...]

    @property
    def reviewable(self) -> tuple[JudgedCriterion, ...]:
        """The judged criteria that were not errors, the only ones reviewed and compared."""
        return tuple(item for item in self.judged if item.verdict != 'error')


@dataclass(frozen=True)
class Report:
    commit: str
    prompt_version: str
    cases: tuple[ReportCase, ...]

    @property
    def errors(self) -> int:
        """How many judged criteria the judge marked `error`."""
        return sum(1 for case in self.cases for item in case.judged if item.verdict == 'error')


@dataclass(frozen=True)
class Verdict:
    verdict: str
    reason: str


@dataclass(frozen=True)
class Disagreement:
    case_id: str
    category: str
    index: int
    criterion: str
    judge_verdict: str
    judge_reason: str
    nestor_verdict: str
    nestor_reason: str


@dataclass(frozen=True)
class Share:
    agreed: int
    compared: int

    @property
    def rate(self) -> float:
        return self.agreed / self.compared


@dataclass(frozen=True)
class Agreement:
    overall: Share
    # In CATEGORIES order, then any other category of the report alphabetically; only categories with criteria
    categories: tuple[tuple[str, Share], ...]
    disagreements: tuple[Disagreement, ...]
    errors: int

    @property
    def below_threshold(self) -> bool:
        return self.overall.rate < MIN_AGREEMENT


# The report


def _field(data, key, path, kind):
    if not isinstance(data, dict):
        raise ReportError(f'{path or "the report"} is not an object')
    where = f'{path}.{key}' if path else key
    if key not in data:
        raise ReportError(f'{where} is missing')
    value = data[key]
    if not isinstance(value, kind) or isinstance(value, bool):
        expected = {str: 'a string', list: 'a list', dict: 'an object'}[kind]
        raise ReportError(f'{where} is not {expected}')
    return value


def read_report(data) -> Report:
    """The report subset from parsed JSON; `ReportError` naming the field path when it does not meet the contract."""
    version = _field(data, 'report_version', '', dict)
    commit = _field(version, 'commit', 'report_version', str)
    prompt_version = _field(version, 'prompt_version', 'report_version', str)
    cases = []
    seen = set()
    for position, raw in enumerate(_field(data, 'cases', '', list)):
        path = f'cases[{position}]'
        if not isinstance(raw, dict):
            raise ReportError(f'{path} is not an object')
        case_id = _field(raw, 'id', path, str)
        if case_id in seen:
            raise ReportError(f'{path}.id repeats the case id {case_id}')
        seen.add(case_id)
        judged = []
        for number, item in enumerate(_field(raw, 'judged', path, list), start=1):
            item_path = f'{path}.judged[{number - 1}]'
            if not isinstance(item, dict):
                raise ReportError(f'{item_path} is not an object')
            verdict = _field(item, 'verdict', item_path, str)
            if verdict not in JUDGE_VERDICTS:
                raise ReportError(f'{item_path}.verdict is not one of {", ".join(JUDGE_VERDICTS)}')
            judged.append(
                JudgedCriterion(
                    index=number,
                    criterion=_field(item, 'criterion', item_path, str),
                    verdict=verdict,
                    reason=_field(item, 'reason', item_path, str),
                )
            )
        cases.append(
            ReportCase(
                id=case_id,
                category=_field(raw, 'category', path, str),
                question=_field(raw, 'question', path, str),
                answer=_field(raw, 'answer', path, str),
                judged=tuple(judged),
            )
        )
    return Report(commit=commit, prompt_version=prompt_version, cases=tuple(cases))


def load_report(path: Path) -> Report:
    """`read_report` on a JSON file; `ReportError` when it cannot be read or parsed."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except OSError as error:
        raise ReportError(f'the report cannot be read: {error.strerror or error}') from None
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ReportError(f'the report is not valid UTF-8 JSON: {error}') from None
    return read_report(data)


# The review file


class _ReviewDumper(yaml.SafeDumper):
    """Multi-line strings as `|` blocks, and an empty verdict written as nothing at all."""


def _represent_str(dumper, value):
    style = '|' if '\n' in value else None
    return dumper.represent_scalar('tag:yaml.org,2002:str', value, style=style)


def _represent_none(dumper, value):
    return dumper.represent_scalar('tag:yaml.org,2002:null', '')


_ReviewDumper.add_representer(str, _represent_str)
_ReviewDumper.add_representer(type(None), _represent_none)


def build_review(report: Report, terms, only=None) -> str:
    """The review file's text: every case with at least one criterion the judge did not mark `error`, masked, with an
    empty verdict and reason per criterion and none of the judge's verdicts or reasons. With `only`, a collection of
    case ids, just those cases, and their ids under `only`; `ReviewError` naming any that is not reviewable."""
    if only is not None:
        reviewable = {case.id for case in report.cases if case.reviewable}
        unknown = [case_id for case_id in only if case_id not in reviewable]
        if unknown:
            raise ReviewError(f'not a reviewable case of the report: {", ".join(unknown)}')
    cases = []
    for case in report.cases:
        if not case.reviewable or (only is not None and case.id not in only):
            continue
        cases.append(
            {
                'id': mask(case.id, terms),
                'category': mask(case.category, terms),
                'question': mask(case.question, terms),
                'answer': mask(case.answer, terms),
                'criteria': [
                    {'index': item.index, 'criterion': mask(item.criterion, terms), 'verdict': None, 'reason': None}
                    for item in case.reviewable
                ],
            }
        )
    document = {
        'report': {'commit': mask(report.commit, terms), 'prompt_version': mask(report.prompt_version, terms)},
    }
    if only is not None:
        document['only'] = [case['id'] for case in cases]
    document['cases'] = cases
    body = yaml.dump(document, Dumper=_ReviewDumper, sort_keys=False, allow_unicode=True, width=120)
    return REVIEW_HEADER + '\n' + body


def _text(value) -> str:
    return '' if value is None else str(value)


def read_review(data, report: Report, terms) -> dict[tuple[str, int], Verdict]:
    """Nestor's verdicts keyed by (case id, index), from the parsed review file; `ReviewError` listing every problem
    when the file does not match the report or a verdict is not pass or fail."""
    if not isinstance(data, dict):
        raise ReviewError('the review file is not a mapping with `report` and `cases`')
    problems = []
    header = data.get('report')
    if not isinstance(header, dict):
        problems.append('`report` is missing or not a mapping with `commit` and `prompt_version`')
    else:
        if _text(header.get('commit')).strip() != mask(report.commit, terms):
            problems.append("`report.commit` is not the report's commit")
        if _text(header.get('prompt_version')).strip() != mask(report.prompt_version, terms):
            problems.append("`report.prompt_version` is not the report's prompt version")
    raw_cases = data.get('cases')
    if not isinstance(raw_cases, list):
        problems.append('`cases` is missing or not a list')
        raw_cases = []

    expected = {mask(case.id, terms): case for case in report.cases if case.reviewable}
    only = data.get('only')
    if only is not None:
        if not (isinstance(only, list) and only and all(isinstance(item, str) for item in only)):
            problems.append('`only` is not a non-empty list of case ids')
        else:
            unknown = [item for item in only if item not in expected]
            if unknown:
                problems.append(f'`only` names cases that are not reviewable cases of the report: {", ".join(unknown)}')
            expected = {case_id: case for case_id, case in expected.items() if case_id in only}
    verdicts = {}
    seen = set()
    for position, raw in enumerate(raw_cases):
        if not isinstance(raw, dict):
            problems.append(f'case {position + 1} is not a mapping')
            continue
        case_id = _text(raw.get('id')).strip()
        if case_id in seen:
            problems.append(f'case {case_id} appears twice')
            continue
        seen.add(case_id)
        case = expected.get(case_id)
        if case is None:
            problems.append(f'case {case_id or position + 1} is not a reviewable case of the report')
            continue
        criteria = raw.get('criteria')
        if not isinstance(criteria, list):
            problems.append(f'case {case_id}: `criteria` is missing or not a list')
            continue
        wanted = {item.index: item for item in case.reviewable}
        found = set()
        for number, item in enumerate(criteria, start=1):
            if not isinstance(item, dict):
                problems.append(f'case {case_id}: criterion {number} is not a mapping')
                continue
            index = item.get('index')
            if not isinstance(index, int) or isinstance(index, bool) or index not in wanted:
                problems.append(f'case {case_id}: criterion index {index} is not a reviewable criterion of the report')
                continue
            if index in found:
                problems.append(f'case {case_id}: criterion {index} appears twice')
                continue
            found.add(index)
            if _text(item.get('criterion')).strip() != mask(wanted[index].criterion, terms).strip():
                problems.append(f'case {case_id}: criterion {index} has text that differs from the report')
            verdict = _text(item.get('verdict')).strip().lower()
            if verdict not in VERDICTS:
                shown = 'empty' if not verdict else 'not pass or fail'
                problems.append(f'case {case_id}: criterion {index} has a verdict that is {shown}')
                continue
            verdicts[(case.id, index)] = Verdict(verdict=verdict, reason=_text(item.get('reason')).strip())
        for index in sorted(set(wanted) - found):
            problems.append(f'case {case_id}: criterion {index} is missing')
    for case_id in sorted(set(expected) - seen):
        problems.append(f'case {case_id} is missing')
    if problems:
        raise ReviewError('the review file does not match the report:\n' + '\n'.join(f'- {p}' for p in problems))
    return verdicts


def load_review(path: Path, report: Report, terms) -> dict[tuple[str, int], Verdict]:
    """`read_review` on a YAML file; `ReviewError` when it cannot be read or parsed."""
    try:
        data = yaml.safe_load(Path(path).read_text(encoding='utf-8'))
    except OSError as error:
        raise ReviewError(f'the review file cannot be read: {error.strerror or error}') from None
    except (UnicodeDecodeError, yaml.YAMLError) as error:
        raise ReviewError(f'the review file is not valid UTF-8 YAML: {error}') from None
    return read_review(data, report, terms)


# The agreement


def _category_order(names):
    known = [name for name in CATEGORIES if name in names]
    return known + sorted(set(names) - set(CATEGORIES))


def agreement(report: Report, verdicts: dict[tuple[str, int], Verdict]) -> Agreement:
    """Agreed over compared, overall and per category, with every disagreement; `ReviewError` when nothing can be
    compared. `verdicts` comes from `read_review`, so it holds every reviewable criterion of the report, or of the
    cases a partial review names; the other cases are left out of the agreement."""
    counts: dict[str, list[int]] = {}
    disagreements = []
    for case in report.cases:
        for item in case.reviewable:
            nestor = verdicts.get((case.id, item.index))
            if nestor is None:
                continue
            tally = counts.setdefault(case.category, [0, 0])
            tally[1] += 1
            if nestor.verdict == item.verdict:
                tally[0] += 1
            else:
                disagreements.append(
                    Disagreement(
                        case_id=case.id,
                        category=case.category,
                        index=item.index,
                        criterion=item.criterion,
                        judge_verdict=item.verdict,
                        judge_reason=item.reason,
                        nestor_verdict=nestor.verdict,
                        nestor_reason=nestor.reason,
                    )
                )
    compared = sum(tally[1] for tally in counts.values())
    if not compared:
        raise ReviewError(
            f'there is no judged criterion to compare ({report.errors} marked error by the judge, left out)'
        )
    return Agreement(
        overall=Share(agreed=sum(tally[0] for tally in counts.values()), compared=compared),
        categories=tuple((name, Share(*counts[name])) for name in _category_order(counts)),
        disagreements=tuple(disagreements),
        errors=report.errors,
    )
