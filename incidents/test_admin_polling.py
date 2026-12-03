from datetime import timedelta, timezone as dt_timezone

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import User, UserToken
from incidents.models import Incident
from incidents.serializers import IncidentSerializer


class AdminIncidentPollingTestCase(TestCase):
    """
    Tests for polling support on GET /api/incidents/admin/ (Task 27).
    """

    def setUp(self):
        self.list_url = reverse('admin-incident-list')

        self.admin = User.objects.create_user(
            username='poll_admin',
            password='testpassword123',
            role='admin',
            is_active=True,
        )
        self.student = User.objects.create_user(
            username='poll_student',
            password='testpassword123',
            role='student',
            is_active=True,
        )
        self.mgmt = User.objects.create_user(
            username='poll_mgmt',
            password='testpassword123',
            role='management',
            is_active=True,
        )

        self.admin_token = UserToken.objects.create(user=self.admin)
        self.student_token = UserToken.objects.create(user=self.student)
        self.mgmt_token = UserToken.objects.create(user=self.mgmt)

        self.inc_old = Incident.objects.create(
            category='Theft',
            description='Bike missing near library',
            location_text='Central Library',
            reported_by=self.student,
            status='Pending',
            is_anonymous=False,
        )
        self.inc_new = Incident.objects.create(
            category='Safety Hazard',
            description='Broken streetlight near hostel',
            location_text='Hostel 1 Path',
            reported_by=self.student,
            status='Pending',
            is_anonymous=True,
        )

    def _client_with_token(self, token=None):
        client = APIClient()
        if token is not None:
            client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')
        return client

    def _results_from(self, response):
        return response.data if isinstance(response.data, list) else response.data.get('results', [])

    def test_no_updated_after_returns_all_incidents_and_server_time_header(self):
        old_time = timezone.now() - timedelta(hours=1)
        Incident.objects.filter(pk=self.inc_old.pk).update(updated_at=old_time)

        client = self._client_with_token(self.admin_token)
        response = client.get(self.list_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('X-Server-Time', response)
        parsed_server_time = parse_datetime(response['X-Server-Time'])
        self.assertIsNotNone(parsed_server_time)
        self.assertFalse(timezone.is_naive(parsed_server_time))

        results = self._results_from(response)
        returned_ids = {item['id'] for item in results}
        self.assertEqual(returned_ids, {self.inc_old.id, self.inc_new.id})
        for item in results:
            self.assertIn('updated_at', item)

    def test_updated_after_returns_only_changed_incidents(self):
        old_time = timezone.now() - timedelta(minutes=5)
        Incident.objects.filter(pk=self.inc_old.pk).update(updated_at=old_time)

        poll_time = timezone.now().astimezone(dt_timezone.utc).isoformat().replace('+00:00', 'Z')
        client = self._client_with_token(self.admin_token)
        response = client.get(self.list_url, {'updated_after': poll_time})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('X-Server-Time', response)

        results = self._results_from(response)
        returned_ids = [item['id'] for item in results]
        self.assertIn(self.inc_new.id, returned_ids)
        self.assertNotIn(self.inc_old.id, returned_ids)

    def test_updated_after_includes_10_second_overlap_window(self):
        now = timezone.now()
        Incident.objects.filter(pk=self.inc_old.pk).update(updated_at=now - timedelta(minutes=5))
        Incident.objects.filter(pk=self.inc_new.pk).update(updated_at=now - timedelta(seconds=5))

        poll_time = now.astimezone(dt_timezone.utc).isoformat().replace('+00:00', 'Z')
        client = self._client_with_token(self.admin_token)
        response = client.get(self.list_url, {'updated_after': poll_time})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        returned_ids = [item['id'] for item in self._results_from(response)]
        self.assertEqual(returned_ids, [self.inc_new.id])

    def test_admin_review_makes_incident_appear_in_next_poll(self):
        past_time = timezone.now() - timedelta(minutes=5)
        Incident.objects.filter(pk__in=[self.inc_old.pk, self.inc_new.pk]).update(updated_at=past_time)

        client = self._client_with_token(self.admin_token)
        initial_res = client.get(self.list_url)
        self.assertEqual(initial_res.status_code, status.HTTP_200_OK)
        server_time = initial_res['X-Server-Time']

        empty_poll = client.get(self.list_url, {'updated_after': server_time})
        self.assertEqual(empty_poll.status_code, status.HTTP_200_OK)
        self.assertEqual(self._results_from(empty_poll), [])

        review_url = reverse('admin-review-create', kwargs={'pk': self.inc_new.pk})
        review_res = client.post(
            review_url,
            {'action': 'approve', 'reason': 'Fixed by maintenance'},
            format='json',
        )
        self.assertEqual(review_res.status_code, status.HTTP_200_OK)

        next_poll = client.get(f'{self.list_url}?updated_after={server_time}')
        self.assertEqual(next_poll.status_code, status.HTTP_200_OK)
        self.assertIn('X-Server-Time', next_poll)

        results = self._results_from(next_poll)
        self.assertEqual([item['id'] for item in results], [self.inc_new.id])
        self.assertEqual(results[0]['status'], 'Resolved')

    def test_student_token_gets_403_and_no_token_gets_401(self):
        student_client = self._client_with_token(self.student_token)
        student_res = student_client.get(self.list_url)
        self.assertEqual(student_res.status_code, status.HTTP_403_FORBIDDEN)

        student_poll_res = student_client.get(
            self.list_url, {'updated_after': '2026-01-01T00:00:00Z'}
        )
        self.assertEqual(student_poll_res.status_code, status.HTTP_403_FORBIDDEN)

        mgmt_client = self._client_with_token(self.mgmt_token)
        mgmt_res = mgmt_client.get(self.list_url)
        self.assertEqual(mgmt_res.status_code, status.HTTP_403_FORBIDDEN)

        anon_client = self._client_with_token(None)
        anon_res = anon_client.get(self.list_url)
        self.assertEqual(anon_res.status_code, status.HTTP_401_UNAUTHORIZED)

        anon_poll_res = anon_client.get(
            self.list_url, {'updated_after': '2026-01-01T00:00:00Z'}
        )
        self.assertEqual(anon_poll_res.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_invalid_updated_after_returns_400(self):
        client = self._client_with_token(self.admin_token)
        for bad_value in ('not-a-timestamp', '2026-13-45T00:00:00Z', ''):
            response = client.get(self.list_url, {'updated_after': bad_value})
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertEqual(
                response.data,
                {'detail': 'updated_after must be an ISO 8601 timestamp.'},
            )

    def test_admin_detail_includes_updated_at_and_preserves_anonymity(self):
        client = self._client_with_token(self.admin_token)
        detail_url = reverse('admin-incident-detail', kwargs={'pk': self.inc_new.pk})
        response = client.get(detail_url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('updated_at', response.data)
        self.assertIsNone(response.data['reported_by'])
        self.assertEqual(response.data['reporter_username'], 'Anonymous Student')
        self.assertNotIn('updated_at', IncidentSerializer.Meta.fields)
