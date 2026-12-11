from django.urls import include, path
from rest_framework.routers import DefaultRouter, SimpleRouter

from .views import OrganisationViewSet, ShiftViewSet

shift_router = SimpleRouter()
shift_router.register(r'shifts', ShiftViewSet, basename='shift')

router = DefaultRouter()
router.register(r'', OrganisationViewSet, basename='organisation')

urlpatterns = [
    # Before the organisation routes, whose detail pattern would swallow 'shifts/'.
    path('', include(shift_router.urls)),
    path('', include(router.urls)),
]
