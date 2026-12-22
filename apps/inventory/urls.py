from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    AssetAttributeViewSet,
    AssetChoicesViewSet,
    AssetTypeAttributeRequirementViewSet,
    AssetTypeViewSet,
    AssetViewSet,
    SoftwareLicenseViewSet,
)
from .views_warranty import WarrantyListView, WarrantyManualView, WarrantySyncView

router = DefaultRouter()
router.register(r'asset-types', AssetTypeViewSet, basename='asset-type')
router.register(r'asset-attributes', AssetAttributeViewSet, basename='asset-attribute')
router.register(r'asset-type-requirements', AssetTypeAttributeRequirementViewSet, basename='asset-type-requirement')
router.register(r'assets', AssetViewSet, basename='asset')
router.register(r'software-licenses', SoftwareLicenseViewSet, basename='software-license')
router.register(r'form-choices', AssetChoicesViewSet, basename='form-choices')

urlpatterns = [
    path('warranty/', WarrantyListView.as_view(), name='warranty-list'),
    path('warranty/sync/', WarrantySyncView.as_view(), name='warranty-sync'),
    path('warranty/<int:asset_pk>/manual/', WarrantyManualView.as_view(), name='warranty-manual'),
    path('', include(router.urls)),
]
