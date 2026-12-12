"""Story 18.1: the live tier's `RecordingLookup` hands every call to production's lookup unchanged and keeps the
sections it returned, once per id, first seen first, for the judge's grounded criterion (FR105, AD-34, AD-47)."""

from assistant.core.ports import LookedUpSection, Lookup, Section
from evals.lookup import RecordingLookup


def found(section_id, text='text', language='en'):
    return LookedUpSection(
        section=Section(id=section_id, title=section_id.upper(), url=None), language=language, text=text
    )


class Inner:
    def __init__(self):
        self.calls = []

    def case_study(self, slug, language=None):
        self.calls.append(('case_study', slug, language))
        return Lookup(sections=(found('case-1', 'first'), found('case-2')))

    def stack(self, area, language=None):
        self.calls.append(('stack', area, language))
        if area == 'unknown':
            return Lookup(sections=(), known=('ai', 'web'))
        return Lookup(sections=(found('case-1', 'again'), found('stack-1')))

    def page_urls(self):
        self.calls.append(('page_urls',))
        return ('/en/', '/es/')


def test_every_call_reaches_the_inner_lookup_and_its_answer_is_returned_unchanged():
    inner = Inner()
    lookup = RecordingLookup(inner)

    assert lookup.case_study('wms', 'es') == inner.case_study('wms', 'es')
    assert lookup.stack('unknown') == Lookup(sections=(), known=('ai', 'web'))
    assert lookup.page_urls() == ('/en/', '/es/')
    assert inner.calls[0] == ('case_study', 'wms', 'es')
    assert ('stack', 'unknown', None) in inner.calls


def test_sections_are_kept_once_per_id_first_seen_first():
    lookup = RecordingLookup(Inner())
    assert lookup.sections == ()

    lookup.case_study('wms')
    lookup.stack('unknown')
    lookup.page_urls()
    lookup.stack('ai')

    assert [item.section.id for item in lookup.sections] == ['case-1', 'case-2', 'stack-1']
    assert lookup.sections[0].text == 'first'
