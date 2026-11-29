from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsAdmin
from incidents.models import Incident
from reviews.audit import append_review
from reviews.serializers import ReviewActionSerializer


class AdminReviewCreateView(APIView):
    """
    Endpoint for admins to review an incident with dual-admin rejection enforcement,
    race-condition locking via select_for_update, and cryptographic audit log appending.
    """
    permission_classes = [IsAdmin]

    def post(self, request, pk):
        serializer = ReviewActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        action = serializer.validated_data['action']
        reason = serializer.validated_data.get('reason', '')

        try:
            with transaction.atomic():
                # 1. Lock the incident row first; do not lock anything else beforehand.
                try:
                    incident = Incident.objects.select_for_update().get(pk=pk)
                except Incident.DoesNotExist:
                    return Response(
                        {"detail": "Incident not found."},
                        status=status.HTTP_404_NOT_FOUND,
                    )

                # 2. Decide using the LOCKED row's current status and fields
                if incident.status in ('Resolved', 'Rejected'):
                    return Response(
                        {"detail": "This report is already finalized."},
                        status=status.HTTP_409_CONFLICT,
                    )

                if action == 'approve':
                    incident.status = 'Resolved'
                    update_fields = ['status']
                    if incident.first_rejected_by is not None or incident.rejection_reason is not None:
                        incident.first_rejected_by = None
                        incident.rejection_reason = None
                        update_fields.extend(['first_rejected_by', 'rejection_reason'])

                elif action == 'request_more_info':
                    incident.status = 'Under Review'
                    update_fields = ['status']
                    if incident.first_rejected_by is not None or incident.rejection_reason is not None:
                        incident.first_rejected_by = None
                        incident.rejection_reason = None
                        update_fields.extend(['first_rejected_by', 'rejection_reason'])

                elif action == 'reject':
                    if incident.status in ('Pending', 'Under Review'):
                        incident.status = 'Pending Rejection'
                        incident.first_rejected_by = request.user
                        incident.rejection_reason = reason
                        update_fields = ['status', 'first_rejected_by', 'rejection_reason']
                    elif incident.status == 'Pending Rejection':
                        if request.user == incident.first_rejected_by:
                            return Response(
                                {"detail": "A different admin must give the second rejection."},
                                status=status.HTTP_409_CONFLICT,
                            )
                        incident.second_rejected_by = request.user
                        incident.status = 'Rejected'
                        # Keep rejection_reason as the first admin's reason
                        update_fields = ['status', 'second_rejected_by']
                    else:
                        return Response(
                            {"detail": "Incident cannot be rejected in its current state."},
                            status=status.HTTP_409_CONFLICT,
                        )

                # 3. Save incident only updating the changed fields
                incident.save(update_fields=update_fields)

                # 4. In the SAME atomic block, call append_review (lock order: incident first, then audit lock)
                append_review(
                    incident=incident,
                    admin=request.user,
                    action_taken=action,
                    reason_given=reason or "",
                )

                # 5. Formulate response payload
                if incident.status == 'Pending Rejection':
                    rejection_count = 1
                    message = "Rejection needs two admins - 1 of 2 so far."
                elif incident.status == 'Rejected':
                    rejection_count = 2
                    message = "Incident report rejected by two admins."
                elif incident.status == 'Resolved':
                    rejection_count = 0
                    message = "Incident report approved and resolved."
                elif incident.status == 'Under Review':
                    rejection_count = 0
                    message = "Incident report marked as under review requesting more info."
                else:
                    rejection_count = 0
                    message = "Incident review processed."

                return Response(
                    {
                        "incident_id": incident.id,
                        "status": incident.status,
                        "rejection_count": rejection_count,
                        "message": message,
                    },
                    status=status.HTTP_200_OK,
                )
        except DjangoValidationError as exc:
            if hasattr(exc, 'message_dict'):
                first_msg = next(iter(exc.message_dict.values()))[0]
            elif hasattr(exc, 'messages'):
                first_msg = exc.messages[0]
            else:
                first_msg = str(exc)
            return Response(
                {"detail": first_msg},
                status=status.HTTP_400_BAD_REQUEST,
            )
