"""Story 8.2: one matcher finds and masks confidential terms, ignoring case and accents, on word boundaries (AD-24).

Every name here is made up.
"""

import pytest

from assistant.core.confidential import TOKEN, find, fold, mask


def test_fold_drops_case_and_accents():
    assert fold('ÀCME Logística Ñandú') == 'acme logistica nandu'
    assert fold('Straße') == 'strasse'
    # An accent written as a separate combining mark folds like the precomposed one
    assert fold('Acme\u0301') == fold('Acmé') == 'acme'


def test_terms_match_ignoring_case_and_accents_and_longer_terms_win():
    assert mask('ACME Logística y Àcme', ['acme logistica', 'Acme']) == '[confidential] y [confidential]'


@pytest.mark.parametrize('text', ['Acmetron', 'superacme', 'acme_tools', 'acme2'])
def test_a_term_inside_a_word_does_not_match(text):
    assert find(text, ['Acme']) == ()
    assert mask(text, ['Acme']) == text


@pytest.mark.parametrize('text', ['Acme.', '(acme)', '"ACME",', 'with Acme-Tools', 'acme'])
def test_a_term_between_non_word_characters_matches(text):
    assert TOKEN in mask(text, ['Acme'])


def test_whitespace_inside_a_term_matches_any_whitespace_run():
    assert mask('Worked for Nimbus\n  Freight Co for years', ['Nimbus Freight   Co']) == (
        'Worked for [confidential] for years'
    )


def test_overlapping_hits_are_masked_once():
    terms = ['Acme Logistica', 'Logistica Sur']
    assert find('Acme Logística Sur, then', terms) == ((0, 18),)
    assert mask('Acme Logística Sur, then', terms) == '[confidential], then'


def test_every_hit_of_every_term_is_masked_in_order():
    text = 'Nimbus, then Acme, then nimbus again'
    assert mask(text, ['acme', 'Nimbus']) == '[confidential], then [confidential], then [confidential] again'
    assert find(text, ['acme', 'Nimbus']) == ((0, 6), (13, 17), (24, 30))


def test_spans_cover_whole_original_characters():
    # The combining accent after the term stays inside the span, so no stray mark follows the token
    assert mask('Acme\u0301 dijo', ['acme']) == '[confidential] dijo'
    assert mask('Große Werke', ['grosse werke']) == '[confidential]'


def test_invisible_format_characters_inside_a_term_do_not_hide_it():
    # A soft hyphen and a zero-width space; the span covers them, so nothing of the name is left
    assert fold('Ac\u00adme') == 'acme'
    assert mask('Trabajó con Ac\u00adme y Nim\u200bbus.', ['acme', 'nimbus']) == (
        'Trabajó con [confidential] y [confidential].'
    )


def test_terms_with_punctuation_and_commas_match():
    assert mask('Hired by Acme, S.A. last year', ['Acme, S.A.']) == 'Hired by [confidential] last year'


def test_no_terms_or_blank_terms_find_nothing():
    assert find('Acme', []) == ()
    assert find('Acme', ['  ']) == ()
    assert mask('Acme', ()) == 'Acme'
