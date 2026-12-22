from rest_framework import serializers

from .models import Ticket, TicketComment


EMAIL_FIELDS = [
    'source',
    'source_status',
    'source_category',
    'due_at',
    'sla_breached',
    'resolution_note',
    'email_history',
]


class TicketCommentSerializer(serializers.ModelSerializer):
    commented_by_name = serializers.CharField(source='commented_by.full_name', read_only=True)

    class Meta:
        model = TicketComment
        fields = [
            'id',
            'ticket',
            'commented_by',
            'commented_by_name',
            'comment',
            'created_at',
        ]
        # The ticket is set from the URL (POST /tickets/<id>/comments/) and can't be
        # changed afterwards, so a comment can't be moved onto someone else's ticket.
        read_only_fields = ['id', 'ticket', 'commented_by', 'commented_by_name', 'created_at']


class TicketSerializer(serializers.ModelSerializer):
    comments = TicketCommentSerializer(many=True, read_only=True)
    raised_by_name = serializers.SerializerMethodField()
    assigned_to_name = serializers.CharField(source='assigned_to.full_name', read_only=True)

    class Meta:
        model = Ticket
        fields = [
            'id',
            'ticket_id',
            'title',
            'description',
            'category',
            'priority',
            'status',
            'raised_by',
            'raised_by_name',
            'assigned_to',
            'assigned_to_name',
            'employee',
            'resolved_at',
            'created_at',
            'updated_at',
            'comments',
            *EMAIL_FIELDS,
        ]
        read_only_fields = [
            'id',
            'ticket_id',
            'raised_by',
            'raised_by_name',
            'resolved_at',
            'created_at',
            'updated_at',
            *EMAIL_FIELDS,
        ]

    def get_raised_by_name(self, ticket):
        # Imported tickets are raised by people who usually have no portal account.
        return ticket.requester_name or ticket.raised_by.full_name
