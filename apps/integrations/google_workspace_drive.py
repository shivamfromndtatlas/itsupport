"""
Drive sharing audit: find what is shared with whom across the company's Drive, and remove
sharing entries on request.

A scan reads, for every connected domain:

* each active user's owned My Drive files, signing in as that user (an admin has no access
  to other people's My Drive, and there is no admin override for it);
* every shared drive: its members (read as the admin with ``useDomainAdminAccess``) and the
  items inside it that are shared beyond the members (listed as one internal member, because
  listing a shared drive's contents has no admin override).

Only entries other than the owner's are kept. Removing one is a single permission delete,
made as the owner for My Drive items and as the admin for shared drive items.
"""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta

from django.db import close_old_connections, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .google_workspace import DRIVE_SCOPES, GoogleWorkspaceError

logger = logging.getLogger(__name__)

SCAN_WORKERS = 8
MAX_SCAN_ERRORS = 200
# A scan that has said "running" this long died with its process (server restart).
STALE_SCAN_AFTER = timedelta(hours=6)
FOLDER_MIME = 'application/vnd.google-apps.folder'
SHARED_DRIVE_MEMBER_ROLES = ('organizer', 'fileOrganizer', 'writer', 'commenter', 'reader')


def classify(permission, internal_domains):
    """``internal`` / ``external`` / ``anyone`` for one Drive permission."""
    kind = permission.get('type') or ''
    if kind == 'anyone':
        return 'anyone'
    if kind == 'domain':
        domain = (permission.get('domain') or '').lower()
    else:
        email = (permission.get('emailAddress') or '').lower()
        domain = email.rsplit('@', 1)[1] if '@' in email else ''
    return 'internal' if domain and domain in internal_domains else 'external'


def _inheritance(permission):
    """
    ``(inherited, inherited_from)``. An entry counts as inherited only when every detail says so:
    one granted directly on the item can also arrive from a parent folder, and the direct grant
    is the one a delete removes. Items with no details (older My Drive behaviour) are direct.
    """
    details = permission.get('permissionDetails') or []
    if not details or not all(detail.get('inherited') for detail in details):
        return False, ''
    return True, next((d.get('inheritedFrom') for d in details if d.get('inheritedFrom')), '')


def normalize_share(item, permission, internal_domains, **extra):
    """One DriveShare field dict for a non-owner permission on ``item``; None for the owner's own entry."""
    if permission.get('role') == 'owner' or not permission.get('id'):
        return None
    inherited, inherited_from = _inheritance(permission)
    email = (permission.get('emailAddress') or '').lower()
    domain = (permission.get('domain') or (email.rsplit('@', 1)[1] if '@' in email else '')).lower()
    return {
        'file_id': item.get('id') or '',
        'file_name': (item.get('name') or '')[:500],
        'mime_type': (item.get('mimeType') or '')[:200],
        'web_view_link': (item.get('webViewLink') or '')[:1000],
        'modified_at': parse_datetime(item['modifiedTime']) if item.get('modifiedTime') else None,
        'permission_id': permission['id'],
        'permission_type': permission.get('type') or '',
        'role': permission.get('role') or '',
        'email': email,
        'domain': domain,
        'display_name': (permission.get('displayName') or '')[:300],
        'audience': classify(permission, internal_domains),
        'discoverable': bool(permission.get('allowFileDiscovery')),
        'inherited': inherited,
        'inherited_from': inherited_from or '',
        **extra,
    }


def scan_user(client, email, internal_domains):
    """Shares on everything ``email`` owns in My Drive."""
    rows = []
    for item in client.for_user(email).drive_owned_files():
        for permission in item.get('permissions') or []:
            row = normalize_share(item, permission, internal_domains, owner_email=email)
            if row:
                rows.append(row)
    return rows


def _shared_drive_member(members, user_emails):
    """An active internal user who is a direct member of the drive, to list its contents as."""
    for member in members:
        email = (member.get('emailAddress') or '').lower()
        if member.get('type') == 'user' and member.get('role') in SHARED_DRIVE_MEMBER_ROLES and email in user_emails:
            return email
    return ''


def scan_shared_drive(client, drive, internal_domains, user_emails):
    """``(rows, warning)``: members of the drive plus items inside it shared beyond the members."""
    drive_id, drive_name = drive['id'], drive.get('name') or drive['id']
    extra = {'shared_drive_id': drive_id, 'shared_drive_name': drive_name[:500]}
    members = client.drive_permissions(drive_id)
    drive_item = {
        'id': drive_id, 'name': drive_name, 'mimeType': FOLDER_MIME,
        'webViewLink': f'https://drive.google.com/drive/folders/{drive_id}',
    }
    rows = [
        row for row in (
            normalize_share(drive_item, member, internal_domains, is_shared_drive_member=True, **extra)
            for member in members
        ) if row
    ]

    member = _shared_drive_member(members, user_emails)
    if not member:
        return rows, 'No active user in a connected domain is a direct member, so files shared individually inside it were not checked.'
    for item in client.for_user(member).drive_shared_drive_files(drive_id):
        for permission in client.drive_permissions(item['id']):
            row = normalize_share(item, permission, internal_domains, **extra)
            # Drive membership shows up on every item as an inherited entry; it's already listed once.
            if row and not row['inherited']:
                rows.append(row)
    return rows, ''


def active_scan():
    """The scan in progress, if any. A long-silent one is marked failed so a new one can start."""
    from .models import DriveSharingScan

    scan = DriveSharingScan.objects.filter(status='running').first()
    if scan and timezone.now() - scan.started_at > STALE_SCAN_AFTER:
        scan.status = 'failed'
        scan.finished_at = timezone.now()
        scan.message = 'The scan stopped without finishing (the server was probably restarted).'
        scan.save(update_fields=['status', 'finished_at', 'message'])
        return None
    return scan


def start_scan(user=None, background=True):
    """
    Create a scan and run it, in a background thread by default (a full scan can take many
    minutes). Returns ``(scan, created)``; ``created`` is False when one was already running.
    """
    from .models import DriveSharingScan

    with transaction.atomic():
        running = active_scan()
        if running:
            return running, False
        scan = DriveSharingScan.objects.create(started_by=user)
    if background:
        threading.Thread(target=_run_in_thread, args=(scan.pk,), name=f'drive-scan-{scan.pk}', daemon=True).start()
    else:
        run_scan(scan.pk)
        scan.refresh_from_db()
    return scan, True


def _run_in_thread(scan_id):
    close_old_connections()
    try:
        run_scan(scan_id)
    finally:
        close_old_connections()


def run_scan(scan_id):
    from .models import DriveShare, DriveSharingScan, GoogleWorkspaceConnection
    from .views_google_workspace import get_google_workspace_client

    scan = DriveSharingScan.objects.get(pk=scan_id)
    errors = []

    def note_error(target, error):
        logger.warning('Drive sharing scan %s: %s: %s', scan_id, target, error)
        if len(errors) < MAX_SCAN_ERRORS:
            errors.append({'target': target, 'error': str(error)})

    try:
        connections = list(GoogleWorkspaceConnection.objects.filter(is_active=True).exclude(service_account_json=''))
        if not connections:
            raise GoogleWorkspaceError('No Google Workspace domain is connected.')
        internal_domains = {c.domain.lower() for c in connections}
        rows_by_connection = []
        seen_drives = set()
        usable = 0

        for connection in connections:
            client = get_google_workspace_client(connection)
            try:
                # Fail fast, with Google's delegation message, before signing in as every user.
                client._token(DRIVE_SCOPES)
                users = [
                    u['primaryEmail'].lower()
                    for u in client.list_users(connection.domain)
                    if u.get('primaryEmail') and not u.get('suspended') and not u.get('archived')
                ]
            except GoogleWorkspaceError as exc:
                note_error(connection.domain, exc)
                continue
            usable += 1
            scan.users_total += len(users)
            scan.save(update_fields=['users_total'])

            rows = []
            already_found = sum(len(r) for _, r in rows_by_connection)
            with ThreadPoolExecutor(max_workers=SCAN_WORKERS) as pool:
                futures = {pool.submit(scan_user, client, email, internal_domains): email for email in users}
                for done, future in enumerate(as_completed(futures), start=1):
                    try:
                        rows.extend(future.result())
                    except GoogleWorkspaceError as exc:
                        note_error(futures[future], exc)
                    if done % 10 == 0 or done == len(futures):
                        # Progress for the page to poll; the row itself is saved at the end.
                        DriveSharingScan.objects.filter(pk=scan.pk).update(
                            users_scanned=scan.users_scanned + done, shares_found=already_found + len(rows)
                        )
            scan.users_scanned += len(users)

            try:
                drives = [d for d in client.drive_shared_drives() if d.get('id') not in seen_drives]
            except GoogleWorkspaceError as exc:
                note_error(f'{connection.domain} shared drives', exc)
                drives = []
            user_set = set(users)
            for drive in drives:
                seen_drives.add(drive['id'])
                try:
                    drive_rows, warning = scan_shared_drive(client, drive, internal_domains, user_set)
                    rows.extend(drive_rows)
                    if warning:
                        note_error(f'Shared drive: {drive.get("name") or drive["id"]}', warning)
                except GoogleWorkspaceError as exc:
                    note_error(f'Shared drive: {drive.get("name") or drive["id"]}', exc)
                scan.shared_drives_scanned += 1
            rows_by_connection.append((connection, rows))

        if not usable:
            raise GoogleWorkspaceError(errors[0]['error'] if errors else 'No domain could be scanned.')

        with transaction.atomic():
            DriveShare.objects.bulk_create(
                [DriveShare(scan=scan, connection=connection, **row) for connection, rows in rows_by_connection for row in rows],
                batch_size=1000,
            )
            # Only the newest completed scan's shares are shown; older rows are dead weight.
            DriveShare.objects.exclude(scan=scan).delete()
            scan.status = 'completed'
            scan.shares_found = sum(len(rows) for _, rows in rows_by_connection)
            scan.message = ''
    except GoogleWorkspaceError as exc:
        scan.status = 'failed'
        scan.message = str(exc)
    except Exception as exc:  # keep the row honest whatever went wrong
        logger.exception('Drive sharing scan %s crashed', scan_id)
        scan.status = 'failed'
        scan.message = f'The scan stopped unexpectedly: {exc}'
    scan.errors = errors
    scan.finished_at = timezone.now()
    scan.save()
    return scan


def revoke_share(share, user):
    """
    Remove one sharing entry from Google and record the attempt. Returns ``(ok, message)``.
    A 404 counts as success: the entry is already gone (removed in Drive, or the file deleted).
    """
    from .models import DriveShareRevocation
    from .views_google_workspace import get_google_workspace_client

    if share.revoked_at:
        return True, 'Already removed.'
    if share.inherited:
        return False, (
            'This access comes from a parent folder or the shared drive, so it has to be removed there. '
            'Find the parent folder in the list and remove it from that row.'
        )
    if share.role == 'owner':
        return False, "The owner's access can't be removed."

    ok, message = True, 'Removed.'
    try:
        client = get_google_workspace_client(share.connection)
        if share.shared_drive_id:
            client.drive_delete_permission(share.file_id, share.permission_id, domain_admin=True)
        else:
            client.for_user(share.owner_email).drive_delete_permission(share.file_id, share.permission_id)
    except GoogleWorkspaceError as exc:
        if exc.status_code == 404:
            message = 'Already removed in Google Drive.'
        else:
            ok, message = False, str(exc)

    if share.permission_type == 'anyone':
        shared_with = 'Anyone with the link'
    elif share.permission_type == 'domain':
        shared_with = f'Everyone at {share.domain}'
    else:
        shared_with = share.email or share.display_name
    DriveShareRevocation.objects.create(
        connection=share.connection,
        file_id=share.file_id,
        file_name=share.file_name,
        owner_email=share.owner_email,
        shared_drive_name=share.shared_drive_name,
        permission_id=share.permission_id,
        permission_type=share.permission_type,
        role=share.role,
        shared_with=shared_with,
        audience=share.audience,
        succeeded=ok,
        message=message,
        revoked_by=user,
    )
    if ok:
        share.revoked_at = timezone.now()
        share.revoked_by = user
        share.save(update_fields=['revoked_at', 'revoked_by'])
    return ok, message
