import json
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlparse

from django.urls import reverse
from rest_framework.test import APITestCase

from apps.users.models import User

from .google_workspace import DRIVE_SCOPES, GoogleWorkspaceClient, GoogleWorkspaceError
from .google_workspace_drive import classify, normalize_share, revoke_share, run_scan, start_scan
from .models import DriveShare, DriveShareRevocation, DriveSharingScan, GoogleWorkspaceConnection
from .tests_google_workspace import KEY_INFO, http_error

INTERNAL = {'ndtatlas.com'}
GET_CLIENT = 'apps.integrations.views_google_workspace.get_google_workspace_client'


def perm(pid, kind='user', role='reader', email='', domain='', inherited=None, **extra):
    data = {'id': pid, 'type': kind, 'role': role}
    if email:
        data['emailAddress'] = email
    if domain:
        data['domain'] = domain
    if inherited is not None:
        data['permissionDetails'] = [{'inherited': inherited, 'inheritedFrom': 'folder1' if inherited else None}]
    data.update(extra)
    return data


OWNER = perm('o', role='owner', email='asha@ndtatlas.com')


class FakeClient:
    """Stands in for GoogleWorkspaceClient: per-user My Drive files, shared drives, deletes."""

    def __init__(self, files=None, drives=(), drive_members=None, drive_files=None, item_perms=None,
                 failing_users=(), token_error=None, delete_error=None):
        self.files = files or {}
        self.drives = list(drives)
        self.drive_members = drive_members or {}
        self.drive_files = drive_files or {}
        self.item_perms = item_perms or {}
        self.failing_users = set(failing_users)
        self.token_error = token_error
        self.delete_error = delete_error
        self.user = 'admin@ndtatlas.com'
        self.deleted = []  # (acting user, file id, permission id, domain_admin)
        self.root = self

    def for_user(self, email):
        clone = FakeClient.__new__(FakeClient)
        clone.__dict__.update(self.__dict__)
        clone.user = email
        return clone

    def _token(self, scopes):
        if self.token_error:
            raise self.token_error
        return 'tok'

    def list_users(self, domain):
        return [{'primaryEmail': email} for email in self.files] + [{'primaryEmail': 'gone@ndtatlas.com', 'suspended': True}]

    def drive_owned_files(self):
        if self.user in self.failing_users:
            raise GoogleWorkspaceError('Drive is off for this user')
        return self.files.get(self.user, [])

    def drive_shared_drives(self):
        return self.drives

    def drive_permissions(self, file_id, domain_admin=True):
        return self.drive_members.get(file_id) or self.item_perms.get(file_id, [])

    def drive_shared_drive_files(self, drive_id):
        return self.drive_files.get(drive_id, [])

    def drive_delete_permission(self, file_id, permission_id, domain_admin=False):
        if self.delete_error:
            raise self.delete_error
        self.root.deleted.append((self.user, file_id, permission_id, domain_admin))


class ClassificationTests(APITestCase):
    def test_audiences(self):
        self.assertEqual(classify(perm('1', 'anyone'), INTERNAL), 'anyone')
        self.assertEqual(classify(perm('1', email='Ravi@NDTatlas.com'), INTERNAL), 'internal')
        self.assertEqual(classify(perm('1', email='x@gmail.com'), INTERNAL), 'external')
        self.assertEqual(classify(perm('1', 'group', email='team@partner.com'), INTERNAL), 'external')
        self.assertEqual(classify(perm('1', 'domain', domain='ndtatlas.com'), INTERNAL), 'internal')
        self.assertEqual(classify(perm('1', 'domain', domain='partner.com'), INTERNAL), 'external')

    def test_owner_entry_is_never_a_share(self):
        self.assertIsNone(normalize_share({'id': 'f'}, OWNER, INTERNAL))

    def test_inheritance_needs_every_detail_to_be_inherited(self):
        item = {'id': 'f', 'name': 'Doc'}
        self.assertTrue(normalize_share(item, perm('1', email='a@x.com', inherited=True), INTERNAL)['inherited'])
        both = perm('1', email='a@x.com', permissionDetails=[{'inherited': True}, {'inherited': False}])
        self.assertFalse(normalize_share(item, both, INTERNAL)['inherited'])
        self.assertFalse(normalize_share(item, perm('1', email='a@x.com'), INTERNAL)['inherited'])


class ClientRequestTests(APITestCase):
    def setUp(self):
        self.gw = GoogleWorkspaceClient(KEY_INFO, 'admin@ndtatlas.com')
        self.gw._tokens[DRIVE_SCOPES] = ('tok', 10 ** 12)

    def opener_returning(self, body):
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value = body.encode()
        return opener

    def test_delete_permission_on_shared_drive_uses_domain_admin_access(self):
        opener = self.opener_returning('')
        with patch.object(GoogleWorkspaceClient, '_opener', return_value=opener):
            self.gw.drive_delete_permission('file/1', 'perm1', domain_admin=True)
        request = opener.open.call_args[0][0]
        url = urlparse(request.full_url)
        self.assertEqual(request.get_method(), 'DELETE')
        self.assertEqual(url.path, '/drive/v3/files/file%2F1/permissions/perm1')
        self.assertEqual(parse_qs(url.query), {'supportsAllDrives': ['true'], 'useDomainAdminAccess': ['true']})

    def test_owned_files_query_and_pagination(self):
        opener = MagicMock()
        pages = [json.dumps({'files': [{'id': 'a'}], 'nextPageToken': 'p2'}), json.dumps({'files': [{'id': 'b'}]})]
        opener.open.return_value.__enter__.return_value.read.side_effect = [p.encode() for p in pages]
        with patch.object(GoogleWorkspaceClient, '_opener', return_value=opener):
            files = self.gw.drive_owned_files()
        self.assertEqual([f['id'] for f in files], ['a', 'b'])
        query = parse_qs(urlparse(opener.open.call_args_list[0][0][0].full_url).query)
        self.assertEqual(query['q'], ["'me' in owners and trashed = false"])
        self.assertIn('permissions(', query['fields'][0])

    def test_drive_errors_carry_status_and_reason(self):
        opener = MagicMock()
        opener.open.side_effect = http_error(403, {'error': {'message': 'nope', 'errors': [{'reason': 'insufficientFilePermissions'}]}})
        with patch.object(GoogleWorkspaceClient, '_opener', return_value=opener):
            with self.assertRaises(GoogleWorkspaceError) as ctx:
                self.gw.drive_delete_permission('f', 'p')
        self.assertEqual((ctx.exception.status_code, ctx.exception.reason), (403, 'insufficientFilePermissions'))
        self.assertIn('Google Drive refused', str(ctx.exception))

    def test_for_user_impersonates_that_user(self):
        other = self.gw.for_user('ravi@ndtatlas.com')
        self.assertEqual((other.admin_email, other.acting_as_user), ('ravi@ndtatlas.com', True))
        self.assertIs(other.service_account_info, self.gw.service_account_info)


class ScanTests(APITestCase):
    def setUp(self):
        self.connection = GoogleWorkspaceConnection.objects.create(
            domain='ndtatlas.com', admin_email='admin@ndtatlas.com', service_account_json=json.dumps(KEY_INFO)
        )

    def run_with(self, fake):
        scan = DriveSharingScan.objects.create()
        with patch(GET_CLIENT, return_value=fake):
            return run_scan(scan.pk)

    def test_scan_collects_my_drive_and_shared_drive_shares(self):
        fake = FakeClient(
            files={
                'asha@ndtatlas.com': [
                    {'id': 'f1', 'name': 'Budget', 'permissions': [OWNER, perm('p1', email='x@gmail.com', role='writer'), perm('p2', 'anyone')]},
                    {'id': 'f2', 'name': 'Private', 'permissions': [OWNER]},
                ],
                'ravi@ndtatlas.com': [],
            },
            drives=[{'id': 'd1', 'name': 'Finance'}],
            drive_members={'d1': [perm('m1', email='ravi@ndtatlas.com', role='organizer'), perm('m2', email='aud@kpmg.com')]},
            drive_files={'d1': [{'id': 'sf1', 'name': 'Ledger'}]},
            item_perms={'sf1': [perm('i1', email='ravi@ndtatlas.com', role='organizer', inherited=True), perm('i2', email='cfo@vendor.com')]},
        )
        scan = self.run_with(fake)

        self.assertEqual(scan.status, 'completed', scan.message)
        self.assertEqual((scan.users_total, scan.users_scanned, scan.shared_drives_scanned), (2, 2, 1))
        shares = {s.permission_id: s for s in DriveShare.objects.all()}
        self.assertEqual(sorted(shares), ['i2', 'm1', 'm2', 'p1', 'p2'])
        self.assertEqual(scan.shares_found, 5)
        self.assertEqual((shares['p1'].owner_email, shares['p1'].audience, shares['p1'].role), ('asha@ndtatlas.com', 'external', 'writer'))
        self.assertEqual(shares['p2'].audience, 'anyone')
        self.assertTrue(shares['m1'].is_shared_drive_member)
        self.assertEqual((shares['i2'].shared_drive_name, shares['i2'].owner_email), ('Finance', ''))

    def test_one_users_failure_is_recorded_without_failing_the_scan(self):
        fake = FakeClient(
            files={'asha@ndtatlas.com': [{'id': 'f1', 'permissions': [perm('p1', 'anyone')]}], 'bad@ndtatlas.com': []},
            failing_users={'bad@ndtatlas.com'},
        )
        scan = self.run_with(fake)
        self.assertEqual(scan.status, 'completed')
        self.assertEqual(scan.errors, [{'target': 'bad@ndtatlas.com', 'error': 'Drive is off for this user'}])
        self.assertEqual(DriveShare.objects.count(), 1)

    def test_missing_delegation_fails_the_scan_and_keeps_previous_results(self):
        old = DriveSharingScan.objects.create(status='completed')
        DriveShare.objects.create(scan=old, connection=self.connection, file_id='f', permission_id='p', permission_type='anyone', role='reader', audience='anyone')
        scan = self.run_with(FakeClient(token_error=GoogleWorkspaceError('Google refused the delegation.')))
        self.assertEqual((scan.status, scan.message), ('failed', 'Google refused the delegation.'))
        self.assertEqual(DriveShare.objects.filter(scan=old).count(), 1)

    def test_new_scan_replaces_previous_shares(self):
        old = DriveSharingScan.objects.create(status='completed')
        DriveShare.objects.create(scan=old, connection=self.connection, file_id='f', permission_id='p', permission_type='anyone', role='reader', audience='anyone')
        scan = self.run_with(FakeClient(files={'asha@ndtatlas.com': []}))
        self.assertEqual(scan.status, 'completed')
        self.assertFalse(DriveShare.objects.filter(scan=old).exists())

    def test_shared_drive_without_internal_member_is_reported(self):
        fake = FakeClient(
            files={'asha@ndtatlas.com': []},
            drives=[{'id': 'd1', 'name': 'Orphan'}],
            drive_members={'d1': [perm('m1', 'group', email='all@ndtatlas.com', role='organizer')]},
        )
        scan = self.run_with(fake)
        self.assertEqual(scan.status, 'completed')
        self.assertEqual(scan.errors[0]['target'], 'Shared drive: Orphan')

    def test_only_one_scan_runs_at_a_time(self):
        running = DriveSharingScan.objects.create()
        scan, created = start_scan(background=False)
        self.assertEqual((scan.pk, created), (running.pk, False))


class RevokeTests(APITestCase):
    def setUp(self):
        self.connection = GoogleWorkspaceConnection.objects.create(
            domain='ndtatlas.com', admin_email='admin@ndtatlas.com', service_account_json=json.dumps(KEY_INFO)
        )
        self.scan = DriveSharingScan.objects.create(status='completed')
        self.admin = User.objects.create_user(email='boss@example.com', password='pw', full_name='Boss', role='super_admin')
        self.it = User.objects.create_user(email='it@example.com', password='pw', full_name='IT', role='it_specialist')

    def share(self, **fields):
        base = dict(
            scan=self.scan, connection=self.connection, file_id='f1', file_name='Budget', owner_email='asha@ndtatlas.com',
            permission_id='p1', permission_type='user', role='writer', email='x@gmail.com', audience='external',
        )
        base.update(fields)
        return DriveShare.objects.create(**base)

    def test_my_drive_share_is_removed_as_the_owner_and_logged(self):
        share, fake = self.share(), FakeClient()
        with patch(GET_CLIENT, return_value=fake):
            ok, _ = revoke_share(share, self.admin)
        self.assertTrue(ok)
        self.assertEqual(fake.deleted, [('asha@ndtatlas.com', 'f1', 'p1', False)])
        share.refresh_from_db()
        self.assertIsNotNone(share.revoked_at)
        log = DriveShareRevocation.objects.get()
        self.assertEqual((log.succeeded, log.shared_with, log.revoked_by), (True, 'x@gmail.com', self.admin))

    def test_shared_drive_share_is_removed_as_admin(self):
        share, fake = self.share(owner_email='', shared_drive_id='d1', shared_drive_name='Finance'), FakeClient()
        with patch(GET_CLIENT, return_value=fake):
            self.assertTrue(revoke_share(share, self.admin)[0])
        self.assertEqual(fake.deleted, [('admin@ndtatlas.com', 'f1', 'p1', True)])

    def test_already_gone_counts_as_removed(self):
        share = self.share()
        with patch(GET_CLIENT, return_value=FakeClient(delete_error=GoogleWorkspaceError('gone', status_code=404))):
            ok, message = revoke_share(share, self.admin)
        self.assertEqual((ok, message), (True, 'Already removed in Google Drive.'))

    def test_google_refusal_is_logged_and_share_kept(self):
        share = self.share()
        with patch(GET_CLIENT, return_value=FakeClient(delete_error=GoogleWorkspaceError('refused', status_code=403))):
            ok, message = revoke_share(share, self.admin)
        self.assertEqual((ok, message), (False, 'refused'))
        share.refresh_from_db()
        self.assertIsNone(share.revoked_at)
        self.assertFalse(DriveShareRevocation.objects.get().succeeded)

    def test_inherited_share_is_refused_without_calling_google(self):
        share, fake = self.share(inherited=True), FakeClient()
        with patch(GET_CLIENT, return_value=fake):
            ok, _ = revoke_share(share, self.admin)
        self.assertFalse(ok)
        self.assertEqual(fake.deleted, [])

    def test_revoke_endpoint_is_super_admin_only(self):
        share = self.share()
        self.client.force_authenticate(self.it)
        response = self.client.post(reverse('google-drive-sharing-revoke'), {'share_ids': [share.pk]}, format='json')
        self.assertEqual(response.status_code, 403)

    def test_revoke_endpoint_reports_each_result(self):
        share = self.share()
        self.client.force_authenticate(self.admin)
        with patch(GET_CLIENT, return_value=FakeClient()):
            response = self.client.post(reverse('google-drive-sharing-revoke'), {'share_ids': [share.pk, 999999]}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual((response.data['removed'], response.data['failed']), (1, 1))

    def test_revoke_endpoint_validates_input(self):
        self.client.force_authenticate(self.admin)
        url = reverse('google-drive-sharing-revoke')
        self.assertEqual(self.client.post(url, {}, format='json').status_code, 400)
        self.assertEqual(self.client.post(url, {'share_ids': list(range(1, 60))}, format='json').status_code, 400)


class SharesEndpointTests(APITestCase):
    def setUp(self):
        self.connection = GoogleWorkspaceConnection.objects.create(
            domain='ndtatlas.com', admin_email='admin@ndtatlas.com', service_account_json=json.dumps(KEY_INFO)
        )
        self.scan = DriveSharingScan.objects.create(status='completed')
        common = dict(scan=self.scan, connection=self.connection, role='reader', permission_type='user')
        DriveShare.objects.create(file_id='f1', file_name='Budget', permission_id='a', email='x@gmail.com', audience='external', **common)
        DriveShare.objects.create(file_id='f1', file_name='Budget', permission_id='b', audience='anyone', **{**common, 'permission_type': 'anyone'})
        DriveShare.objects.create(file_id='f2', file_name='Plan', permission_id='c', email='r@ndtatlas.com', audience='internal', **common)
        DriveShare.objects.create(file_id='f3', file_name='Child', permission_id='d', email='y@gmail.com', audience='external', inherited=True, **common)
        self.client.force_authenticate(User.objects.create_user(email='it@example.com', password='pw', full_name='IT', role='it_specialist'))

    def test_summary_and_default_hides_inherited(self):
        data = self.client.get(reverse('google-drive-sharing-shares')).data
        self.assertEqual(data['total'], 3)
        self.assertEqual(
            {k: data['summary'][k] for k in ('total', 'external', 'anyone', 'internal', 'files', 'external_files')},
            {'total': 3, 'external': 1, 'anyone': 1, 'internal': 1, 'files': 2, 'external_files': 1},
        )

    def test_filters(self):
        url = reverse('google-drive-sharing-shares')
        self.assertEqual(self.client.get(url, {'audience': 'outside'}).data['total'], 2)
        self.assertEqual(self.client.get(url, {'search': 'plan'}).data['total'], 1)
        self.assertEqual(self.client.get(url, {'include_inherited': '1'}).data['total'], 4)

    def test_status_reports_scope_and_revoke_rights(self):
        data = self.client.get(reverse('google-drive-sharing-scan-status')).data
        self.assertEqual(data['required_scope'], 'https://www.googleapis.com/auth/drive')
        self.assertFalse(data['can_revoke'])

    def test_scan_endpoint_starts_one_scan(self):
        with patch('apps.integrations.google_workspace_drive.threading.Thread') as thread:
            response = self.client.post(reverse('google-drive-sharing-scan'))
            second = self.client.post(reverse('google-drive-sharing-scan'))
        self.assertEqual((response.status_code, second.status_code), (202, 409))
        thread.return_value.start.assert_called_once()

    def test_employees_are_refused(self):
        self.client.force_authenticate(User.objects.create_user(email='e@example.com', password='pw', full_name='E', role='employee'))
        self.assertEqual(self.client.get(reverse('google-drive-sharing-shares')).status_code, 403)
