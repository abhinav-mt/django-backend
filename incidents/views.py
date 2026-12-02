from datetime import timedelta, timezone as dt_timezone

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import generics
from rest_framework.exceptions import ValidationError
from accounts.permissions import IsStudent
from .models import Incident
from .permissions import IsAdmin, AdminIncidentQuerysetMixin
from .serializers import IncidentSerializer, AdminIncidentSerializer
from .throttles import IncidentCreateThrottle


class IncidentListCreateView(generics.ListCreateAPIView):
    serializer_class = IncidentSerializer
    permission_classes = [IsStudent]

    def get_throttles(self):
        if self.request and self.request.method == 'POST':
            return [IncidentCreateThrottle()]
        return []

    def get_queryset(self):
        return Incident.objects.filter(reported_by=self.request.user).order_by('-created_at')

    def perform_create(self, serializer):
        serializer.save(reported_by=self.request.user, status='Pending')


class AdminIncidentListView(AdminIncidentQuerysetMixin, generics.ListAPIView):
    """
    Admin-only endpoint to list all campus incidents (Task 19).
    Admins see all reports from all students, ordered newest first.
    Students, management, and unauthenticated users are denied.
    """
    serializer_class = AdminIncidentSerializer
    permission_classes = [IsAdmin]

    def _parse_updated_after(self, raw_value):
        if not raw_value.strip():
            raise ValidationError({"detail": "updated_after must be an ISO 8601 timestamp."})
        try:
            parsed_dt = parse_datetime(raw_value)
        except ValueError:
            parsed_dt = None
        if parsed_dt is None:
            raise ValidationError({"detail": "updated_after must be an ISO 8601 timestamp."})
        if timezone.is_naive(parsed_dt):
            parsed_dt = timezone.make_aware(parsed_dt, dt_timezone.utc)
        return parsed_dt - timedelta(seconds=10)

    def get_queryset(self):
        queryset = super().get_queryset()
        cutoff = getattr(self, '_updated_after_cutoff', None)
        request = getattr(self, 'request', None)
        if cutoff is None and request is not None:
            raw_updated_after = request.query_params.get('updated_after')
            if raw_updated_after is not None:
                cutoff = self._parse_updated_after(raw_updated_after)
        if cutoff is not None:
            return queryset.filter(updated_at__gt=cutoff)
        return queryset

    def list(self, request, *args, **kwargs):
        server_time = timezone.now().astimezone(dt_timezone.utc).isoformat().replace('+00:00', 'Z')
        raw_updated_after = request.query_params.get('updated_after')
        self._updated_after_cutoff = (
            self._parse_updated_after(raw_updated_after)
            if raw_updated_after is not None
            else None
        )
        response = super().list(request, *args, **kwargs)
        response['X-Server-Time'] = server_time
        return response


class AdminIncidentDetailView(AdminIncidentQuerysetMixin, generics.RetrieveAPIView):
    """
    Admin-only endpoint to retrieve any specific campus incident by ID (Task 19).
    """
    serializer_class = AdminIncidentSerializer
    permission_classes = [IsAdmin]
