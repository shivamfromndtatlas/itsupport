from django.db import IntegrityError, models, transaction
from django.utils import timezone

TICKET_ID_ATTEMPTS = 5


class Ticket(models.Model):
    PRIORITY_CHOICES = [
        ('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical'),
    ]
    STATUS_CHOICES = [
        ('open', 'Open'), ('in_progress', 'In Progress'), ('resolved', 'Resolved'), ('closed', 'Closed'),
    ]
    CATEGORY_CHOICES = [
        ('hardware', 'Hardware'), ('software', 'Software'), ('network', 'Network'),
        ('access', 'Access/Credentials'), ('other', 'Other'),
    ]

    ticket_id = models.CharField(max_length=20, unique=True, editable=False)
    title = models.CharField(max_length=300)
    description = models.TextField()
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES, default='other')
    priority = models.CharField(max_length=20, choices=PRIORITY_CHOICES, default='medium')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='open')
    raised_by = models.ForeignKey('users.User', on_delete=models.PROTECT, related_name='raised_tickets')
    assigned_to = models.ForeignKey(
        'users.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='assigned_tickets'
    )
    employee = models.ForeignKey(
        'employees.Employee', on_delete=models.SET_NULL, null=True, blank=True, related_name='tickets'
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    # Filled in by apps.tickets.email_import for tickets that live in IntelleTime.
    source = models.CharField(max_length=20, blank=True, default='', editable=False)
    source_status = models.CharField(max_length=50, blank=True, default='', editable=False)
    source_category = models.CharField(max_length=100, blank=True, default='', editable=False)
    requester_name = models.CharField(max_length=200, blank=True, default='', editable=False)
    due_at = models.DateTimeField(null=True, blank=True, editable=False)
    sla_breached = models.BooleanField(default=False, editable=False)
    resolution_note = models.TextField(blank=True, default='', editable=False)
    last_email_at = models.DateTimeField(null=True, blank=True, editable=False)
    email_history = models.JSONField(default=list, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'tickets'
        ordering = ['-created_at']

    @staticmethod
    def next_ticket_id():
        """TKT-YYYYMMDD-NNNN, numbered after the highest ID issued today.

        Based on the highest existing number rather than a row count, so
        deleting a ticket can't make the next ID collide with an existing one.
        """
        prefix = f'TKT-{timezone.localdate().strftime("%Y%m%d")}-'
        last = (
            Ticket.objects.filter(ticket_id__startswith=prefix)
            .order_by('-ticket_id')
            .values_list('ticket_id', flat=True)
            .first()
        )
        number = int(last[len(prefix):]) + 1 if last and last[len(prefix):].isdigit() else 1
        return f'{prefix}{number:04d}'

    def save(self, *args, **kwargs):
        if self.ticket_id:
            return super().save(*args, **kwargs)
        # Two tickets created at the same moment can pick the same number; the
        # unique constraint rejects the second, which then retries.
        for attempt in range(TICKET_ID_ATTEMPTS):
            self.ticket_id = self.next_ticket_id()
            try:
                with transaction.atomic():
                    return super().save(*args, **kwargs)
            except IntegrityError:
                self.ticket_id = ''
                if attempt == TICKET_ID_ATTEMPTS - 1:
                    raise

    def __str__(self):
        return f'{self.ticket_id}: {self.title}'


class TicketComment(models.Model):
    ticket = models.ForeignKey(Ticket, on_delete=models.CASCADE, related_name='comments')
    commented_by = models.ForeignKey('users.User', on_delete=models.PROTECT)
    comment = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'ticket_comments'
        ordering = ['created_at']
