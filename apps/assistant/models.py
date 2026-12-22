from django.conf import settings
from django.db import models


class SavedAnswer(models.Model):
    """A question a super admin added to the portal assistant, and how to answer it."""

    TEXT = 'text'
    LOOKUP = 'lookup'
    ANSWER_TYPE_CHOICES = [
        (TEXT, 'Fixed text'),
        (LOOKUP, 'Live portal data'),
    ]
    AUDIENCE_CHOICES = [
        ('all', 'IT, HR and super admins'),
        ('it', 'IT and super admins'),
        ('hr', 'HR and super admins'),
        ('admin', 'Super admins only'),
    ]

    question = models.CharField(max_length=200)
    # Other ways people word the same question.
    alternatives = models.JSONField(default=list, blank=True)
    answer_type = models.CharField(max_length=10, choices=ANSWER_TYPE_CHOICES, default=TEXT)
    # The whole answer for fixed text; an optional introduction for live data.
    answer_text = models.TextField(blank=True)
    # For live data: a question the built-in answers understand, run each time.
    lookup_question = models.CharField(max_length=200, blank=True)
    link_path = models.CharField(max_length=200, blank=True)
    link_label = models.CharField(max_length=80, blank=True)
    audience = models.CharField(max_length=10, choices=AUDIENCE_CHOICES, default='all')
    is_suggested = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'assistant_saved_answers'
        ordering = ['question']

    def __str__(self):
        return self.question
