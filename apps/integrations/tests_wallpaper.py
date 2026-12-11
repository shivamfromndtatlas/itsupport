import base64
import io
import json
import shutil
import tempfile
from unittest.mock import MagicMock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image
from rest_framework.test import APITestCase

from apps.integrations.models import SureMDMConnection, SureMDMWallpaper
from apps.integrations.suremdm import SureMDMClient, SureMDMError
from apps.integrations.wallpaper import DATA_MARKER, DEVICE_FOLDER, PS_MARKER, build_package, build_script
from apps.users.models import User

MEDIA = tempfile.mkdtemp()


def image_bytes(fmt='PNG', size=(64, 40)):
    buffer = io.BytesIO()
    Image.new('RGB', size, (20, 80, 160)).save(buffer, format=fmt)
    return buffer.getvalue()


def make_client():
    return SureMDMClient(base_url='https://suremdm.example.com/api', username='u', password='p', api_key='k')


class WallpaperScriptTests(TestCase):
    def test_settings_are_filled_in(self):
        script = build_script(DEVICE_FOLDER + "it's-7.png", 'Fit', True)
        lines = script.splitlines()
        self.assertIn("$ImageUrl       = ''  # direct link to the image", lines)
        self.assertTrue(any(line.startswith("$LocalImagePath = 'C:\\ProgramData\\CompanyWallpaper\\it''s-7.png'") for line in lines))
        self.assertTrue(any(line.startswith("$Style          = 'Fit'") for line in lines))
        self.assertTrue(any(line.startswith('$LockWallpaper  = $true') for line in lines))
        # Indented uses of the same variables are untouched.
        self.assertIn('    if ($LockWallpaper) {', lines)

    def test_package_is_launcher_script_then_image(self):
        image = image_bytes()
        text = build_package(image, DEVICE_FOLDER + 'w.png', 'Fill', False).decode('ascii')
        header, rest = text.split(PS_MARKER, 1)
        script, data = rest.split(DATA_MARKER, 1)
        self.assertTrue(header.startswith('@echo off\r\n'))
        # The launcher must not contain the markers it splits on.
        self.assertNotIn(DATA_MARKER, header)
        self.assertEqual(header.count('powershell.exe'), 1)
        self.assertIn("$LocalImagePath = 'C:\\ProgramData\\CompanyWallpaper\\w.png'", script)
        self.assertIn('WALLPAPER_PACKAGE', script)
        self.assertNotIn('<#', script)
        self.assertEqual(base64.b64decode(data), image)
        # cmd.exe wants CRLF line endings throughout.
        self.assertNotIn('\n', text.replace('\r\n', ''))


class SureMDMJobClientTests(TestCase):
    @patch.object(SureMDMClient, 'post')
    def test_create_file_transfer_job_sends_base64_payload(self, post):
        post.return_value = (200, {'message': 'Success', 'data': 'job-1,sub-1', 'status': True})

        ids = make_client().create_file_transfer_job('Wallpaper', 'w.cmd', DEVICE_FOLDER, execute=True)

        self.assertEqual(ids, ('job-1', 'sub-1'))
        path, payload = post.call_args.args
        self.assertEqual(path, 'v2/job')
        self.assertEqual(payload['JobType'], 'File Transfer')
        self.assertEqual(payload['Platform'], 'windows')
        # The live API needs a list of base64 strings; a bare string gets HTTP 400.
        self.assertIsInstance(payload['PayLoad'], list)
        details = json.loads(base64.b64decode(payload['PayLoad'][0]))
        self.assertEqual(details['LocalPath'], 'w.cmd')
        self.assertEqual(details['DevicePath'], DEVICE_FOLDER)
        # The agent runs ExecutePath after the copy; it ignores script fields.
        self.assertTrue(details['Install'])
        self.assertEqual(details['ExecutePath'], DEVICE_FOLDER + 'w.cmd')
        self.assertNotIn('PostExecutionScript', details)

    @patch.object(SureMDMClient, 'post')
    def test_plain_file_transfer_does_not_execute(self, post):
        post.return_value = (200, {'message': 'Success', 'data': 'job-1,sub-1', 'status': True})
        make_client().create_file_transfer_job('File', 'w.png', DEVICE_FOLDER)
        details = json.loads(base64.b64decode(post.call_args.args[1]['PayLoad'][0]))
        self.assertFalse(details['Install'])
        self.assertEqual(details['ExecutePath'], '')

    @patch.object(SureMDMClient, 'post')
    def test_create_job_without_ids_raises(self, post):
        post.return_value = (200, {'message': 'Success', 'data': None})
        with self.assertRaises(SureMDMError):
            make_client().create_file_transfer_job('Wallpaper', 'w.png', DEVICE_FOLDER)

    @patch.object(SureMDMClient, 'post')
    def test_get_upload_url(self, post):
        post.return_value = (200, {'message': 'Success', 'data': 'https://bucket.s3.amazonaws.com/x?sig=1', 'status': True})
        url = make_client().get_upload_url('job-1', 'sub-1', 'w.png', 1234)
        self.assertEqual(url, 'https://bucket.s3.amazonaws.com/x?sig=1')
        self.assertEqual(post.call_args.args[1], {'JobID': 'job-1', 'SubJobID': 'sub-1', 'FileName': 'w.png', 'FileSize': 1234})

    @patch.object(SureMDMClient, 'delete')
    def test_delete_job(self, delete):
        delete.return_value = (200, {})
        make_client().delete_job('job-1')
        path, payload = delete.call_args.args
        self.assertEqual(path, 'v2/job')
        self.assertEqual(payload, {'FolderId': None, 'JobID': '["job-1"]', 'JobType': 'JOBS'})


@override_settings(MEDIA_ROOT=MEDIA)
class WallpaperApiTests(APITestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        self.user = User.objects.create_user(email='it@example.com', password='password', full_name='IT', role='it_specialist')
        self.client.force_authenticate(self.user)
        SureMDMConnection.objects.create(base_url='https://suremdm.example.com/api', username='u', password='p', api_key='k')

    def post_wallpaper(self, content=None, name='wall.png', **extra):
        data = {
            'name': 'Q1 Brand',
            'style': 'Fill',
            'lock': 'false',
            'image': SimpleUploadedFile(name, content if content is not None else image_bytes(), content_type='image/png'),
        }
        data.update(extra)
        return self.client.post(reverse('suremdm-wallpaper-list'), data, format='multipart')

    @patch.object(SureMDMClient, 'upload_file', return_value=True)
    @patch.object(SureMDMClient, 'get_upload_url', return_value='https://bucket.s3.amazonaws.com/x?sig=1')
    @patch.object(SureMDMClient, 'create_file_transfer_job', return_value=('job-9', 'sub-9'))
    def test_create_wallpaper_creates_and_uploads_job(self, create_job, get_url, upload):
        response = self.post_wallpaper()

        self.assertEqual(response.status_code, 201, response.data)
        wallpaper = SureMDMWallpaper.objects.get()
        self.assertEqual(wallpaper.suremdm_job_id, 'job-9')
        self.assertEqual(wallpaper.device_file_name, f'wallpaper-{wallpaper.pk}.png')
        kwargs = create_job.call_args.kwargs
        package_name = f'set-wallpaper-{wallpaper.pk}.cmd'
        self.assertEqual(kwargs['file_name'], package_name)
        self.assertTrue(kwargs['execute'])
        package = upload.call_args.args[1]
        get_url.assert_called_once_with('job-9', 'sub-9', package_name, len(package))
        script, data = package.decode('ascii').split(PS_MARKER, 1)[1].split(DATA_MARKER, 1)
        self.assertIn(f"$LocalImagePath = '{DEVICE_FOLDER}{wallpaper.device_file_name}'", script)
        self.assertEqual(base64.b64decode(data), image_bytes())

    def test_jpeg_named_png_is_stored_as_jpg(self):
        with patch.object(SureMDMClient, 'create_file_transfer_job', return_value=('j', 's')), \
                patch.object(SureMDMClient, 'get_upload_url', return_value='https://x/y'), \
                patch.object(SureMDMClient, 'upload_file', return_value=True):
            response = self.post_wallpaper(content=image_bytes('JPEG'), name='photo.png')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertTrue(SureMDMWallpaper.objects.get().device_file_name.endswith('.jpg'))

    def test_rejects_non_image(self):
        response = self.post_wallpaper(content=b'not an image at all' * 100, name='wall.png')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(SureMDMWallpaper.objects.exists())

    @patch.object(SureMDMClient, 'delete_job', return_value=True)
    @patch.object(SureMDMClient, 'upload_file', side_effect=SureMDMError('Upload failed'))
    @patch.object(SureMDMClient, 'get_upload_url', return_value='https://x/y')
    @patch.object(SureMDMClient, 'create_file_transfer_job', return_value=('job-9', 'sub-9'))
    def test_failed_upload_deletes_half_made_job(self, create_job, get_url, upload, delete_job):
        response = self.post_wallpaper()
        self.assertEqual(response.status_code, 400)
        delete_job.assert_called_once_with('job-9')
        self.assertFalse(SureMDMWallpaper.objects.exists())

    @patch.object(SureMDMClient, 'delete_job', return_value=True)
    def test_delete_removes_suremdm_job(self, delete_job):
        wallpaper = SureMDMWallpaper.objects.create(
            name='Old', image=SimpleUploadedFile('old.png', image_bytes()), suremdm_job_id='job-1',
        )
        response = self.client.delete(reverse('suremdm-wallpaper-detail', args=[wallpaper.id]))
        self.assertEqual(response.status_code, 204)
        delete_job.assert_called_once_with('job-1')
        self.assertFalse(SureMDMWallpaper.objects.exists())

    def test_hr_cannot_manage_wallpapers(self):
        hr = User.objects.create_user(email='hr@example.com', password='password', full_name='HR', role='hr')
        self.client.force_authenticate(hr)
        self.assertEqual(self.client.get(reverse('suremdm-wallpaper-list')).status_code, 403)


class UploadFileTests(TestCase):
    def test_upload_puts_bytes_without_suremdm_auth(self):
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value.read.return_value = b''
        with patch('apps.integrations.suremdm.build_opener', return_value=opener):
            make_client().upload_file('https://bucket.s3.amazonaws.com/x?sig=1', b'abc', 'image/png')
        request = opener.open.call_args.args[0]
        self.assertEqual(request.get_method(), 'PUT')
        self.assertEqual(request.data, b'abc')
        self.assertIsNone(request.get_header('Authorization'))
        self.assertEqual(request.get_header('Content-type'), 'image/png')
