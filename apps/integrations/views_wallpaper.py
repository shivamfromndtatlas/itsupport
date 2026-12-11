"""Set Wallpaper: upload an image once, push it to Windows devices via SureMDM."""
from rest_framework import mixins, serializers, status, viewsets
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from apps.users.permissions import IsITSpecialistOrSuperAdmin

from .models import SureMDMWallpaper
from .suremdm import SureMDMError
from .wallpaper import MAX_IMAGE_BYTES, create_wallpaper_job, image_extension


class SureMDMWallpaperSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(source='created_by.full_name', read_only=True, default='')

    class Meta:
        model = SureMDMWallpaper
        fields = [
            'id',
            'name',
            'image',
            'style',
            'lock',
            'device_file_name',
            'suremdm_job_id',
            'created_by_name',
            'created_at',
        ]
        read_only_fields = ['id', 'device_file_name', 'suremdm_job_id', 'created_by_name', 'created_at']

    def validate_name(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError('Give the wallpaper a name.')
        return value

    def validate_image(self, value):
        if value.size > MAX_IMAGE_BYTES:
            raise serializers.ValidationError('The image must be 10 MB or smaller.')
        extension = image_extension(value)
        if extension is None:
            raise serializers.ValidationError('Use a JPG, PNG or BMP image.')
        # Store it under the extension that matches its real format.
        base = value.name.rsplit('.', 1)[0] if '.' in value.name else value.name
        value.name = f'{base[:80]}{extension}'
        return value


class SureMDMWallpaperViewSet(
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """
    list:    saved wallpapers.
    create:  multipart (name, image, style, lock); creates the SureMDM job.
             Apply it with POST /integrations/suremdm/deploy/ {job_id, device_ids}.
    destroy: removes it here and deletes its SureMDM job.
    """

    serializer_class = SureMDMWallpaperSerializer
    permission_classes = [IsITSpecialistOrSuperAdmin]
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    pagination_class = None
    queryset = SureMDMWallpaper.objects.select_related('created_by')

    def _client(self):
        from .views import get_client, get_connection

        connection = get_connection()
        if not connection or not connection.base_url or not connection.api_key:
            return None
        return get_client(connection)

    def create(self, request, *args, **kwargs):
        client = self._client()
        if client is None:
            return Response({'detail': 'Connect SureMDM first.'}, status=status.HTTP_400_BAD_REQUEST)

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        wallpaper = serializer.save(created_by=request.user)
        try:
            create_wallpaper_job(client, wallpaper)
        except SureMDMError as exc:
            wallpaper.image.delete(save=False)
            wallpaper.delete()
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(wallpaper).data, status=status.HTTP_201_CREATED)

    def destroy(self, request, *args, **kwargs):
        wallpaper = self.get_object()
        client = self._client()
        if wallpaper.suremdm_job_id and client is not None:
            try:
                client.delete_job(wallpaper.suremdm_job_id)
            except SureMDMError as exc:
                if exc.status_code != 404:
                    return Response(
                        {'detail': f'Could not delete the SureMDM job: {exc}'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
        wallpaper.image.delete(save=False)
        wallpaper.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)
