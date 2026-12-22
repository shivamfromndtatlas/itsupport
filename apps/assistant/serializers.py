import re

from rest_framework import serializers

from .answers import built_in_answer
from .models import SavedAnswer
from .saved_answers import key_of, wordings

MAX_ALTERNATIVES = 20


class SavedAnswerSerializer(serializers.ModelSerializer):
    alternatives = serializers.ListField(
        child=serializers.CharField(max_length=200), required=False, max_length=MAX_ALTERNATIVES,
    )
    answer_text = serializers.CharField(max_length=2000, required=False, allow_blank=True)
    updated_by_name = serializers.CharField(source='updated_by.full_name', read_only=True, default='')

    class Meta:
        model = SavedAnswer
        fields = [
            'id', 'question', 'alternatives', 'answer_type', 'answer_text', 'lookup_question', 'link_path', 'link_label',
            'audience', 'is_suggested', 'is_active', 'updated_by_name', 'updated_at',
        ]
        read_only_fields = ['id', 'updated_at']

    def validate_question(self, value):
        if not key_of(value):
            raise serializers.ValidationError('Enter a question with at least one word.')
        return value

    def validate_link_path(self, value):
        # Pages of this portal only, so an answer can't send people to another site.
        if value and not re.fullmatch(r'/(?!/)[\w/?=&.%-]*', value):
            raise serializers.ValidationError('Enter a page of this portal, such as /tickets.')
        return value

    def validate(self, attrs):
        def current(field, default=''):
            return attrs.get(field, getattr(self.instance, field, default) if self.instance else default)

        if current('answer_type', SavedAnswer.TEXT) == SavedAnswer.TEXT:
            if not current('answer_text').strip():
                raise serializers.ValidationError({'answer_text': 'Enter the answer.'})
            attrs['lookup_question'] = ''
        else:
            lookup = current('lookup_question').strip()
            result = built_in_answer(lookup, 'super_admin') if lookup else None
            if result is None or result.intent == 'which_person':
                raise serializers.ValidationError({
                    'lookup_question': 'The built-in answers don\'t understand this question. Choose one from the list, '
                                       'or word it like one of them.',
                })

        # Drop repeats within this entry, then refuse wordings another entry already uses.
        question = current('question')
        seen, kept = {key_of(question)}, []
        for wording in current('alternatives', []) or []:
            key = key_of(wording)
            if key and key not in seen:
                seen.add(key)
                kept.append(wording)
        attrs['alternatives'] = kept
        others = SavedAnswer.objects.all()
        if self.instance:
            others = others.exclude(pk=self.instance.pk)
        for other in others:
            if seen & {key_of(wording) for wording in wordings(other)}:
                raise serializers.ValidationError({
                    'question': f'This means the same as a saved question: "{other.question}". Edit that one instead.',
                })
        return attrs
