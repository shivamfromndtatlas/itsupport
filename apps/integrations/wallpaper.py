"""Push desktop wallpapers to Windows devices through SureMDM.

A wallpaper becomes a SureMDM File Transfer job that copies one .cmd file to
the device and runs it ("Execute after transfer", as SYSTEM). The .cmd holds
scripts/suremdm/Set-Wallpaper.ps1 with its settings filled in, and the image
as base64 at the end; the script writes the image out and sets it.

Checked on a live device (Dec 2026): the agent ignores the job's pre/post
execution script fields, but runs the transferred file given as ExecutePath.
"""
import base64
import re
from pathlib import Path

from django.conf import settings

from .suremdm import SureMDMError

DEVICE_FOLDER = 'C:\\ProgramData\\CompanyWallpaper\\'
SCRIPT_TEMPLATE = Path(settings.BASE_DIR) / 'scripts' / 'suremdm' / 'Set-Wallpaper.ps1'
MAX_IMAGE_BYTES = 10 * 1024 * 1024
FORMAT_EXTENSIONS = {'JPEG': '.jpg', 'PNG': '.png', 'BMP': '.bmp'}
PS_MARKER = '#PS-START#'
DATA_MARKER = '#IMAGE-DATA#'
# Runs the PowerShell part of its own file. The markers are written split in
# two here so the header itself never matches them.
CMD_HEADER = (
    '@echo off\r\n'
    'set "WALLPAPER_PACKAGE=%~f0"\r\n'
    'powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -Command '
    '"$t = [IO.File]::ReadAllText($env:WALLPAPER_PACKAGE); '
    "iex ((($t -split ('#PS-' + 'START#'), 2)[1]) -split ('#IMAGE-' + 'DATA#'), 2)[0]\"\r\n"
    'exit /b %ERRORLEVEL%\r\n'
)


def _ps_string(value):
    """A PowerShell single-quoted string literal."""
    return "'" + str(value).replace("'", "''") + "'"


def _set_setting(script, name, value_literal):
    pattern = re.compile(rf'^(\${name}\s*=\s*)[^#\r\n]*?(\s*(#.*)?)$', re.MULTILINE)
    new_script, count = pattern.subn(lambda m: f'{m.group(1)}{value_literal}{m.group(2)}', script, count=1)
    if count != 1:
        raise RuntimeError(f'Set-Wallpaper.ps1 has no ${name} setting line to fill in.')
    return new_script


def build_script(local_image_path, style, lock):
    """Set-Wallpaper.ps1 with its settings filled in (help block dropped)."""
    script = SCRIPT_TEMPLATE.read_text(encoding='utf-8-sig')
    script = re.sub(r'<#.*?#>\s*', '', script, flags=re.DOTALL)
    script = _set_setting(script, 'ImageUrl', "''")
    script = _set_setting(script, 'LocalImagePath', _ps_string(local_image_path))
    script = _set_setting(script, 'Style', _ps_string(style))
    script = _set_setting(script, 'LockWallpaper', '$true' if lock else '$false')
    return script


def build_package(image_bytes, local_image_path, style, lock):
    """The .cmd file SureMDM runs: launcher, filled-in script, then the image as base64."""
    script = build_script(local_image_path, style, lock).replace('\r\n', '\n').replace('\n', '\r\n')
    encoded = base64.encodebytes(image_bytes).decode('ascii').replace('\n', '\r\n')
    text = CMD_HEADER + PS_MARKER + '\r\n' + script + '\r\n' + DATA_MARKER + '\r\n' + encoded
    return text.encode('ascii')


def image_extension(image_file):
    """'.jpg' / '.png' / '.bmp' for a supported image, else None."""
    from PIL import Image

    try:
        image_file.seek(0)
        with Image.open(image_file) as image:
            fmt = image.format
        image_file.seek(0)
    except Exception:  # noqa: BLE001 - anything Pillow cannot open is not a usable image
        return None
    return FORMAT_EXTENSIONS.get(fmt)


def create_wallpaper_job(client, wallpaper):
    """Create the SureMDM job for a saved SureMDMWallpaper and upload its image.

    Sets wallpaper.device_file_name and wallpaper.suremdm_job_id (and saves).
    If the upload fails the half-made job is deleted from SureMDM again.
    """
    with wallpaper.image.open('rb') as handle:
        content = handle.read()
    extension = Path(wallpaper.image.name).suffix.lower() or '.jpg'
    file_name = f'wallpaper-{wallpaper.pk}{extension}'
    package_name = f'set-wallpaper-{wallpaper.pk}.cmd'
    package = build_package(content, DEVICE_FOLDER + file_name, wallpaper.style, wallpaper.lock)

    job_id, sub_job_id = client.create_file_transfer_job(
        name=f'Portal wallpaper - {wallpaper.name}'[:100],
        file_name=package_name,
        device_path=DEVICE_FOLDER,
        execute=True,
    )
    try:
        upload_url = client.get_upload_url(job_id, sub_job_id, package_name, len(package))
        client.upload_file(upload_url, package, 'application/octet-stream')
    except SureMDMError:
        try:
            client.delete_job(job_id)
        except SureMDMError:
            pass
        raise

    wallpaper.device_file_name = file_name
    wallpaper.suremdm_job_id = job_id
    wallpaper.save(update_fields=['device_file_name', 'suremdm_job_id'])
    return job_id
