from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.users.permissions import IsITOrHROrSuperAdmin, IsSuperAdmin

from .answers import EXAMPLES, answer
from .models import SavedAnswer
from .saved_answers import suggestions
from .serializers import SavedAnswerSerializer


class QuestionSerializer(serializers.Serializer):
    question = serializers.CharField(max_length=500, allow_blank=True)


class TryQuestionSerializer(QuestionSerializer):
    role = serializers.ChoiceField(choices=['super_admin', 'it_specialist', 'hr'], default='super_admin')


class AssistantView(APIView):
    """Answers questions from saved answers and the portal's own data (no external service)."""

    permission_classes = [IsITOrHROrSuperAdmin]

    def get(self, request):
        return Response({'examples': [*suggestions(request.user.role), *EXAMPLES]})

    def post(self, request):
        serializer = QuestionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(answer(serializer.validated_data['question'], request.user.role).as_dict())


class SavedAnswerViewSet(viewsets.ModelViewSet):
    """The questions and answers super admins add to the assistant."""

    queryset = SavedAnswer.objects.select_related('updated_by')
    serializer_class = SavedAnswerSerializer
    permission_classes = [IsSuperAdmin]
    pagination_class = None

    def perform_create(self, serializer):
        serializer.save(updated_by=self.request.user)

    def perform_update(self, serializer):
        serializer.save(updated_by=self.request.user)

    @action(detail=False, methods=['get'], url_path='lookups')
    def lookups(self, request):
        """Built-in questions that a live-data answer can use."""
        return Response({'lookups': EXAMPLES})

    @action(detail=False, methods=['post'], url_path='try')
    def try_question(self, request):
        """What the chat would answer to someone with the given role."""
        serializer = TryQuestionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(answer(serializer.validated_data['question'], serializer.validated_data['role']).as_dict())
