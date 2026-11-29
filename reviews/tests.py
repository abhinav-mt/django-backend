from datetime import timedelta
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.db.models.deletion import ProtectedError
from django.test import SimpleTestCase, TestCase
from django.utils import timezone

from incidents.models import Incident
from reviews.admin import AdminReviewAdmin
from reviews.audit import GENESIS_HASH, append_review, compute_entry_hash
from reviews.models import AdminReview

User = get_user_model()


class AdminReviewModelUnitTestCase(SimpleTestCase):
    """
    Unit test suite for the AdminReview model.
    Validates model fields, foreign key configurations, choices,
    meta options, and string representations without requiring database access.
    """

    def setUp(self):
        # Create unsaved instances for in-memory model testing
        self.admin_user = User(id=1, username='admin_alice')
        self.incident = Incident(
            id=42,
            category='Safety Hazard',
            description='Broken handrail near stairwell B.',
            location_text='Building 3, Stairwell B',
            status='Pending',
            reported_by=self.admin_user,
        )

    def test_admin_review_instantiation_and_fields(self):
        """Verify AdminReview can be instantiated with all required fields."""
        review = AdminReview(
            id=101,
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='Handrail repaired by maintenance crew.',
            prev_hash='0' * 64,
            entry_hash='a' * 64,
        )

        self.assertEqual(review.incident, self.incident)
        self.assertEqual(review.incident.id, 42)
        self.assertEqual(review.admin, self.admin_user)
        self.assertEqual(review.admin.username, 'admin_alice')
        self.assertEqual(review.action_taken, 'approve')
        self.assertEqual(review.reason_given, 'Handrail repaired by maintenance crew.')
        self.assertEqual(review.prev_hash, '0' * 64)
        self.assertEqual(review.entry_hash, 'a' * 64)

    def test_str_representation(self):
        """Verify __str__ output matches the expected format."""
        review = AdminReview(
            id=102,
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='Looks good.',
            prev_hash='0' * 64,
            entry_hash='b' * 64,
        )

        expected_str = "Review for Incident #42 by admin_alice (approve)"
        self.assertEqual(str(review), expected_str)

    def test_foreign_key_configurations(self):
        """Verify incident and admin foreign keys have correct on_delete and related_name."""
        incident_field = AdminReview._meta.get_field('incident')
        admin_field = AdminReview._meta.get_field('admin')

        # Check model targets
        self.assertEqual(incident_field.remote_field.model, Incident)
        self.assertEqual(admin_field.remote_field.model, User)

        # Check PROTECT (not CASCADE) - records must never be silently deleted
        self.assertEqual(incident_field.remote_field.on_delete, models.PROTECT)
        self.assertEqual(admin_field.remote_field.on_delete, models.PROTECT)

        # Check reverse relationship names
        self.assertEqual(incident_field.remote_field.related_name, 'admin_reviews')
        self.assertEqual(admin_field.remote_field.related_name, 'admin_reviews')

    def test_action_taken_choices(self):
        """Verify ACTION_CHOICES contains only the three admin decision actions."""
        choices_dict = dict(AdminReview.ACTION_CHOICES)
        self.assertIn('approve', choices_dict)
        self.assertIn('request_more_info', choices_dict)
        self.assertIn('reject', choices_dict)
        # Old status-style choices must NOT be present
        self.assertNotIn('Under Review', choices_dict)
        self.assertNotIn('Pending Rejection', choices_dict)
        self.assertNotIn('Resolved', choices_dict)
        self.assertNotIn('Rejected', choices_dict)

    def test_meta_options(self):
        """Verify model ordering and verbose names in Meta."""
        self.assertEqual(AdminReview._meta.ordering, ['-reviewed_at'])
        self.assertEqual(AdminReview._meta.verbose_name, 'Admin Review')
        self.assertEqual(AdminReview._meta.verbose_name_plural, 'Admin Reviews')

    def test_reason_given_can_be_blank_or_null(self):
        """Verify reason_given field allows blank and null values."""
        reason_field = AdminReview._meta.get_field('reason_given')
        self.assertTrue(reason_field.blank)
        self.assertTrue(reason_field.null)

        review = AdminReview(
            id=103,
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given=None,
            prev_hash='0' * 64,
            entry_hash='c' * 64,
        )
        self.assertIsNone(review.reason_given)

    def test_action_taken_is_required(self):
        """Verify action_taken field does not allow blank."""
        action_field = AdminReview._meta.get_field('action_taken')
        self.assertFalse(action_field.blank)

    # --- clean() validation tests (no DB needed) ---

    def test_reject_with_empty_reason_fails_validation(self):
        """Rejecting without a reason must raise ValidationError."""
        review = AdminReview(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='reject',
            reason_given='',
            prev_hash='0' * 64,
            entry_hash='d' * 64,
        )
        with self.assertRaises(ValidationError):
            review.clean()

    def test_reject_with_whitespace_only_reason_fails_validation(self):
        """Rejecting with only whitespace in reason must raise ValidationError."""
        review = AdminReview(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='reject',
            reason_given='   ',
            prev_hash='0' * 64,
            entry_hash='e' * 64,
        )
        with self.assertRaises(ValidationError):
            review.clean()

    def test_reject_with_none_reason_fails_validation(self):
        """Rejecting with None reason must raise ValidationError."""
        review = AdminReview(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='reject',
            reason_given=None,
            prev_hash='0' * 64,
            entry_hash='f' * 64,
        )
        with self.assertRaises(ValidationError):
            review.clean()

    def test_approve_with_empty_reason_passes_validation(self):
        """Approving without a reason is allowed."""
        review = AdminReview(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='',
            prev_hash='0' * 64,
            entry_hash='g' * 64,
        )
        # Should not raise
        review.clean()

    def test_request_more_info_with_empty_reason_passes_validation(self):
        """'request_more_info' action without a reason is allowed."""
        review = AdminReview(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='request_more_info',
            reason_given=None,
            prev_hash='0' * 64,
            entry_hash='h' * 64,
        )
        # Should not raise
        review.clean()

    # --- Admin panel permission tests ---

    def test_admin_panel_has_add_permission_returns_false(self):
        admin_panel = AdminReviewAdmin(AdminReview, None)
        self.assertFalse(admin_panel.has_add_permission(request=None))

    def test_admin_panel_has_change_permission_returns_false(self):
        admin_panel = AdminReviewAdmin(AdminReview, None)
        self.assertFalse(admin_panel.has_change_permission(request=None))

    def test_admin_panel_has_delete_permission_returns_false(self):
        admin_panel = AdminReviewAdmin(AdminReview, None)
        self.assertFalse(admin_panel.has_delete_permission(request=None))

    def test_admin_panel_all_fields_readonly(self):
        """All model fields must appear in readonly_fields."""
        admin_panel = AdminReviewAdmin(AdminReview, None)
        expected = {'incident', 'admin', 'action_taken', 'reason_given', 'reviewed_at'}
        self.assertTrue(expected.issubset(set(admin_panel.readonly_fields)))


class AdminReviewIntegrationTestCase(TestCase):
    """
    Integration tests that require a real database.
    Tests PROTECT behaviour, insert-only enforcement, and validation via save().
    """

    def setUp(self):
        self.admin_user = User.objects.create_user(
            username='admin_bob',
            password='testpass123',
        )
        self.incident = Incident.objects.create(
            category='Fire Hazard',
            description='Blocked emergency exit.',
            location_text='Block A, Floor 2',
            status='Pending',
            reported_by=self.admin_user,
        )

    def _make_review(self, **kwargs):
        """Helper: create an AdminReview using append_review from reviews.audit."""
        defaults = dict(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='Looks fine.',
        )
        defaults.update(kwargs)
        return append_review(**defaults)

    # --- PROTECT tests ---

    def test_delete_incident_with_review_raises_protected_error(self):
        """Deleting an Incident that has an AdminReview must raise ProtectedError."""
        self._make_review()
        with self.assertRaises(ProtectedError):
            self.incident.delete()

    def test_delete_admin_user_with_review_raises_protected_error(self):
        """Deleting the admin User that has an AdminReview must raise ProtectedError."""
        self._make_review()
        with self.assertRaises(ProtectedError):
            self.admin_user.delete()

    # --- Insert-only enforcement tests ---

    def test_saving_existing_review_raises_permission_denied(self):
        """Calling save() on an already-saved AdminReview must raise PermissionDenied."""
        review = self._make_review()
        self.assertIsNotNone(review.pk)
        with self.assertRaises(PermissionDenied):
            review.save()

    def test_delete_on_review_instance_raises_permission_denied(self):
        """Calling delete() on an AdminReview instance must raise PermissionDenied."""
        review = self._make_review()
        with self.assertRaises(PermissionDenied):
            review.delete()

    # --- Validation via save() on new record ---

    def test_reject_with_empty_reason_fails_on_save(self):
        """Creating a new 'reject' review with no reason must fail via full_clean() in save()."""
        review = AdminReview(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='reject',
            reason_given='',
            prev_hash='0' * 64,
            entry_hash='1' * 64,
        )
        with self.assertRaises(ValidationError):
            review.save()

    def test_approve_with_empty_reason_saves_successfully(self):
        """Creating a new 'approve' review with no reason must succeed using append_review."""
        review = append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='',
        )
        self.assertIsNotNone(review.pk)
        self.assertEqual(review.action_taken, 'approve')
        self.assertEqual(review.reason_given, '')

    def test_invalid_action_taken_fails_validation(self):
        """An action_taken value not in ACTION_CHOICES must fail validation."""
        review = AdminReview(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='invalid_action',
            reason_given='Some reason.',
            prev_hash='0' * 64,
            entry_hash='1' * 64,
        )
        with self.assertRaises(ValidationError):
            review.full_clean()


class AuditLogTestCase(TestCase):
    """
    Test suite for hash-chain audit logging in reviews/audit.py.
    """

    def setUp(self):
        self.admin_user = User.objects.create_user(
            username='audit_admin',
            password='testpass123',
        )
        self.incident = Incident.objects.create(
            category='Security',
            description='Unauthorized access attempt.',
            location_text='Server Room B',
            status='Pending',
            reported_by=self.admin_user,
        )

    def test_compute_entry_hash_deterministic_and_input_sensitive(self):
        """
        2.a: compute_entry_hash returns the same value for the same inputs,
        and a different value if any one of prev_hash, incident_id, admin_id,
        action_taken, reason_given or reviewed_at changes.
        """
        base_time = timezone.now()
        base_hash = compute_entry_hash(
            prev_hash=GENESIS_HASH,
            incident_id=self.incident.id,
            admin_id=self.admin_user.id,
            action_taken='approve',
            reason_given='All verified',
            reviewed_at=base_time,
        )

        # Same inputs produce same hash
        same_hash = compute_entry_hash(
            prev_hash=GENESIS_HASH,
            incident_id=self.incident.id,
            admin_id=self.admin_user.id,
            action_taken='approve',
            reason_given='All verified',
            reviewed_at=base_time,
        )
        self.assertEqual(base_hash, same_hash)

        # Different prev_hash
        diff_prev = compute_entry_hash(
            prev_hash='1' * 64,
            incident_id=self.incident.id,
            admin_id=self.admin_user.id,
            action_taken='approve',
            reason_given='All verified',
            reviewed_at=base_time,
        )
        self.assertNotEqual(base_hash, diff_prev)

        # Different incident_id
        diff_incident = compute_entry_hash(
            prev_hash=GENESIS_HASH,
            incident_id=self.incident.id + 999,
            admin_id=self.admin_user.id,
            action_taken='approve',
            reason_given='All verified',
            reviewed_at=base_time,
        )
        self.assertNotEqual(base_hash, diff_incident)

        # Different admin_id
        diff_admin = compute_entry_hash(
            prev_hash=GENESIS_HASH,
            incident_id=self.incident.id,
            admin_id=self.admin_user.id + 999,
            action_taken='approve',
            reason_given='All verified',
            reviewed_at=base_time,
        )
        self.assertNotEqual(base_hash, diff_admin)

        # Different action_taken
        diff_action = compute_entry_hash(
            prev_hash=GENESIS_HASH,
            incident_id=self.incident.id,
            admin_id=self.admin_user.id,
            action_taken='reject',
            reason_given='All verified',
            reviewed_at=base_time,
        )
        self.assertNotEqual(base_hash, diff_action)

        # Different reason_given
        diff_reason = compute_entry_hash(
            prev_hash=GENESIS_HASH,
            incident_id=self.incident.id,
            admin_id=self.admin_user.id,
            action_taken='approve',
            reason_given='Completely different reason',
            reviewed_at=base_time,
        )
        self.assertNotEqual(base_hash, diff_reason)

        # Different reviewed_at
        diff_time = compute_entry_hash(
            prev_hash=GENESIS_HASH,
            incident_id=self.incident.id,
            admin_id=self.admin_user.id,
            action_taken='approve',
            reason_given='All verified',
            reviewed_at=base_time + timedelta(seconds=10),
        )
        self.assertNotEqual(base_hash, diff_time)

        # reason_given None is treated as empty string
        none_reason_hash = compute_entry_hash(
            prev_hash=GENESIS_HASH,
            incident_id=self.incident.id,
            admin_id=self.admin_user.id,
            action_taken='approve',
            reason_given=None,
            reviewed_at=base_time,
        )
        empty_reason_hash = compute_entry_hash(
            prev_hash=GENESIS_HASH,
            incident_id=self.incident.id,
            admin_id=self.admin_user.id,
            action_taken='approve',
            reason_given='',
            reviewed_at=base_time,
        )
        self.assertEqual(none_reason_hash, empty_reason_hash)

    def test_first_append_review_uses_genesis_hash(self):
        """
        2.b: The first append_review on an empty table uses prev_hash == GENESIS_HASH.
        """
        self.assertEqual(AdminReview.objects.count(), 0)
        review1 = append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='Initial approval',
        )
        self.assertEqual(review1.prev_hash, GENESIS_HASH)
        self.assertIsNotNone(review1.entry_hash)
        self.assertEqual(len(review1.entry_hash), 64)

    def test_second_append_review_prev_hash_equals_first_entry_hash(self):
        """
        2.c: The second append_review's prev_hash equals the first entry's entry_hash.
        """
        review1 = append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='First entry',
        )
        review2 = append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='request_more_info',
            reason_given='Second entry asking details',
        )
        self.assertEqual(review2.prev_hash, review1.entry_hash)

        # Also verify a third entry links to the second entry
        review3 = append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='Third entry',
        )
        self.assertEqual(review3.prev_hash, review2.entry_hash)

    def test_recomputing_hash_from_stored_fields_equals_entry_hash(self):
        """
        2.d: Recomputing compute_entry_hash from the stored fields of any saved row equals its stored entry_hash.
        """
        review = append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='Audited review',
        )
        # Fetch fresh instance from DB
        db_review = AdminReview.objects.get(pk=review.pk)
        recomputed = compute_entry_hash(
            prev_hash=db_review.prev_hash,
            incident_id=db_review.incident_id,
            admin_id=db_review.admin_id,
            action_taken=db_review.action_taken,
            reason_given=db_review.reason_given,
            reviewed_at=db_review.reviewed_at,
        )
        self.assertEqual(recomputed, db_review.entry_hash)

    def test_append_review_reject_with_empty_reason_raises_validation_error_and_creates_no_row(self):
        """
        2.e: append_review with action 'reject' and an empty reason raises a validation error and creates no row.
        """
        initial_count = AdminReview.objects.count()

        # Test empty string reason
        with self.assertRaises(ValidationError):
            append_review(
                incident=self.incident,
                admin=self.admin_user,
                action_taken='reject',
                reason_given='',
            )
        self.assertEqual(AdminReview.objects.count(), initial_count)

        # Test whitespace-only reason
        with self.assertRaises(ValidationError):
            append_review(
                incident=self.incident,
                admin=self.admin_user,
                action_taken='reject',
                reason_given='   ',
            )
        self.assertEqual(AdminReview.objects.count(), initial_count)

        # Test None reason
        with self.assertRaises(ValidationError):
            append_review(
                incident=self.incident,
                admin=self.admin_user,
                action_taken='reject',
                reason_given=None,
            )
        self.assertEqual(AdminReview.objects.count(), initial_count)

    def test_creating_admin_review_directly_with_empty_hashes_fails_validation(self):
        """
        2.f: Creating an AdminReview directly with empty prev_hash/entry_hash fails validation.
        """
        # Empty string prev_hash and entry_hash
        review_empty = AdminReview(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='Valid reason',
            prev_hash='',
            entry_hash='',
        )
        with self.assertRaises(ValidationError) as cm:
            review_empty.full_clean()
        self.assertIn('prev_hash', cm.exception.message_dict)
        self.assertIn('entry_hash', cm.exception.message_dict)

        # Omitted (empty) prev_hash and entry_hash
        review_omitted = AdminReview(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='Valid reason',
        )
        with self.assertRaises(ValidationError) as cm:
            review_omitted.full_clean()
        self.assertIn('prev_hash', cm.exception.message_dict)
        self.assertIn('entry_hash', cm.exception.message_dict)



import io
from django.core.management import call_command
from django.core.management.base import CommandError


class VerifyChainCommandTests(TestCase):
    """
    Test suite for the verify_chain management command (Task 24).
    Validates hash-chain integrity verification, detection of tampered content,
    deleted middle entries, and re-hash cover-up attempts.
    """

    def setUp(self):
        self.admin_user = User.objects.create_user(
            username='verifier_admin',
            password='testpass123',
        )
        self.incident = Incident.objects.create(
            category='Safety',
            description='Blocked stairwell',
            location_text='Tower 1, Stairwell C',
            status='Pending',
            reported_by=self.admin_user,
        )

    def test_verify_chain_empty_table(self):
        """Empty table: output contains 'all clear' and '0 records'."""
        self.assertEqual(AdminReview.objects.count(), 0)
        out = io.StringIO()
        call_command('verify_chain', stdout=out)
        output = out.getvalue()
        self.assertIn('all clear', output)
        self.assertIn('0 records', output)

    def test_verify_chain_three_valid_entries(self):
        """Create 3 entries with append_review(). Run verify_chain: output contains 'all clear' and '3 records'."""
        append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='First check',
        )
        append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='request_more_info',
            reason_given='Second check',
        )
        append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='Third check',
        )

        out = io.StringIO()
        call_command('verify_chain', stdout=out)
        output = out.getvalue()
        self.assertIn('all clear', output)
        self.assertIn('3 records', output)

    def test_verify_chain_tampered_middle_entry_content(self):
        """
        Tamper with the middle entry's content using
        AdminReview.objects.filter(pk=...).update(reason_given="changed").
        Assert CommandError is raised with a message containing that record's id and 'altered'.
        """
        r1 = append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='Entry 1',
        )
        r2 = append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='request_more_info',
            reason_given='Entry 2 original',
        )
        r3 = append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='Entry 3',
        )

        # Tamper directly using QuerySet.update to bypass model save() restrictions
        AdminReview.objects.filter(pk=r2.pk).update(reason_given="changed")

        out = io.StringIO()
        with self.assertRaises(CommandError) as cm:
            call_command('verify_chain', stdout=out)

        error_message = str(cm.exception)
        self.assertIn(f"record #{r2.pk}", error_message)
        self.assertIn("altered", error_message)
        self.assertIn("content does not match its hash", error_message)

    def test_verify_chain_deleted_middle_entry(self):
        """
        Delete the middle entry using AdminReview.objects.filter(pk=...).delete().
        Assert CommandError names the record that came after it (r3).
        """
        r1 = append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='Entry 1',
        )
        r2 = append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='request_more_info',
            reason_given='Entry 2 to delete',
        )
        r3 = append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='Entry 3',
        )

        # Delete middle entry using QuerySet.delete() to bypass model delete() restriction
        AdminReview.objects.filter(pk=r2.pk).delete()

        out = io.StringIO()
        with self.assertRaises(CommandError) as cm:
            call_command('verify_chain', stdout=out)

        error_message = str(cm.exception)
        self.assertIn(f"record #{r3.pk}", error_message)
        self.assertIn("altered", error_message)
        self.assertIn("chain link broken", error_message)

    def test_verify_chain_rehash_coverup(self):
        """
        Re-hash cover-up: tamper with the middle entry's content AND overwrite its
        entry_hash with a correctly recomputed value using compute_entry_hash, via .update().
        Assert the command still fails, at the NEXT record (link broken).
        """
        r1 = append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='Entry 1',
        )
        r2 = append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='request_more_info',
            reason_given='Entry 2 original',
        )
        r3 = append_review(
            incident=self.incident,
            admin=self.admin_user,
            action_taken='approve',
            reason_given='Entry 3',
        )

        # Attacker alters content of r2 AND updates entry_hash to match the altered content
        tampered_reason = "Altered reason to cover up findings"
        fake_hash = compute_entry_hash(
            prev_hash=r2.prev_hash,
            incident_id=r2.incident_id,
            admin_id=r2.admin_id,
            action_taken=r2.action_taken,
            reason_given=tampered_reason,
            reviewed_at=r2.reviewed_at,
        )
        AdminReview.objects.filter(pk=r2.pk).update(
            reason_given=tampered_reason,
            entry_hash=fake_hash,
        )

        out = io.StringIO()
        with self.assertRaises(CommandError) as cm:
            call_command('verify_chain', stdout=out)

        error_message = str(cm.exception)
        # Because r2's hash changed, r3's prev_hash (which recorded the old r2 entry_hash)
        # no longer matches r2's new entry_hash. Thus r3 fails the link check!
        self.assertIn(f"record #{r3.pk}", error_message)
        self.assertIn("altered", error_message)
        self.assertIn("chain link broken", error_message)



import unittest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework import status
from rest_framework.test import APIClient


class AdminReviewEndpointIntegrationTestCase(TestCase):
    """
    Integration test suite for the Admin Review endpoint:
    POST /api/reviews/incidents/<pk>/review/
    Validates RBAC (IsAdmin), validation rules, dual-admin rejection logic,
    clearing of rejection fields on approve/request_more_info, select_for_update locking,
    and audit log integrity.
    """

    def setUp(self):
        self.client = APIClient()
        self.admin_a = User.objects.create_user(
            username='admin_alpha',
            password='securepassword123',
            role='admin',
        )
        self.admin_b = User.objects.create_user(
            username='admin_bravo',
            password='securepassword123',
            role='admin',
        )
        self.student = User.objects.create_user(
            username='student_user',
            password='securepassword123',
            role='student',
        )
        self.incident = Incident.objects.create(
            category='Safety Hazard',
            description='Exposed electrical wiring near lab entry',
            location_text='Science Block, 1st Floor',
            status='Pending',
            reported_by=self.student,
            is_anonymous=False,
        )

    def _review_url(self, incident_id):
        return f'/api/reviews/incidents/{incident_id}/review/'

    def test_unauthenticated_and_student_requests_denied(self):
        """Student and unauthenticated requests get 403/401; no AdminReview row is created."""
        initial_reviews = AdminReview.objects.count()
        url = self._review_url(self.incident.id)

        # 1. Unauthenticated request
        res_anon = self.client.post(url, {'action': 'approve'}, format='json')
        self.assertIn(res_anon.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])
        self.assertEqual(AdminReview.objects.count(), initial_reviews)

        # 2. Student authenticated request
        self.client.force_authenticate(user=self.student)
        res_student = self.client.post(url, {'action': 'approve'}, format='json')
        self.assertEqual(res_student.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(AdminReview.objects.count(), initial_reviews)

        # Incident status must remain untouched
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, 'Pending')

    def test_approve_sets_resolved_and_writes_audit_row(self):
        """approve sets 'Resolved' and writes one audit row with action 'approve'."""
        self.client.force_authenticate(user=self.admin_a)
        res = self.client.post(
            self._review_url(self.incident.id),
            {'action': 'approve', 'reason': 'Electrician dispatched and fixed'},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['incident_id'], self.incident.id)
        self.assertEqual(res.data['status'], 'Resolved')
        self.assertEqual(res.data['rejection_count'], 0)
        self.assertNotIn('reported_by', res.data)

        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, 'Resolved')

        # Check audit entry
        review = AdminReview.objects.filter(incident=self.incident).first()
        self.assertIsNotNone(review)
        self.assertEqual(review.action_taken, 'approve')
        self.assertEqual(review.admin, self.admin_a)
        self.assertEqual(review.reason_given, 'Electrician dispatched and fixed')

    def test_request_more_info_sets_under_review(self):
        """request_more_info sets 'Under Review'."""
        self.client.force_authenticate(user=self.admin_a)
        res = self.client.post(
            self._review_url(self.incident.id),
            {'action': 'request_more_info', 'reason': 'Please send clear photo'},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['status'], 'Under Review')
        self.assertEqual(res.data['rejection_count'], 0)

        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, 'Under Review')

        review = AdminReview.objects.filter(incident=self.incident).first()
        self.assertIsNotNone(review)
        self.assertEqual(review.action_taken, 'request_more_info')

    def test_reject_without_reason_returns_400_and_changes_nothing(self):
        """reject without a reason returns 400 and changes nothing."""
        self.client.force_authenticate(user=self.admin_a)
        initial_reviews = AdminReview.objects.count()

        # Omitted reason
        res1 = self.client.post(
            self._review_url(self.incident.id),
            {'action': 'reject'},
            format='json',
        )
        self.assertEqual(res1.status_code, status.HTTP_400_BAD_REQUEST)

        # Blank string reason
        res2 = self.client.post(
            self._review_url(self.incident.id),
            {'action': 'reject', 'reason': '   '},
            format='json',
        )
        self.assertEqual(res2.status_code, status.HTTP_400_BAD_REQUEST)

        # Incident and audit row count remain unchanged
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, 'Pending')
        self.assertIsNone(self.incident.first_rejected_by)
        self.assertEqual(AdminReview.objects.count(), initial_reviews)

    def test_first_reject_sets_pending_rejection(self):
        """First reject (admin A) -> 'Pending Rejection', first_rejected_by == A, rejection_count 1."""
        self.client.force_authenticate(user=self.admin_a)
        res = self.client.post(
            self._review_url(self.incident.id),
            {'action': 'reject', 'reason': 'Not on campus grounds'},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['status'], 'Pending Rejection')
        self.assertEqual(res.data['rejection_count'], 1)
        self.assertIn('1 of 2', res.data['message'])

        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, 'Pending Rejection')
        self.assertEqual(self.incident.first_rejected_by, self.admin_a)
        self.assertIsNone(self.incident.second_rejected_by)
        self.assertEqual(self.incident.rejection_reason, 'Not on campus grounds')

    def test_second_reject_by_same_admin_returns_409(self):
        """Second reject by the SAME admin A -> 409 and the incident is unchanged."""
        # First rejection by Admin A
        self.client.force_authenticate(user=self.admin_a)
        self.client.post(
            self._review_url(self.incident.id),
            {'action': 'reject', 'reason': 'First rejection'},
            format='json',
        )
        initial_reviews = AdminReview.objects.count()

        # Second rejection attempt by SAME Admin A
        res = self.client.post(
            self._review_url(self.incident.id),
            {'action': 'reject', 'reason': 'Trying to confirm my own rejection'},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(res.data['detail'], 'A different admin must give the second rejection.')

        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, 'Pending Rejection')
        self.assertEqual(self.incident.first_rejected_by, self.admin_a)
        self.assertIsNone(self.incident.second_rejected_by)
        self.assertEqual(self.incident.rejection_reason, 'First rejection')
        self.assertEqual(AdminReview.objects.count(), initial_reviews)

    def test_second_reject_by_different_admin_sets_rejected(self):
        """Second reject by admin B -> 'Rejected', second_rejected_by == B, rejection_count 2."""
        # First rejection by Admin A
        self.client.force_authenticate(user=self.admin_a)
        self.client.post(
            self._review_url(self.incident.id),
            {'action': 'reject', 'reason': 'First rejection by Admin A'},
            format='json',
        )

        # Second rejection by Admin B
        self.client.force_authenticate(user=self.admin_b)
        res = self.client.post(
            self._review_url(self.incident.id),
            {'action': 'reject', 'reason': 'Second rejection concurring with Admin A'},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data['status'], 'Rejected')
        self.assertEqual(res.data['rejection_count'], 2)

        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, 'Rejected')
        self.assertEqual(self.incident.first_rejected_by, self.admin_a)
        self.assertEqual(self.incident.second_rejected_by, self.admin_b)
        # Keeps first admin's reason in incident model
        self.assertEqual(self.incident.rejection_reason, 'First rejection by Admin A')

        # Verify both audit rows were written in order
        reviews = list(AdminReview.objects.filter(incident=self.incident).order_by('id'))
        self.assertEqual(len(reviews), 2)
        self.assertEqual(reviews[0].admin, self.admin_a)
        self.assertEqual(reviews[1].admin, self.admin_b)
        self.assertEqual(reviews[1].reason_given, 'Second rejection concurring with Admin A')

    def test_any_action_on_finalized_incident_returns_409(self):
        """Any action on a 'Resolved' or 'Rejected' incident -> 409."""
        self.client.force_authenticate(user=self.admin_a)

        # 1. Resolved incident
        inc_resolved = Incident.objects.create(
            category='Safety',
            description='Already resolved',
            location_text='Building B',
            status='Resolved',
            reported_by=self.student,
        )
        for act in ['approve', 'request_more_info', 'reject']:
            res = self.client.post(
                self._review_url(inc_resolved.id),
                {'action': act, 'reason': 'Action on resolved report'},
                format='json',
            )
            self.assertEqual(res.status_code, status.HTTP_409_CONFLICT)
            self.assertEqual(res.data['detail'], 'This report is already finalized.')

        # 2. Rejected incident
        inc_rejected = Incident.objects.create(
            category='Safety',
            description='Already rejected',
            location_text='Building C',
            status='Rejected',
            reported_by=self.student,
            first_rejected_by=self.admin_a,
            second_rejected_by=self.admin_b,
        )
        for act in ['approve', 'request_more_info', 'reject']:
            res = self.client.post(
                self._review_url(inc_rejected.id),
                {'action': act, 'reason': 'Action on rejected report'},
                format='json',
            )
            self.assertEqual(res.status_code, status.HTTP_409_CONFLICT)
            self.assertEqual(res.data['detail'], 'This report is already finalized.')

    def test_approve_on_pending_rejection_returns_409_and_leaves_unchanged(self):
        """Approve on a Pending Rejection incident returns 409 and leaves status, first_rejected_by, and AdminReview count unchanged."""
        self.incident.status = 'Pending Rejection'
        self.incident.first_rejected_by = self.admin_a
        self.incident.rejection_reason = 'Initially questioned'
        self.incident.save()
        initial_reviews = AdminReview.objects.count()

        self.client.force_authenticate(user=self.admin_b)
        res = self.client.post(
            self._review_url(self.incident.id),
            {'action': 'approve', 'reason': 'Verified valid on second inspection'},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(
            res.data['detail'],
            'A pending rejection can only be finished by a second admin rejecting it.',
        )

        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, 'Pending Rejection')
        self.assertEqual(self.incident.first_rejected_by, self.admin_a)
        self.assertEqual(self.incident.rejection_reason, 'Initially questioned')
        self.assertEqual(AdminReview.objects.count(), initial_reviews)

    def test_request_more_info_on_pending_rejection_returns_409_and_leaves_unchanged(self):
        """request_more_info on a Pending Rejection incident returns 409 and leaves status, first_rejected_by, and AdminReview count unchanged."""
        self.incident.status = 'Pending Rejection'
        self.incident.first_rejected_by = self.admin_a
        self.incident.rejection_reason = 'Initially questioned'
        self.incident.save()
        initial_reviews = AdminReview.objects.count()

        self.client.force_authenticate(user=self.admin_b)
        res = self.client.post(
            self._review_url(self.incident.id),
            {'action': 'request_more_info', 'reason': 'Need more evidence before deciding'},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(
            res.data['detail'],
            'A pending rejection can only be finished by a second admin rejecting it.',
        )

        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, 'Pending Rejection')
        self.assertEqual(self.incident.first_rejected_by, self.admin_a)
        self.assertEqual(self.incident.rejection_reason, 'Initially questioned')
        self.assertEqual(AdminReview.objects.count(), initial_reviews)

    def test_approve_and_request_more_info_work_from_pending_and_under_review(self):
        """approve and request_more_info still work from Pending and Under Review."""
        self.client.force_authenticate(user=self.admin_a)

        # 1. Pending -> request_more_info -> Under Review
        res1 = self.client.post(
            self._review_url(self.incident.id),
            {'action': 'request_more_info', 'reason': 'Need photo'},
            format='json',
        )
        self.assertEqual(res1.status_code, status.HTTP_200_OK)
        self.assertEqual(res1.data['status'], 'Under Review')
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, 'Under Review')

        # 2. Under Review -> request_more_info -> Under Review
        res2 = self.client.post(
            self._review_url(self.incident.id),
            {'action': 'request_more_info', 'reason': 'Still need clearer photo'},
            format='json',
        )
        self.assertEqual(res2.status_code, status.HTTP_200_OK)
        self.assertEqual(res2.data['status'], 'Under Review')

        # 3. Under Review -> approve -> Resolved
        res3 = self.client.post(
            self._review_url(self.incident.id),
            {'action': 'approve', 'reason': 'Photo received and verified'},
            format='json',
        )
        self.assertEqual(res3.status_code, status.HTTP_200_OK)
        self.assertEqual(res3.data['status'], 'Resolved')
        self.incident.refresh_from_db()
        self.assertEqual(self.incident.status, 'Resolved')

        # 4. Pending -> approve -> Resolved
        inc_pending = Incident.objects.create(
            category='Maintenance',
            description='Broken door lock',
            location_text='Block C',
            status='Pending',
            reported_by=self.student,
        )
        res4 = self.client.post(
            self._review_url(inc_pending.id),
            {'action': 'approve', 'reason': 'Lock replaced'},
            format='json',
        )
        self.assertEqual(res4.status_code, status.HTTP_200_OK)
        self.assertEqual(res4.data['status'], 'Resolved')
        inc_pending.refresh_from_db()
        self.assertEqual(inc_pending.status, 'Resolved')

    def test_unknown_incident_id_returns_404(self):
        """Unknown incident id -> 404."""
        self.client.force_authenticate(user=self.admin_a)
        res = self.client.post(
            self._review_url(999999),
            {'action': 'approve'},
            format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(res.data['detail'], 'Incident not found.')

    def test_sequence_of_actions_verify_chain_all_clear(self):
        """After a sequence of actions, python manage.py verify_chain (call_command) still prints 'all clear'."""
        inc2 = Incident.objects.create(
            category='Noise',
            description='Noise in dorms',
            location_text='Dorm 3',
            status='Pending',
            reported_by=self.student,
        )
        inc3 = Incident.objects.create(
            category='Maintenance',
            description='Water leak',
            location_text='Basement',
            status='Pending',
            reported_by=self.student,
        )

        self.client.force_authenticate(user=self.admin_a)
        self.client.post(self._review_url(self.incident.id), {'action': 'approve'}, format='json')
        self.client.post(self._review_url(inc2.id), {'action': 'reject', 'reason': 'Not university property'}, format='json')

        self.client.force_authenticate(user=self.admin_b)
        self.client.post(self._review_url(inc2.id), {'action': 'reject', 'reason': 'Confirmed non-campus area'}, format='json')
        self.client.post(self._review_url(inc3.id), {'action': 'request_more_info', 'reason': 'Specify exact room number'}, format='json')

        out = io.StringIO()
        call_command('verify_chain', stdout=out)
        output = out.getvalue()
        self.assertIn('all clear', output)
        self.assertIn('4 records', output)

    @unittest.skipUnless(connection.vendor == 'postgresql', "PostgreSQL required for select_for_update lock verification")
    def test_select_for_update_lock_used(self):
        """Lock test: use CaptureQueriesContext and assert a query containing 'FOR UPDATE' ran during a review call."""
        self.client.force_authenticate(user=self.admin_a)
        with CaptureQueriesContext(connection) as ctx:
            res = self.client.post(
                self._review_url(self.incident.id),
                {'action': 'approve', 'reason': 'Locked and approved'},
                format='json',
            )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        for_update_queries = [
            q['sql'] for q in ctx.captured_queries if 'FOR UPDATE' in q['sql'].upper()
        ]
        self.assertTrue(len(for_update_queries) > 0, "Expected at least one query containing 'FOR UPDATE'.")
