from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import UserToken

User = get_user_model()


class UserManagementEndpointTestCase(TestCase):
    """
    Tests for Management-only user listing and creation on /api/auth/users/.
    """

    def setUp(self):
        self.users_url = reverse('user-list-create')
        self.login_url = reverse('login')

        self.mgmt_user = User.objects.create_user(
            username='mgmt_alice',
            password='MgmtPassword123!',
            role='management',
            first_name='Alice Mgmt',
        )
        self.admin_user = User.objects.create_user(
            username='admin_bob',
            password='AdminPassword123!',
            role='admin',
            first_name='Bob Admin',
        )
        self.student_user = User.objects.create_user(
            username='student_carol',
            password='StudentPassword123!',
            role='student',
            first_name='Carol Student',
        )

        self.mgmt_token = UserToken.objects.create(user=self.mgmt_user)
        self.admin_token = UserToken.objects.create(user=self.admin_user)
        self.student_token = UserToken.objects.create(user=self.student_user)

    def _client_with_token(self, token=None):
        client = APIClient()
        if token is not None:
            client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')
        return client

    def test_management_can_create_student_and_admin_with_hashed_password(self):
        client = self._client_with_token(self.mgmt_token)

        student_payload = {
            'username': 'new_student',
            'password': 'StrongStudentPass99!',
            'role': 'student',
            'full_name': 'New Student',
            'email': 'new_student@example.com',
        }
        res_student = client.post(self.users_url, student_payload, format='json')
        self.assertEqual(res_student.status_code, status.HTTP_201_CREATED)
        self.assertNotIn('password', res_student.data)
        self.assertEqual(res_student.data['username'], 'new_student')
        self.assertEqual(res_student.data['full_name'], 'New Student')
        self.assertEqual(res_student.data['role'], 'student')
        self.assertTrue(res_student.data['is_active'])
        self.assertIn('id', res_student.data)
        self.assertIn('date_joined', res_student.data)

        created_student = User.objects.get(pk=res_student.data['id'])
        self.assertEqual(created_student.first_name, 'New Student')
        self.assertEqual(created_student.email, 'new_student@example.com')
        self.assertNotEqual(created_student.password, 'StrongStudentPass99!')
        self.assertTrue(created_student.check_password('StrongStudentPass99!'))

        admin_payload = {
            'username': 'new_admin',
            'password': 'StrongAdminPass99!',
            'role': 'admin',
            'full_name': 'New Admin',
        }
        res_admin = client.post(self.users_url, admin_payload, format='json')
        self.assertEqual(res_admin.status_code, status.HTTP_201_CREATED)
        self.assertNotIn('password', res_admin.data)
        self.assertEqual(res_admin.data['username'], 'new_admin')
        self.assertEqual(res_admin.data['full_name'], 'New Admin')
        self.assertEqual(res_admin.data['role'], 'admin')
        self.assertTrue(res_admin.data['is_active'])

        created_admin = User.objects.get(pk=res_admin.data['id'])
        self.assertNotEqual(created_admin.password, 'StrongAdminPass99!')
        self.assertTrue(created_admin.check_password('StrongAdminPass99!'))

    def test_created_users_can_log_in(self):
        mgmt_client = self._client_with_token(self.mgmt_token)
        create_res = mgmt_client.post(
            self.users_url,
            {
                'username': 'login_ready_user',
                'password': 'ValidLoginPass123!',
                'role': 'student',
                'full_name': 'Login Ready',
            },
            format='json',
        )
        self.assertEqual(create_res.status_code, status.HTTP_201_CREATED)

        anon_client = APIClient()
        login_res = anon_client.post(
            self.login_url,
            {
                'username': 'login_ready_user',
                'password': 'ValidLoginPass123!',
            },
            format='json',
        )
        self.assertEqual(login_res.status_code, status.HTTP_200_OK)
        self.assertIn('token', login_res.data)
        self.assertEqual(login_res.data['role'], 'student')

    def test_admin_and_student_tokens_get_403_and_no_token_gets_401(self):
        payload = {
            'username': 'blocked_user',
            'password': 'StrongBlockedPass99!',
            'role': 'student',
        }

        for token in (self.admin_token, self.student_token):
            client = self._client_with_token(token)
            get_res = client.get(self.users_url)
            post_res = client.post(self.users_url, payload, format='json')
            self.assertEqual(get_res.status_code, status.HTTP_403_FORBIDDEN)
            self.assertEqual(post_res.status_code, status.HTTP_403_FORBIDDEN)

        anon_client = self._client_with_token(None)
        anon_get = anon_client.get(self.users_url)
        anon_post = anon_client.post(self.users_url, payload, format='json')
        self.assertEqual(anon_get.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(anon_post.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertFalse(User.objects.filter(username='blocked_user').exists())

    def test_invalid_token_gets_401_on_existing_endpoints(self):
        client = self._client_with_token(None)
        client.credentials(HTTP_AUTHORIZATION='Token ' + 'f' * 64)

        get_res = client.get(self.users_url)
        post_res = client.post(
            self.users_url,
            {
                'username': 'blocked_invalid_token_user',
                'password': 'StrongBlockedPass99!',
                'role': 'student',
            },
            format='json',
        )
        logout_res = client.post(reverse('logout'))

        self.assertEqual(get_res.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(post_res.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(logout_res.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertFalse(User.objects.filter(username='blocked_invalid_token_user').exists())

    def test_management_and_invalid_roles_rejected_with_400(self):
        client = self._client_with_token(self.mgmt_token)
        initial_count = User.objects.count()

        for bad_role in ('management', 'superadmin', 'moderator', ''):
            res = client.post(
                self.users_url,
                {
                    'username': f'bad_role_{bad_role or "empty"}',
                    'password': 'StrongPassword123!',
                    'role': bad_role,
                },
                format='json',
            )
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn('role', res.data)
            self.assertIn('Role must be student or admin.', str(res.data['role'][0]))

        self.assertEqual(User.objects.count(), initial_count)

    def test_duplicate_username_case_insensitive_returns_400(self):
        client = self._client_with_token(self.mgmt_token)
        initial_count = User.objects.count()

        for dup_name in ('student_carol', 'STUDENT_CAROL', 'Student_Carol'):
            res = client.post(
                self.users_url,
                {
                    'username': dup_name,
                    'password': 'StrongUniquePass123!',
                    'role': 'student',
                },
                format='json',
            )
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn('username', res.data)

        self.assertEqual(User.objects.count(), initial_count)

    def test_weak_password_returns_400(self):
        client = self._client_with_token(self.mgmt_token)
        initial_count = User.objects.count()

        for weak_pw in ('123456', 'password'):
            res = client.post(
                self.users_url,
                {
                    'username': 'weak_pw_user',
                    'password': weak_pw,
                    'role': 'student',
                },
                format='json',
            )
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn('password', res.data)

        self.assertEqual(User.objects.count(), initial_count)

    def test_list_returns_only_students_and_admins_newest_first_and_filters_by_role(self):
        now = timezone.now()
        User.objects.filter(pk=self.student_user.pk).update(date_joined=now - timedelta(hours=2))
        User.objects.filter(pk=self.admin_user.pk).update(date_joined=now - timedelta(hours=1))

        client = self._client_with_token(self.mgmt_token)
        res_all = client.get(self.users_url)
        self.assertEqual(res_all.status_code, status.HTTP_200_OK)
        self.assertIsInstance(res_all.data, list)

        usernames = [item['username'] for item in res_all.data]
        self.assertEqual(usernames, ['admin_bob', 'student_carol'])
        self.assertNotIn('mgmt_alice', usernames)
        for item in res_all.data:
            self.assertNotIn('password', item)
            self.assertIn('id', item)
            self.assertIn('full_name', item)
            self.assertIn('role', item)
            self.assertIn('is_active', item)
            self.assertIn('date_joined', item)

        res_students = client.get(self.users_url, {'role': 'student'})
        self.assertEqual(res_students.status_code, status.HTTP_200_OK)
        self.assertEqual([item['username'] for item in res_students.data], ['student_carol'])

        res_admins = client.get(self.users_url, {'role': 'admin'})
        self.assertEqual(res_admins.status_code, status.HTTP_200_OK)
        self.assertEqual([item['username'] for item in res_admins.data], ['admin_bob'])

    def test_invalid_role_filter_returns_400(self):
        client = self._client_with_token(self.mgmt_token)

        for bad_filter in ('management', 'invalid', ''):
            res = client.get(self.users_url, {'role': bad_filter})
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertEqual(res.data, {'detail': 'role must be student or admin.'})

    def test_username_with_space_returns_400_and_valid_punctuation_succeeds(self):
        client = self._client_with_token(self.mgmt_token)
        initial_count = User.objects.count()

        bad_res = client.post(
            self.users_url,
            {
                'username': 'student one',
                'password': 'StrongPassword123!',
                'role': 'student',
            },
            format='json',
        )
        self.assertEqual(bad_res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('username', bad_res.data)
        self.assertEqual(User.objects.count(), initial_count)

        ok_res = client.post(
            self.users_url,
            {
                'username': 'student.one_1',
                'password': 'StrongPassword123!',
                'role': 'student',
            },
            format='json',
        )
        self.assertEqual(ok_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(ok_res.data['username'], 'student.one_1')
