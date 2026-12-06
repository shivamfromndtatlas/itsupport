from django.db.models import ProtectedError
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler


def api_exception_handler(exc, context):
    """DRF's default handler, plus a readable 409 for blocked deletes.

    Records that other history points at (allocations, tickets, SOP runs)
    use on_delete=PROTECT; deleting them raises ProtectedError, which DRF
    would otherwise turn into a 500.
    """
    if isinstance(exc, ProtectedError):
        blocking = sorted({str(obj._meta.verbose_name_plural) for obj in exc.protected_objects})
        return Response(
            {
                'detail': (
                    'This record cannot be deleted because other records still refer to it'
                    + (f' ({", ".join(blocking)})' if blocking else '')
                    + '. Deactivate it or remove those records first.'
                ),
            },
            status=status.HTTP_409_CONFLICT,
        )
    return exception_handler(exc, context)
