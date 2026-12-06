from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import TicketCommentViewSet, TicketViewSet

router = DefaultRouter()
# The empty prefix must be registered last, or its <pk>/ route swallows /comments/.
router.register(r'comments', TicketCommentViewSet, basename='ticket-comment')
router.register(r'', TicketViewSet, basename='ticket')

urlpatterns = [
    path('', include(router.urls)),
]
