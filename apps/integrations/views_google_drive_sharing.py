from django.db.models import Count, Q
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.viewsets import ViewSet

from apps.users.permissions import IsITSpecialistOrSuperAdmin

from .google_workspace import DRIVE_SCOPES
from .google_workspace_drive import active_scan, revoke_share, start_scan
from .models import DriveShare, DriveShareRevocation, DriveSharingScan, GoogleWorkspaceConnection

MAX_ROWS = 5000
# Each removal is one Google call made inline, so a request is kept short; the page sends batches.
MAX_REVOKE_PER_REQUEST = 50


def _truthy(value):
    return str(value).lower() in ('1', 'true', 'yes')


def _can_revoke(user):
    # Removing access changes other people's files, so it is limited to super admins.
    return getattr(user, 'role', '') == 'super_admin'


def serialize_scan(scan):
    if not scan:
        return None
    return {
        'id': scan.pk,
        'status': scan.status,
        'started_at': scan.started_at,
        'finished_at': scan.finished_at,
        'started_by': (scan.started_by.full_name or scan.started_by.email) if scan.started_by else '',
        'users_total': scan.users_total,
        'users_scanned': scan.users_scanned,
        'shared_drives_scanned': scan.shared_drives_scanned,
        'shares_found': scan.shares_found,
        'errors': scan.errors,
        'message': scan.message,
    }


def serialize_share(share):
    return {
        'id': share.pk,
        'file_id': share.file_id,
        'file_name': share.file_name,
        'mime_type': share.mime_type,
        'web_view_link': share.web_view_link,
        'modified_at': share.modified_at,
        'owner_email': share.owner_email,
        'shared_drive_name': share.shared_drive_name,
        'is_shared_drive_member': share.is_shared_drive_member,
        'permission_type': share.permission_type,
        'role': share.role,
        'email': share.email,
        'domain': share.domain,
        'display_name': share.display_name,
        'audience': share.audience,
        'discoverable': share.discoverable,
        'inherited': share.inherited,
        'revoked_at': share.revoked_at,
    }


class GoogleDriveSharingViewSet(ViewSet):
    """
    Company-wide Drive sharing: what is shared with whom (from the latest scan), scans, and
    removal of individual sharing entries. Listing and scanning are open to IT; removal is
    super-admin only and every attempt is kept in DriveShareRevocation.
    """

    permission_classes = [IsITSpecialistOrSuperAdmin]

    @staticmethod
    def _latest_completed():
        return DriveSharingScan.objects.filter(status='completed').select_related('started_by').first()

    @action(detail=False, methods=['get'], url_path='status')
    def scan_status(self, request):
        latest = DriveSharingScan.objects.select_related('started_by').first()
        return Response({
            'running': serialize_scan(active_scan()),
            'latest': serialize_scan(latest),
            'latest_completed': serialize_scan(self._latest_completed()),
            'can_revoke': _can_revoke(request.user),
            'required_scope': DRIVE_SCOPES[0],
            'client_ids': sorted({
                c.service_account_client_id
                for c in GoogleWorkspaceConnection.objects.filter(is_active=True)
                if c.service_account_client_id
            }),
        })

    @action(detail=False, methods=['get'], url_path='shares')
    def shares(self, request):
        scan = self._latest_completed()
        if not scan:
            return Response({'scan': None, 'shares': [], 'total': 0, 'truncated': False, 'summary': None})

        base = DriveShare.objects.filter(scan=scan)
        visible = base.filter(inherited=False, revoked_at__isnull=True)
        summary = visible.aggregate(
            total=Count('id'),
            external=Count('id', filter=Q(audience='external')),
            anyone=Count('id', filter=Q(audience='anyone')),
            internal=Count('id', filter=Q(audience='internal')),
            files=Count('file_id', distinct=True),
            external_files=Count('file_id', distinct=True, filter=~Q(audience='internal')),
        )

        params = request.query_params
        rows = base
        if not _truthy(params.get('include_inherited')):
            rows = rows.filter(inherited=False)
        if not _truthy(params.get('include_revoked')):
            rows = rows.filter(revoked_at__isnull=True)
        audience = params.get('audience')
        if audience in ('internal', 'external', 'anyone'):
            rows = rows.filter(audience=audience)
        elif audience == 'outside':  # external people plus link sharing
            rows = rows.exclude(audience='internal')
        location = params.get('location')
        if location == 'my_drive':
            rows = rows.filter(shared_drive_id='')
        elif location == 'shared_drive':
            rows = rows.exclude(shared_drive_id='')
        role = params.get('role')
        if role:
            rows = rows.filter(role=role)
        query = (params.get('search') or '').strip()
        if query:
            rows = rows.filter(
                Q(file_name__icontains=query) | Q(email__icontains=query) | Q(display_name__icontains=query)
                | Q(owner_email__icontains=query) | Q(shared_drive_name__icontains=query) | Q(domain__icontains=query)
            )

        total = rows.count()
        page = list(rows.order_by('file_name', 'id')[:MAX_ROWS])
        return Response({
            'scan': serialize_scan(scan),
            'summary': summary,
            'shares': [serialize_share(s) for s in page],
            'total': total,
            'truncated': total > len(page),
        })

    @action(detail=False, methods=['post'], url_path='scan')
    def scan(self, request):
        if not GoogleWorkspaceConnection.objects.filter(is_active=True).exclude(service_account_json='').exists():
            return Response({'detail': 'Connect a Google Workspace domain first.'}, status=status.HTTP_400_BAD_REQUEST)
        scan, created = start_scan(user=request.user)
        return Response(
            {'scan': serialize_scan(scan), 'created': created},
            status=status.HTTP_202_ACCEPTED if created else status.HTTP_409_CONFLICT,
        )

    @action(detail=False, methods=['post'], url_path='revoke')
    def revoke(self, request):
        if not _can_revoke(request.user):
            return Response({'detail': 'Only super admins can remove Drive access.'}, status=status.HTTP_403_FORBIDDEN)
        ids = request.data.get('share_ids') if hasattr(request.data, 'get') else None
        if not isinstance(ids, list) or not ids:
            return Response({'detail': 'A list of "share_ids" is required.'}, status=status.HTTP_400_BAD_REQUEST)
        try:
            ids = list(dict.fromkeys(int(i) for i in ids))
        except (TypeError, ValueError):
            return Response({'detail': '"share_ids" must be numbers.'}, status=status.HTTP_400_BAD_REQUEST)
        if len(ids) > MAX_REVOKE_PER_REQUEST:
            return Response(
                {'detail': f'At most {MAX_REVOKE_PER_REQUEST} entries per request.'}, status=status.HTTP_400_BAD_REQUEST
            )

        shares = {s.pk: s for s in DriveShare.objects.filter(pk__in=ids).select_related('connection')}
        results = []
        for share_id in ids:
            share = shares.get(share_id)
            if not share:
                results.append({'id': share_id, 'ok': False, 'message': 'Not found. Run a new scan and try again.'})
                continue
            ok, message = revoke_share(share, request.user)
            results.append({'id': share_id, 'ok': ok, 'message': message})
        return Response({
            'results': results,
            'removed': sum(1 for r in results if r['ok']),
            'failed': sum(1 for r in results if not r['ok']),
        })

    @action(detail=False, methods=['get'], url_path='revocations')
    def revocations(self, request):
        items = DriveShareRevocation.objects.select_related('revoked_by')[:500]
        return Response({'revocations': [
            {
                'id': r.pk,
                'file_id': r.file_id,
                'file_name': r.file_name,
                'owner_email': r.owner_email,
                'shared_drive_name': r.shared_drive_name,
                'permission_type': r.permission_type,
                'role': r.role,
                'shared_with': r.shared_with,
                'audience': r.audience,
                'succeeded': r.succeeded,
                'message': r.message,
                'revoked_by': (r.revoked_by.full_name or r.revoked_by.email) if r.revoked_by else '',
                'revoked_at': r.revoked_at,
            }
            for r in items
        ]})
