"""Story 4.2: Nestor labels conversations and flags bad answers in the admin, mounted by `ADMIN_ENABLED`."""

import importlib
import re
import uuid
from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.admin.sites import site
from django.core.management import call_command
from django.db import connection
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import clear_url_caches
from django.utils import timezone

import config.urls
from assistant.persistence.admin import ConversationAdmin, MessageAdmin, MessageInline
from assistant.persistence.models import Conversation, Message, VisitorType

pytestmark = pytest.mark.django_db

# Plainly made up: no visitor text or real data in tests
QUESTION = 'Test question?'
ANSWER = 'Test answer.'
NOTE = 'Invented a client.'

MESSAGE_LABELS = {'bad_answer', 'bad_answer_note'}


def make_message(conversation, created_at=None, **fields):
    values = {
        'created_at': created_at or timezone.now(),
        'question': QUESTION,
        'answer': ANSWER,
        'page_language': 'en',
        'reason': 'answered',
        'model_id': 'claude-haiku-5-5',
        'input_tokens': 1200,
        'output_tokens': 80,
        'latency_ms': 850,
        'cost_eur': Decimal('0.001234'),
        'prompt_version': 'clio-v3',
        'prompt_hash': 'abc123',
        'source_ids': ['log'],
        **fields,
    }
    return Message.objects.create(conversation=conversation, **values)


def _reload_urls():
    importlib.reload(config.urls)
    clear_url_caches()


@pytest.fixture
def mount(settings, request):
    """Reload the URLs with the given DEBUG and ADMIN_ENABLED, and put them back as they were afterwards.

    The test clients send Host: localhost, as the tunnel does; with DEBUG off, the admin answers no other host.
    """
    original = (settings.DEBUG, settings.ADMIN_ENABLED)
    settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, 'localhost', '127.0.0.1', 'clio.nestorbracho.com']
    for name in ('client', 'admin_client'):
        if name in request.fixturenames:
            request.getfixturevalue(name).defaults['HTTP_HOST'] = 'localhost'

    def apply(debug=False, admin_enabled=True):
        settings.DEBUG, settings.ADMIN_ENABLED = debug, admin_enabled
        _reload_urls()

    yield apply
    settings.DEBUG, settings.ADMIN_ENABLED = original
    _reload_urls()


# --- Fields and the migration ---


def test_visitor_types_are_the_contracts():
    assert [choice.value for choice in VisitorType] == ['recruiter', 'client', 'curious', 'other', 'unlabelled']


def test_new_rows_start_unlabelled_and_unflagged():
    conversation = Conversation.objects.create()
    message = make_message(conversation)
    conversation.refresh_from_db()
    message.refresh_from_db()

    assert conversation.visitor_type == VisitorType.UNLABELLED
    assert (message.bad_answer, message.bad_answer_note) == (False, '')


def test_an_insert_without_the_new_columns_gets_the_database_defaults():
    """The image already running when 0002 is applied knows nothing of the new columns (AD-14)."""
    conversation_id, message_id = uuid.uuid4(), uuid.uuid4()
    with connection.cursor() as cursor:
        cursor.execute(
            'INSERT INTO persistence_conversation (id, created_at) VALUES (%s, %s)', [conversation_id, timezone.now()]
        )
        cursor.execute(
            'INSERT INTO persistence_message (id, conversation_id, created_at, question, page_language, reason, '
            'latency_ms, cut_off) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)',
            [message_id, conversation_id, timezone.now(), QUESTION, 'en', 'answered', 850, False],
        )

    assert Conversation.objects.get(pk=conversation_id).visitor_type == 'unlabelled'
    message = Message.objects.get(pk=message_id)
    assert (message.bad_answer, message.bad_answer_note) == (False, '')


def test_purge_empties_the_texts_and_keeps_the_labels():
    conversation = Conversation.objects.create(visitor_type=VisitorType.RECRUITER)
    message = make_message(
        conversation, created_at=timezone.now() - timedelta(days=91), bad_answer=True, bad_answer_note=NOTE
    )

    call_command('purge_texts')

    message.refresh_from_db()
    conversation.refresh_from_db()
    assert (message.question, message.answer) == ('', '')
    assert (message.bad_answer, message.bad_answer_note) == (True, NOTE)
    assert conversation.visitor_type == VisitorType.RECRUITER


# --- What the admin lets Nestor change ---


@pytest.fixture
def staff_request(admin_user):
    request = RequestFactory().get('/admin/')
    request.user = admin_user
    return request


@pytest.mark.parametrize('model', [Conversation, Message])
def test_the_admin_changes_but_never_adds_or_deletes(model, staff_request):
    model_admin = site._registry[model]

    assert model_admin.has_view_permission(staff_request)
    assert model_admin.has_change_permission(staff_request)
    assert not model_admin.has_add_permission(staff_request)
    assert not model_admin.has_delete_permission(staff_request)


def test_the_inline_changes_but_never_adds_or_deletes(staff_request):
    inline = MessageInline(Conversation, site)
    conversation = Conversation.objects.create()

    assert inline.has_change_permission(staff_request, conversation)
    assert not inline.has_add_permission(staff_request, conversation)
    assert not inline.has_delete_permission(staff_request, conversation)
    assert inline.can_delete is False


def _all_fields(model):
    return {field.name for field in model._meta.fields}


def test_a_conversation_edits_only_its_visitor_type(staff_request):
    conversation = Conversation.objects.create()
    model_admin = site._registry[Conversation]

    form = model_admin.get_form(staff_request, conversation)
    assert set(form.base_fields) == {'visitor_type'}
    assert set(model_admin.get_readonly_fields(staff_request, conversation)) == _all_fields(Conversation) - {
        'visitor_type'
    }
    assert model_admin.list_editable == ('visitor_type',)
    assert 'visitor_type' in model_admin.list_display


def test_a_message_edits_only_its_flag_and_note(staff_request):
    conversation = Conversation.objects.create()
    message = make_message(conversation)
    model_admin = site._registry[Message]

    form = model_admin.get_form(staff_request, message)
    assert set(form.base_fields) == MESSAGE_LABELS
    assert set(model_admin.get_readonly_fields(staff_request, message)) == _all_fields(Message) - MESSAGE_LABELS
    # Every field is shown, read-only or not
    assert set(model_admin.get_fields(staff_request, message)) == _all_fields(Message)


def test_an_inline_message_edits_only_its_flag_and_note(staff_request):
    conversation = Conversation.objects.create()
    formset = MessageInline(Conversation, site).get_formset(staff_request, conversation)

    # The inline's own keys, the message id and its conversation, are hidden and not editable
    assert set(formset.form.base_fields) - {'id', 'conversation'} == MESSAGE_LABELS


@pytest.mark.parametrize(
    ('model_admin', 'labels', 'make'),
    [
        (ConversationAdmin, {'visitor_type': VisitorType.CLIENT}, lambda: Conversation.objects.create()),
        (
            MessageAdmin,
            {'bad_answer': True, 'bad_answer_note': NOTE},
            lambda: make_message(Conversation.objects.create()),
        ),
    ],
)
def test_a_save_writes_only_the_labels(model_admin, labels, make, staff_request):
    """A page opened before the purge must not bring the emptied texts back on save."""
    obj = make()
    stale = type(obj).objects.get(pk=obj.pk)
    # The purge, or the runner, writes in between
    type(obj).objects.filter(pk=obj.pk).update(created_at=timezone.now() - timedelta(days=400))
    if isinstance(obj, Message):
        Message.objects.filter(pk=obj.pk).update(question='', answer='')
    for name, value in labels.items():
        setattr(stale, name, value)

    model_admin(type(obj), site).save_model(staff_request, stale, form=None, change=True)

    fresh = type(obj).objects.get(pk=obj.pk)
    assert all(getattr(fresh, name) == value for name, value in labels.items())
    assert fresh.created_at < timezone.now() - timedelta(days=399)
    if isinstance(obj, Message):
        assert (fresh.question, fresh.answer) == ('', '')


# --- Through the admin's pages ---


def _updated_columns(queries):
    """{table: set of columns} for every UPDATE of the persistence tables."""
    columns = {}
    for query in queries:
        match = re.match(r'UPDATE "(persistence_\w+)" SET (.*) WHERE', query['sql'])
        if match:
            columns.setdefault(match.group(1), set()).update(re.findall(r'"(\w+)" = ', match.group(2)))
    return columns


def _conversation_form(conversation, message, **message_fields):
    return {
        'visitor_type': 'recruiter',
        'messages-TOTAL_FORMS': '1',
        'messages-INITIAL_FORMS': '1',
        'messages-MIN_NUM_FORMS': '0',
        'messages-MAX_NUM_FORMS': '1000',
        'messages-0-id': str(message.pk),
        'messages-0-conversation': str(conversation.pk),
        **{f'messages-0-{name}': value for name, value in message_fields.items()},
    }


def test_labelling_a_conversation_and_flagging_its_message_writes_only_the_labels(mount, admin_client):
    mount()
    conversation = Conversation.objects.create()
    message = make_message(conversation)
    url = f'/admin/persistence/conversation/{conversation.pk}/change/'

    page = admin_client.get(url)
    assert page.status_code == 200
    with CaptureQueriesContext(connection) as queries:
        response = admin_client.post(
            url, _conversation_form(conversation, message, bad_answer='on', bad_answer_note=NOTE)
        )

    assert response.status_code == 302, response.context and response.context['errors']
    conversation.refresh_from_db()
    message.refresh_from_db()
    assert conversation.visitor_type == 'recruiter'
    assert (message.bad_answer, message.bad_answer_note) == (True, NOTE)
    assert (message.question, message.answer) == (QUESTION, ANSWER)
    assert _updated_columns(queries.captured_queries) == {
        'persistence_conversation': {'visitor_type'},
        'persistence_message': MESSAGE_LABELS,
    }


def test_a_note_over_280_characters_is_a_form_error(mount, admin_client):
    mount()
    conversation = Conversation.objects.create()
    message = make_message(conversation)

    response = admin_client.post(
        f'/admin/persistence/message/{message.pk}/change/', {'bad_answer': 'on', 'bad_answer_note': 'x' * 281}
    )

    assert response.status_code == 200
    assert 'bad_answer_note' in response.context['adminform'].form.errors
    message.refresh_from_db()
    assert (message.bad_answer, message.bad_answer_note) == (False, '')


def test_flagging_on_the_message_page_writes_only_the_flag_and_note(mount, admin_client):
    mount()
    message = make_message(Conversation.objects.create())

    with CaptureQueriesContext(connection) as queries:
        response = admin_client.post(
            f'/admin/persistence/message/{message.pk}/change/',
            {'bad_answer': 'on', 'bad_answer_note': NOTE, 'question': 'changed', 'latency_ms': '1'},
        )

    assert response.status_code == 302
    message.refresh_from_db()
    assert (message.bad_answer, message.bad_answer_note) == (True, NOTE)
    assert (message.question, message.latency_ms) == (QUESTION, 850)
    assert _updated_columns(queries.captured_queries) == {'persistence_message': MESSAGE_LABELS}


def test_labelling_from_the_conversation_list_writes_only_the_visitor_type(mount, admin_client):
    mount()
    conversation = Conversation.objects.create()

    with CaptureQueriesContext(connection) as queries:
        response = admin_client.post(
            '/admin/persistence/conversation/',
            {
                'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '1',
                'form-MIN_NUM_FORMS': '0',
                'form-MAX_NUM_FORMS': '1000',
                'form-0-id': str(conversation.pk),
                'form-0-visitor_type': 'curious',
                '_save': 'Save',
            },
        )

    assert response.status_code == 302
    conversation.refresh_from_db()
    assert conversation.visitor_type == 'curious'
    assert _updated_columns(queries.captured_queries) == {'persistence_conversation': {'visitor_type'}}


def test_the_admin_has_no_add_or_delete_pages(mount, admin_client):
    mount()
    conversation = Conversation.objects.create()

    assert admin_client.get('/admin/persistence/conversation/add/').status_code == 403
    assert admin_client.get(f'/admin/persistence/conversation/{conversation.pk}/delete/').status_code == 403
    assert admin_client.get('/admin/persistence/message/add/').status_code == 403


# --- Where the admin is mounted ---


@pytest.mark.parametrize(
    ('debug', 'admin_enabled', 'mounted'),
    [(False, False, False), (True, False, True), (False, True, True), (True, True, True)],
)
def test_the_admin_and_its_static_files_are_mounted_by_debug_or_the_flag(debug, admin_enabled, mounted, mount):
    mount(debug=debug, admin_enabled=admin_enabled)
    patterns = {str(pattern.pattern) for pattern in config.urls.urlpatterns}

    assert ('admin/' in patterns) is mounted
    assert ('^static/(?P<path>.*)$' in patterns) is mounted


def test_with_the_admin_off_django_answers_404(mount, client):
    mount(debug=False, admin_enabled=False)

    assert client.get('/admin/').status_code == 404
    assert client.get('/admin/login/').status_code == 404
    assert client.get('/static/admin/css/base.css').status_code == 404


def test_with_the_flag_and_debug_off_the_admin_is_served_with_its_styles(mount, client):
    mount(debug=False, admin_enabled=True)

    login = client.get('/admin/login/')
    assert login.status_code == 200
    assert b'/static/admin/css/base.css' in login.content

    stylesheet = client.get('/static/admin/css/base.css')
    assert stylesheet.status_code == 200
    assert stylesheet['Content-Type'].startswith('text/css')
    assert b''.join(stylesheet.streaming_content)
    stylesheet.close()


@pytest.mark.parametrize('path', ['/admin/', '/admin', '/admin/login/', '/static/admin/css/base.css'])
def test_with_the_flag_on_the_public_host_gets_404_from_django(mount, client, path):
    mount(debug=False, admin_enabled=True)

    response = client.get(path, HTTP_HOST='clio.nestorbracho.com')

    assert response.status_code == 404
    assert response['Cache-Control'] == 'no-store'


@pytest.mark.parametrize('host', ['localhost', 'localhost:8000', '127.0.0.1:8000'])
def test_with_the_flag_on_localhost_is_served(mount, client, host):
    mount(debug=False, admin_enabled=True)

    assert client.get('/admin/login/', HTTP_HOST=host).status_code == 200
    stylesheet = client.get('/static/admin/css/base.css', HTTP_HOST=host)
    assert stylesheet.status_code == 200
    stylesheet.close()


def test_the_public_host_still_reaches_the_api(mount, client):
    mount(debug=False, admin_enabled=True)

    assert client.get('/admin/', HTTP_HOST='clio.nestorbracho.com').status_code == 404
    assert client.get('/healthz', HTTP_HOST='clio.nestorbracho.com').status_code != 404


# --- More of what the admin refuses ---


def test_a_note_without_the_flag_is_refused_on_the_message_page(mount, admin_client):
    mount()
    message = make_message(Conversation.objects.create())

    response = admin_client.post(f'/admin/persistence/message/{message.pk}/change/', {'bad_answer_note': NOTE})

    assert response.status_code == 200
    assert 'bad_answer_note' in response.context['adminform'].form.errors
    message.refresh_from_db()
    assert (message.bad_answer, message.bad_answer_note) == (False, '')


def test_a_note_without_the_flag_is_refused_inline(mount, admin_client):
    mount()
    conversation = Conversation.objects.create()
    message = make_message(conversation)

    response = admin_client.post(
        f'/admin/persistence/conversation/{conversation.pk}/change/',
        _conversation_form(conversation, message, bad_answer_note=NOTE),
    )

    assert response.status_code == 200
    (formset,) = response.context['inline_admin_formsets']
    assert 'bad_answer_note' in formset.formset.forms[0].errors
    conversation.refresh_from_db()
    message.refresh_from_db()
    assert conversation.visitor_type == 'unlabelled'
    assert message.bad_answer_note == ''


def test_a_flag_without_a_note_is_allowed(mount, admin_client):
    mount()
    message = make_message(Conversation.objects.create())

    response = admin_client.post(f'/admin/persistence/message/{message.pk}/change/', {'bad_answer': 'on'})

    assert response.status_code == 302
    message.refresh_from_db()
    assert (message.bad_answer, message.bad_answer_note) == (True, '')


def test_texts_posted_through_the_inline_are_ignored(mount, admin_client):
    mount()
    conversation = Conversation.objects.create()
    message = make_message(conversation)

    response = admin_client.post(
        f'/admin/persistence/conversation/{conversation.pk}/change/',
        _conversation_form(conversation, message, bad_answer='on', question='changed', answer='changed'),
    )

    assert response.status_code == 302
    message.refresh_from_db()
    assert (message.question, message.answer, message.bad_answer) == (QUESTION, ANSWER, True)


def test_an_unknown_visitor_type_is_a_form_error(mount, admin_client):
    mount()
    conversation = Conversation.objects.create()
    message = make_message(conversation)
    form = {**_conversation_form(conversation, message), 'visitor_type': 'investor'}

    response = admin_client.post(f'/admin/persistence/conversation/{conversation.pk}/change/', form)

    assert response.status_code == 200
    assert 'visitor_type' in response.context['adminform'].form.errors
    conversation.refresh_from_db()
    assert conversation.visitor_type == 'unlabelled'


def test_the_message_delete_page_is_forbidden(mount, admin_client):
    mount()
    message = make_message(Conversation.objects.create())

    assert admin_client.get(f'/admin/persistence/message/{message.pk}/delete/').status_code == 403


@pytest.mark.parametrize('model', [Conversation, Message])
def test_no_changelist_offers_delete_selected(model, staff_request):
    assert 'delete_selected' not in site._registry[model].get_actions(staff_request)


def test_conversations_list_oldest_first_by_date():
    model_admin = site._registry[Conversation]
    assert model_admin.ordering == ('created_at',)
    assert model_admin.date_hierarchy == 'created_at'


# --- Degraded retrieval (story 6.2) ---


def test_messages_filter_by_degradation_and_its_kind_read_only():
    model_admin = site._registry[Message]
    assert {'knowledge_degraded', 'knowledge_degraded_kind'} <= set(model_admin.list_filter)
    assert {'knowledge_degraded', 'knowledge_degraded_kind'} <= set(model_admin.readonly_fields)


def test_the_changelist_filters_degraded_messages_by_kind(mount, admin_client):
    mount()
    conversation = Conversation.objects.create()
    degraded = make_message(conversation, knowledge_degraded=True, knowledge_degraded_kind='EmbeddingError')
    healthy = make_message(conversation, knowledge_degraded=False)
    make_message(conversation)

    response = admin_client.get('/admin/persistence/message/', {'knowledge_degraded__exact': '1'})
    assert response.status_code == 200
    assert [message.pk for message in response.context['cl'].result_list] == [degraded.pk]

    response = admin_client.get('/admin/persistence/message/', {'knowledge_degraded_kind': 'EmbeddingError'})
    assert response.status_code == 200
    assert [message.pk for message in response.context['cl'].result_list] == [degraded.pk]

    response = admin_client.get('/admin/persistence/message/', {'knowledge_degraded__exact': '0'})
    assert [message.pk for message in response.context['cl'].result_list] == [healthy.pk]


def test_an_insert_without_the_degradation_columns_leaves_them_null():
    """The image running when 0005 is applied knows nothing of the new columns (AD-14)."""
    conversation = Conversation.objects.create()
    message_id = uuid.uuid4()
    with connection.cursor() as cursor:
        cursor.execute(
            'INSERT INTO persistence_message (id, conversation_id, created_at, question, page_language, reason, '
            'latency_ms, cut_off) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)',
            [message_id, conversation.pk, timezone.now(), QUESTION, 'en', 'answered', 850, False],
        )

    message = Message.objects.get(pk=message_id)
    assert (message.knowledge_degraded, message.knowledge_degraded_kind) == (None, None)
