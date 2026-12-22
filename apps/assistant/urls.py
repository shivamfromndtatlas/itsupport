from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import AssistantView, SavedAnswerViewSet

router = DefaultRouter()
router.register('answers', SavedAnswerViewSet, basename='assistant-answers')

urlpatterns = [
    path('ask/', AssistantView.as_view(), name='assistant-ask'),
    *router.urls,
]
