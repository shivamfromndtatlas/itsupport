from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    SOPCategoryViewSet,
    SOPChecklistItemViewSet,
    SOPExecutionViewSet,
    SOPStepViewSet,
    SOPViewSet,
)

router = DefaultRouter()
# The empty prefix must be registered last: its detail route (<pk>/) would
# otherwise swallow /categories/, /steps/, /checklist-items/ and /executions/.
router.register(r'categories', SOPCategoryViewSet, basename='sop-category')
router.register(r'steps', SOPStepViewSet, basename='sop-step')
router.register(r'checklist-items', SOPChecklistItemViewSet, basename='sop-checklist-item')
router.register(r'executions', SOPExecutionViewSet, basename='sop-execution')
router.register(r'', SOPViewSet, basename='sop')

urlpatterns = [
    path('', include(router.urls)),
]
