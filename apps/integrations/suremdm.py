import base64
import json
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin
from urllib.request import ProxyHandler, Request, build_opener

from .http_utils import upstream_error_detail


class SureMDMError(RuntimeError):
    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class SureMDMClient:
    def __init__(self, base_url, username, password, api_key, timeout=20):
        self.base_url = base_url.rstrip('/') + '/'
        self.username = username
        self.password = password
        self.api_key = api_key
        self.timeout = timeout

    def _headers(self):
        token = base64.b64encode(f'{self.username}:{self.password}'.encode()).decode()
        return {
            'Authorization': f'Basic {token}',
            'ApiKey': self.api_key,
            'Content-Type': 'application/json',
            'Accept': 'application/json',
        }

    def _send(self, method, path, payload=None, params=None):
        url = urljoin(self.base_url, path.lstrip('/'))
        if params:
            url = f'{url}?{urlencode(params)}'
        data = json.dumps(payload).encode('utf-8') if payload is not None else None
        request = Request(url, data=data, headers=self._headers(), method=method)
        opener = build_opener(ProxyHandler({}))

        try:
            with opener.open(request, timeout=self.timeout) as response:
                raw = response.read().decode('utf-8')
                return response.status, json.loads(raw) if raw else {}
        except HTTPError as exc:
            raw = exc.read().decode('utf-8', 'replace')
            if exc.code == 401:
                message = (
                    'SureMDM rejected the connection. Re-enter and save the SureMDM '
                    'username, account password, and API key, then test again.'
                )
            else:
                message = upstream_error_detail(raw, exc.reason) or 'SureMDM request failed.'
                message = f'SureMDM returned HTTP {exc.code}: {message}'
            raise SureMDMError(message, status_code=exc.code) from exc
        except (URLError, TimeoutError) as exc:
            raise SureMDMError(f'Could not reach SureMDM: {getattr(exc, "reason", exc)}') from exc
        except ValueError as exc:
            raise SureMDMError('SureMDM returned a response that was not valid JSON.') from exc

    def post(self, path, payload):
        return self._send('POST', path, payload)

    def get(self, path, params=None):
        return self._send('GET', path, params=params)

    def delete(self, path, payload=None):
        return self._send('DELETE', path, payload)

    def _first_list(self, data, *keys):
        if isinstance(data, list):
            return data
        if not isinstance(data, dict):
            return []
        for key in keys:
            value = data.get(key)
            if isinstance(value, list):
                return value
        for value in data.values():
            if isinstance(value, dict):
                nested = self._first_list(value, *keys)
                if nested:
                    return nested
        return []

    def list_devices(self, limit=50, group_id='AllDevices'):
        payload = {
            'ID': group_id,
            'IsSearch': False,
            'Limit': limit,
            'SortColumn': 'LastTimeStamp',
            'SortOrder': 'desc',
        }
        _, data = self.post('device', payload)
        if isinstance(data, dict):
            return data.get('rows') or data.get('Rows') or data.get('data') or []
        if isinstance(data, list):
            return data
        return []

    def device_log(self, device_id, from_date, to_date, log_type='1'):
        """
        Fetch a device's activity log (online/offline transitions, device
        info updates, etc.) for the given UTC window.

        from_date / to_date must be strings in the format the console's own
        "Device Activity" tab sends, e.g. '2026-07-10T08:59:00.000Z'.
        """
        if not device_id:
            return []

        payload = {
            'FromDate': from_date,
            'ToDate': to_date,
            'DeviceId': device_id,
            'LogType': log_type,
        }
        _, data = self.post('devicelog/', payload)
        return data if isinstance(data, list) else []

    def trigger_apps_refresh(self, device_id):
        """
        Ask a device to report its installed-application list back to
        SureMDM (documented as the "GET_DEVICE_APPS" dynamic job in
        SureMDM's REST API sample code). This is fire-and-forget: the
        device must be online to receive the job and it reports back on
        its own schedule, so the refreshed app list only becomes visible
        via the device list/detail endpoints sometime after this call
        returns, not synchronously.
        """
        if not device_id:
            return False

        payload = {'JobType': 'GET_DEVICE_APPS', 'DeviceID': str(device_id)}
        self.post('dynamicjob', payload)
        return True

    def _search_job_rows(self, platform, term, limit):
        payload = {
            'Platform': platform,
            'SearchValue': base64.b64encode(term.encode()).decode(),
            'Limit': limit,
            'Offset': 0,
            'SortColumn': 'JobName',
            'SortOrder': 'asc',
        }
        _, data = self.post('v2/job/Search', payload)
        return self._first_list(data, 'rows', 'Rows')

    def search_jobs(self, platform='windows', search='', limit=200):
        """
        List jobs already built in the SureMDM console (POST /api/v2/job/Search).

        How the live API actually behaves (checked against a tenant, Dec 2026):
        * An empty SearchValue is rejected with HTTP 400 "Something went
          wrong!", so it cannot be used to list everything.
        * The Platform field does not filter: the search text is matched
          against the job's columns, Platform included, and jobs of every
          platform come back.
        So with no search text we search for the platform name (plus "any",
        for jobs that run on any OS), and the platform filter is applied
        here. Folder rows are dropped.

        SearchValue is base64-encoded. Platform values are lowercase
        ("windows", "android", ...); "any" means jobs not tied to one OS.
        """
        platform = (platform or 'windows').lower()
        search = (search or '').strip()
        if search:
            terms = [search]
        elif platform == 'any':
            terms = ['any']
        else:
            terms = [platform, 'any']

        jobs = {}
        for term in terms:
            for row in self._search_job_rows(platform, term, limit):
                if not isinstance(row, dict) or str(row.get('Type') or '').lower() == 'folder':
                    continue
                job_platform = str(row.get('Platform') or '').lower()
                if platform != 'any' and job_platform not in (platform, 'any'):
                    continue
                if platform == 'any' and job_platform != 'any':
                    continue
                key = row.get('JobID') or row.get('JobId') or id(row)
                jobs.setdefault(key, row)
        return sorted(jobs.values(), key=lambda row: str(row.get('JobName') or '').lower())

    def apply_job(self, job_id, device_ids, download_type='2'):
        """
        Queue a job on one or more devices right away (POST /api/v2/jobassignment).

        download_type '2' lets install jobs download over any network. Devices
        that are offline pick the job up the next time they check in.
        """
        ids = [str(device_id) for device_id in device_ids if device_id]
        if not job_id or not ids:
            return False

        payload = {'JobId': str(job_id), 'DeviceIds': ids, 'DownloadType': str(download_type)}
        _, data = self.post('v2/jobassignment', payload)
        if isinstance(data, dict) and data.get('status') is False:
            raise SureMDMError(data.get('message') or 'SureMDM failed to apply the job.')
        return True

    def create_file_transfer_job(self, name, file_name, device_path, execute=False, platform='windows', folder_id=None):
        """
        Create a File Transfer job (POST /api/v2/job) and return (job_id, sub_job_id).

        The file itself is uploaded afterwards against those IDs (see
        get_upload_url / upload_file). With execute=True the Windows agent
        runs the file (as SYSTEM) once it is copied to device_path. The
        payload's pre/post execution script fields are ignored by the agent
        (checked on a live device, Dec 2026), so they are not sent.
        """
        details = {
            'LocalPath': file_name,
            'DevicePath': device_path,
            'Install': bool(execute),
            'UseBasicAuthentication': False,
            'IsHttpUrl': False,
            'HttpUserName': '',
            'HttpPassword': '',
            'IsSilent': True,
            'ExecutePath': (device_path + file_name) if execute else '',
            'CurrentUser': False,
            'JobNameXML': file_name,
            'FromAppStore': False,
        }
        payload = {
            'JobName': name,
            'FolderId': folder_id,
            'JobType': 'File Transfer',
            'Platform': platform,
            # A list of base64 strings: the live API answers a bare string with
            # HTTP 400 "Something went wrong!" (checked Dec 2026).
            'PayLoad': [base64.b64encode(json.dumps(details).encode('utf-8')).decode()],
        }
        _, data = self.post('v2/job', payload)
        if isinstance(data, dict) and (data.get('status') is False or str(data.get('Status')).lower() == 'false'):
            raise SureMDMError(data.get('message') or 'SureMDM could not create the job.')
        raw_ids = data.get('data') if isinstance(data, dict) else ''
        ids = str(raw_ids or '').split(',')
        if len(ids) < 2 or not ids[0].strip() or not ids[1].strip():
            raise SureMDMError('SureMDM created the job but did not return its upload IDs.')
        return ids[0].strip(), ids[1].strip()

    def get_upload_url(self, job_id, sub_job_id, file_name, file_size):
        """Signed URL to upload a File Transfer job's file to (POST /api/v2/upload/uploadfile)."""
        payload = {'JobID': job_id, 'SubJobID': sub_job_id, 'FileName': file_name, 'FileSize': int(file_size)}
        _, data = self.post('v2/upload/uploadfile', payload)
        url = data.get('data') if isinstance(data, dict) else None
        if not url or not str(url).startswith('http'):
            raise SureMDMError((data or {}).get('message') or 'SureMDM did not return an upload URL.')
        return str(url)

    def upload_file(self, signed_url, content, content_type='application/octet-stream', timeout=120):
        """PUT the file bytes to a signed upload URL from get_upload_url."""
        request = Request(signed_url, data=content, headers={'Content-Type': content_type}, method='PUT')
        opener = build_opener(ProxyHandler({}))
        try:
            with opener.open(request, timeout=timeout) as response:
                response.read()
                return True
        except HTTPError as exc:
            raise SureMDMError(f'Uploading the file to SureMDM storage failed (HTTP {exc.code}).', status_code=exc.code) from exc
        except (URLError, TimeoutError) as exc:
            raise SureMDMError(f'Could not reach SureMDM storage: {getattr(exc, "reason", exc)}') from exc

    def delete_job(self, job_id, folder_id=None):
        """Delete a job from the SureMDM console (DELETE /api/v2/job)."""
        payload = {'FolderId': folder_id, 'JobID': json.dumps([str(job_id)]), 'JobType': 'JOBS'}
        self.delete('v2/job', payload)
        return True

    def device_job_queue(self, device_id, show_all=True):
        """
        Jobs queued on a device with their status: DEPLOYED, SCHEDULED or
        PENDING (GET /api/v2/jobqueue/Devices/{DeviceID}/{ShowAll}).
        """
        if not device_id:
            return []

        show_all = 'true' if show_all else 'false'
        _, data = self.get(f'v2/jobqueue/Devices/{quote(str(device_id), safe="")}/{show_all}')
        return self._first_list(data, 'rows', 'Rows', 'data')

    def _location_points(self, data):
        """
        Flatten SureMDM's location responses into a flat list of point dicts.

        SureMDM has shipped a few shapes for this across API versions:
        - {"status": true, "data": [{"DeviceId": "..", "Location": [{...}]}]}
        - {"DeviceId": "..", "Location": [{...}]}
        - [{"DeviceId": "..", "Location": [{...}]}]
        - a bare [{"Latitude": .., "Longitude": .., "Time": ".."}] list

        Every returned point carries a "DeviceId" so callers can group points
        back onto the device they came from.
        """
        if isinstance(data, dict):
            if isinstance(data.get('data'), list):
                entries = data['data']
            elif isinstance(data.get('Location'), list):
                entries = [data]
            else:
                entries = []
        elif isinstance(data, list):
            if data and isinstance(data[0], dict) and 'Location' in data[0]:
                entries = data
            else:
                return [point for point in data if isinstance(point, dict)]
        else:
            entries = []

        points = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            device_id = entry.get('DeviceId') or entry.get('DeviceID') or ''
            for point in entry.get('Location') or []:
                if not isinstance(point, dict):
                    continue
                point = dict(point)
                point.setdefault('DeviceId', device_id)
                points.append(point)
        return points

    def last_location(self, device_ids):
        """
        Fetch the last reported location for one or more devices
        (POST /api/v2/location). SureMDM accepts a CSV of device IDs.
        """
        if isinstance(device_ids, str):
            ids = device_ids
        else:
            ids = ','.join(str(device_id) for device_id in device_ids if device_id)
        if not ids:
            return []

        _, data = self.post('v2/location', {'DeviceID': ids})
        return self._location_points(data)

    def location_history(self, device_id, from_time=None, to_time=None):
        """
        Fetch a device's recorded location trail for a window
        (GET /api/v2/location). Location tracking has to already be enabled
        on the device in SureMDM for this to return anything.

        from_time / to_time are strings formatted 'YYYY-MM-DDTHH:MM:SS'.
        """
        if not device_id:
            return []

        params = {'DeviceID': device_id}
        if from_time:
            params['FromTime'] = from_time
        if to_time:
            params['ToTime'] = to_time
        _, data = self.get('v2/location', params)
        return self._location_points(data)

    def installed_apps(self, device_id):
        """
        Fetch installed applications for a device.

        SureMDM tenants/API versions vary in the exact route used for this
        report, so we try the known report-style paths and normalize the first
        list-shaped response.
        """
        if not device_id:
            return []

        list_keys = (
            'rows',
            'Rows',
            'data',
            'Data',
            'results',
            'Results',
            'apps',
            'Apps',
            'Applications',
            'ApplicationDetails',
            'DeviceApplistDetails',
            'InstalledApplications',
            'installed_applications',
        )
        get_attempts = [
            ('device/installedapps', {'DeviceID': device_id}),
            ('device/installedapps', {'ID': device_id}),
            ('device/installedapps', {'deviceId': device_id}),
            ('device/installedapplications', {'DeviceID': device_id}),
            ('device/applications', {'DeviceID': device_id}),
            ('device/applicationlist', {'DeviceID': device_id}),
        ]

        for path, params in get_attempts:
            try:
                _, data = self.get(path, params)
            except SureMDMError:
                continue

            apps = self._first_list(data, *list_keys)
            # A successful empty app report is still authoritative. Do not fall
            # through to POST guesses that older tenants may reject with 400.
            return apps

        post_attempts = [
            ('device/installedapps', {'DeviceID': device_id}),
            ('device/installedapplications', {'DeviceID': device_id}),
            ('device/applications', {'DeviceID': device_id}),
            ('device/applicationlist', {'DeviceID': device_id}),
        ]
        for path, payload in post_attempts:
            try:
                _, data = self.post(path, payload)
            except SureMDMError:
                continue

            return self._first_list(data, *list_keys)
        return []
