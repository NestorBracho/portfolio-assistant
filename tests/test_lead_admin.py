"""Story 13.2: Nestor reviews leads in an admin only he can reach (FR53, FR54, AD-36, NFR16).

The leads are listed newest first, filtered by status and visitor type and linked to their conversation; only the
status changes, and nothing is added or deleted. Each message shows its tool calls, their outcomes and the cost of the
turn's model calls. Then the locks Django holds: the routes do not exist with DEBUG and ADMIN_ENABLED off, every admin
URL sends an anonymous request to the login page, a non-staff user is refused, a public Host gets 404, and no
migration or fixture creates a user. nginx's own refusal of /admin and /static is proved in `test_production.py`.
"""

import re
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from django.contrib.admin.sites import site
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import URLPattern, URLResolver, get_resolver
from django.utils import timezone

from assistant.persistence.admin import LeadAdmin, LeadInline
from assistant.persistence.models import Conversation, Lead, LeadStatus, LeadVisitorType
from tests.test_labels import make_message

pytestmark = pytest.mark.django_db

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_HOST = 'clio.nestorbracho.com'
# Reserved example domains only (NFR16)
NAME, COMPANY, EMAIL, BODY = 'Sam Doe', 'Example Corp', 'sam.doe@example.com', 'A Django role, remote.'
LEAD_LABELS = {'status'}


def make_lead(conversation=None, created_at=None, **fields):
    values = {
        'visitor_type': LeadVisitorType.RECRUITER,
        'name': NAME,
        'company': COMPANY,
        'email': EMAIL,
        'message': BODY,
        **fields,
    }
    return Lead.objects.create(
        conversation=conversation or Conversation.objects.create(),
        message_id=uuid.uuid4(),
        created_at=created_at or timezone.now(),
        **values,
    )


def _updated_columns(queries):
    columns = {}
    for query in queries:
        match = re.match(r'UPDATE "(persistence_\w+)" SET (.*) WHERE', query['sql'])
        if match:
            columns.setdefault(match.group(1), set()).update(re.findall(r'"(\w+)" = ', match.group(2)))
    return columns


@pytest.fixture
def staff_request(admin_user, rf):
    request = rf.get('/admin/')
    request.user = admin_user
    return request


# --- What the lead admin lets Nestor change ---


def test_a_lead_changes_its_status_and_nothing_else(staff_request):
    lead = make_lead()
    model_admin = site._registry[Lead]

    assert model_admin.has_view_permission(staff_request)
    assert model_admin.has_change_permission(staff_request)
    assert not model_admin.has_add_permission(staff_request)
    assert not model_admin.has_delete_permission(staff_request, lead)
    assert set(model_admin.get_form(staff_request, lead).base_fields) == LEAD_LABELS
    fields = {field.name for field in Lead._meta.fields}
    assert set(model_admin.get_readonly_fields(staff_request, lead)) == (fields - LEAD_LABELS) | {'conversation_link'}
    assert model_admin.list_editable == ('status',)


def test_the_lead_inline_on_a_conversation_changes_nothing(staff_request):
    conversation = Conversation.objects.create()
    inline = LeadInline(Conversation, site)
    formset = inline.get_formset(staff_request, conversation)

    assert not inline.has_add_permission(staff_request, conversation)
    assert not inline.has_delete_permission(staff_request, conversation)
    assert inline.can_delete is False
    assert set(formset.form.base_fields) - {'id', 'conversation'} == set()


def test_a_save_writes_only_the_status_and_never_brings_back_purged_details(staff_request):
    """A lead page opened before the purge must not restore the details it emptied (FR52)."""
    lead = make_lead()
    stale = Lead.objects.get(pk=lead.pk)
    Lead.objects.filter(pk=lead.pk).update(name='', company='', email='', message='')
    stale.status = LeadStatus.HANDLED

    with CaptureQueriesContext(connection) as queries:
        LeadAdmin(Lead, site).save_model(staff_request, stale, form=None, change=True)

    fresh = Lead.objects.get(pk=lead.pk)
    assert fresh.status == LeadStatus.HANDLED
    assert (fresh.name, fresh.company, fresh.email, fresh.message) == ('', '', '', '')
    assert _updated_columns(queries.captured_queries) == {'persistence_lead': LEAD_LABELS}


# --- Through the admin's pages ---


def test_leads_are_listed_newest_first_each_linked_to_its_conversation(mount, admin_client):
    mount()
    now = timezone.now()
    old = make_lead(created_at=now - timedelta(days=2))
    new = make_lead(created_at=now)

    response = admin_client.get('/admin/persistence/lead/')

    assert response.status_code == 200
    assert list(response.context['cl'].result_list) == [new, old]
    content = response.content.decode()
    for lead in (old, new):
        assert f'/admin/persistence/conversation/{lead.conversation_id}/change/' in content
    assert content.index(str(new.conversation_id)) < content.index(str(old.conversation_id))


@pytest.mark.parametrize(
    ('query', 'expected'),
    [
        ('status=new', {'new-recruiter', 'new-client'}),
        ('status=spam', {'spam-client'}),
        ('visitor_type=client', {'new-client', 'spam-client'}),
        ('status=new&visitor_type=recruiter', {'new-recruiter'}),
    ],
)
def test_leads_are_filtered_by_status_and_visitor_type(mount, admin_client, query, expected):
    mount()
    leads = {
        'new-recruiter': make_lead(),
        'new-client': make_lead(visitor_type=LeadVisitorType.CLIENT),
        'spam-client': make_lead(visitor_type=LeadVisitorType.CLIENT, status=LeadStatus.SPAM),
        'handled-other': make_lead(visitor_type=LeadVisitorType.OTHER, status=LeadStatus.HANDLED),
    }

    response = admin_client.get(f'/admin/persistence/lead/?{query}')

    assert response.status_code == 200
    assert set(response.context['cl'].result_list) == {leads[key] for key in expected}


def test_the_lead_page_shows_the_details_and_writes_only_the_status(mount, admin_client):
    mount()
    lead = make_lead()
    url = f'/admin/persistence/lead/{lead.pk}/change/'

    page = admin_client.get(url)
    assert page.status_code == 200
    for detail in (NAME, COMPANY, EMAIL, BODY):
        assert detail in page.content.decode()
    assert f'/admin/persistence/conversation/{lead.conversation_id}/change/' in page.content.decode()

    with CaptureQueriesContext(connection) as queries:
        response = admin_client.post(
            url, {'status': 'handled', 'name': 'Changed', 'email': 'changed@example.org', 'visitor_type': 'other'}
        )

    assert response.status_code == 302
    lead.refresh_from_db()
    assert lead.status == LeadStatus.HANDLED
    assert (lead.name, lead.email, lead.visitor_type) == (NAME, EMAIL, LeadVisitorType.RECRUITER)
    assert _updated_columns(queries.captured_queries) == {'persistence_lead': LEAD_LABELS}


def test_marking_leads_spam_from_the_list_writes_only_the_status(mount, admin_client):
    mount()
    lead = make_lead()

    with CaptureQueriesContext(connection) as queries:
        response = admin_client.post(
            '/admin/persistence/lead/',
            {
                'form-TOTAL_FORMS': '1',
                'form-INITIAL_FORMS': '1',
                'form-MIN_NUM_FORMS': '0',
                'form-MAX_NUM_FORMS': '1000',
                'form-0-id': str(lead.pk),
                'form-0-status': 'spam',
                '_save': 'Save',
            },
        )

    assert response.status_code == 302
    lead.refresh_from_db()
    assert lead.status == LeadStatus.SPAM
    assert _updated_columns(queries.captured_queries) == {'persistence_lead': LEAD_LABELS}


def test_an_unknown_status_is_a_form_error(mount, admin_client):
    mount()
    lead = make_lead()

    response = admin_client.post(f'/admin/persistence/lead/{lead.pk}/change/', {'status': 'archived'})

    assert response.status_code == 200
    assert 'status' in response.context['adminform'].form.errors
    lead.refresh_from_db()
    assert lead.status == LeadStatus.NEW


def test_no_lead_can_be_added_or_deleted(mount, admin_client):
    mount()
    lead = make_lead()

    assert admin_client.get('/admin/persistence/lead/add/').status_code == 403
    assert admin_client.post('/admin/persistence/lead/add/', {'status': 'new'}).status_code == 403
    assert admin_client.get(f'/admin/persistence/lead/{lead.pk}/delete/').status_code == 403
    assert admin_client.post(f'/admin/persistence/lead/{lead.pk}/delete/', {'post': 'yes'}).status_code == 403
    response = admin_client.post(
        '/admin/persistence/lead/', {'action': 'delete_selected', '_selected_action': [str(lead.pk)], 'post': 'yes'}
    )
    assert response.status_code in (200, 302)
    assert Lead.objects.filter(pk=lead.pk).exists()


def test_a_conversation_shows_its_lead_beside_its_messages(mount, admin_client):
    mount()
    lead = make_lead()

    page = admin_client.get(f'/admin/persistence/conversation/{lead.conversation_id}/change/')

    assert page.status_code == 200
    assert f'/admin/persistence/lead/{lead.pk}/change/' in page.content.decode()


# --- Each message's tools and the cost of its turn ---


TOOL_CALLS = [
    {'name': 'get_case_study', 'outcome': 'ok', 'section_ids': ['case-a'], 'arguments': {'slug': 'a'}, 'lead_id': None},
    {'name': 'get_stack', 'outcome': 'invalid', 'section_ids': [], 'arguments': None, 'lead_id': None},
]


def test_a_message_shows_its_tool_calls_their_outcomes_and_its_turns_cost(mount, admin_client):
    mount()
    lead = make_lead()
    calls = [
        *TOOL_CALLS,
        {
            'name': 'create_contact_request',
            'outcome': 'ok',
            'section_ids': [],
            'arguments': None,
            'lead_id': str(lead.pk),
        },
    ]
    message = make_message(lead.conversation, tool_calls=calls, cost_eur=Decimal('0.004321'))

    for url in (
        f'/admin/persistence/message/{message.pk}/change/',
        f'/admin/persistence/conversation/{lead.conversation_id}/change/',
        '/admin/persistence/message/',
    ):
        content = admin_client.get(url).content.decode()
        assert 'get_case_study: ok' in content, url
        assert 'get_stack: invalid' in content, url
        assert 'create_contact_request: ok' in content, url
        assert f'/admin/persistence/lead/{lead.pk}/change/' in content, url
        assert '0.004321 EUR' in content, url
        assert 'of the turn&#x27;s model calls' in content.replace('’', '&#x27;'), url


def test_a_message_without_tool_calls_or_cost_shows_a_dash(mount, admin_client):
    mount()
    message = make_message(Conversation.objects.create(), tool_calls=None, cost_eur=None, reason='disabled')

    response = admin_client.get(f'/admin/persistence/message/{message.pk}/change/')

    assert response.status_code == 200
    model_admin = site._registry[type(message)]
    assert model_admin.tools(message) == '-'
    assert model_admin.model_cost(message) == '-'


# --- The locks (FR53, AD-36) ---


def _admin_urls():
    """Every route the admin mounts, as a concrete URL, with an existing object for those that take one."""
    conversation = Conversation.objects.create()
    message = make_message(conversation)
    lead = make_lead(conversation)
    objects = {'conversation': conversation.pk, 'message': message.pk, 'lead': lead.pk}
    (admin_pattern,) = [p for p in get_resolver().url_patterns if str(p.pattern) == 'admin/']

    urls = []

    def walk(patterns, prefix, model):
        for pattern in patterns:
            route = str(pattern.pattern)
            if isinstance(pattern, URLResolver):
                inner_model = model
                for name in objects:
                    if route == f'persistence/{name}/':
                        inner_model = name
                walk(pattern.url_patterns, prefix + route, inner_model)
                continue
            assert isinstance(pattern, URLPattern)
            urls.append((pattern.name, prefix + route, model))

    walk(admin_pattern.url_patterns, '/admin/', None)
    concrete = []
    for name, route, model in urls:
        if route.startswith('/admin/^') or '(?P<' in route:
            # A regex route: the app index and the catch-all
            if 'app_label' in route:
                for app in ('persistence', 'auth'):
                    concrete.append((name, f'/admin/{app}/'))
            else:
                concrete.append((name, '/admin/no-such-page/'))
            continue
        url = route.replace('<path:object_id>', str(objects.get(model, '1')))
        url = url.replace('<int:content_type_id>', '1').replace('<path:object_id>', '1')
        url = re.sub(r'<[^>]+>', '1', url)
        concrete.append((name, url))
    return concrete


def test_every_admin_url_sends_an_anonymous_request_to_the_login_page(mount, client):
    mount(debug=False, admin_enabled=True)
    urls = _admin_urls()
    names = {name for name, _ in urls}
    # The walk found the routes this story adds and those it guards
    assert {'persistence_lead_changelist', 'persistence_lead_change', 'persistence_message_change', 'index'} <= names

    for name, url in urls:
        response = client.get(url)
        if name == 'login':
            assert response.status_code == 200, url
            continue
        if name == 'logout':
            # The admin sends a visitor who is not signed in from its logout to its index, which sends them on to the
            # login page
            assert (response.status_code, response['Location']) == (302, '/admin/'), url
            continue
        assert response.status_code == 302, (name, url, response.status_code)
        assert response['Location'].startswith('/admin/login/?next='), (name, url, response['Location'])
        assert NAME not in response.content.decode()


def test_a_non_staff_user_is_refused(mount, client, django_user_model):
    mount(debug=False, admin_enabled=True)
    lead = make_lead()
    password = 'not-a-real-password-' + uuid.uuid4().hex
    django_user_model.objects.create_user(username='visitor', password=password, is_staff=False)

    # The login page refuses the account
    response = client.post('/admin/login/', {'username': 'visitor', 'password': password})
    assert response.status_code == 200
    assert response.context['form'].errors
    assert '_auth_user_id' not in client.session

    # And a session from elsewhere still opens nothing
    client.force_login(django_user_model.objects.get(username='visitor'))
    for url in ('/admin/', '/admin/persistence/lead/', f'/admin/persistence/lead/{lead.pk}/change/'):
        response = client.get(url)
        assert response.status_code == 302, url
        assert response['Location'].startswith('/admin/login/?next='), url
        assert NAME not in response.content.decode()


@pytest.mark.parametrize(
    'path', ['/admin/persistence/lead/', '/admin/persistence/lead/{pk}/change/', '/admin/login/', '/static/admin/']
)
def test_a_public_host_gets_404_even_signed_in(mount, admin_client, path):
    mount(debug=False, admin_enabled=True)
    lead = make_lead()

    response = admin_client.get(path.format(pk=lead.pk), HTTP_HOST=PUBLIC_HOST)

    assert response.status_code == 404
    assert NAME not in response.content.decode()


def test_with_debug_and_the_flag_off_the_lead_routes_do_not_exist(mount, admin_client):
    mount(debug=False, admin_enabled=False)
    lead = make_lead()

    for path in ('/admin/persistence/lead/', f'/admin/persistence/lead/{lead.pk}/change/'):
        assert admin_client.get(path).status_code == 404
    assert not [p for p in get_resolver().url_patterns if str(p.pattern) == 'admin/']


def test_no_migration_creates_a_user():
    # The test database is built by running every migration: none of them left a user behind
    assert get_user_model().objects.count() == 0
    migrations = sorted((ROOT / 'assistant').glob('**/migrations/*.py'))
    assert migrations
    for path in migrations:
        source = path.read_text(encoding='utf-8')
        for marker in ('create_user', 'create_superuser', 'get_user_model', 'AUTH_USER_MODEL', "'auth', 'User'"):
            assert marker not in source, (path, marker)


def test_no_fixture_creates_a_user():
    tracked = [
        path
        for path in ROOT.rglob('*')
        if path.is_file()
        and not {'venv', '.venv', '.git', 'node_modules', '__pycache__'} & set(path.relative_to(ROOT).parts)
        and (path.suffix in {'.json', '.yaml', '.yml', '.xml'})
    ]
    assert not [path for path in tracked if 'fixtures' in path.relative_to(ROOT).parts]
    for path in tracked:
        try:
            text = path.read_text(encoding='utf-8')
        except UnicodeDecodeError:
            continue
        assert '"auth.user"' not in text.lower() and 'model: auth.user' not in text.lower(), path
