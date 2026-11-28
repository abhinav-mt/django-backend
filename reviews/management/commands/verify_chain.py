"""
Management command to verify the cryptographic hash-chain integrity of AdminReview records.

What is verified:
1. Chain link continuity: Each record's `prev_hash` must match the `entry_hash` of the
   immediately preceding record in ascending insertion order (starting with GENESIS_HASH
   for the very first entry).
2. Content integrity: Each record's `entry_hash` must match the SHA-256 digest recomputed
   from its stored fields (prev_hash, incident_id, admin_id, action_taken, reason_given, reviewed_at)
   via compute_entry_hash().

Why id order is used:
Records must be inspected in strict append order (ordered by ascending `id`). The model's default
ordering is newest-first (`-reviewed_at`), which would walk the chain backwards and cause false
link failures. Plain iteration is used without `.iterator()` or server-side cursors to ensure full
compatibility with connection poolers like PgBouncer operating in transaction pooling mode on Neon.

Known limitation:
Deleting the newest rows (at the tip of the chain) cannot be detected by the hash chain alone,
because prior records do not commit to future hashes. Protection against tip truncation is handled
separately by database role privileges that revoke UPDATE and DELETE permissions on the table.
"""

from django.core.management.base import BaseCommand, CommandError

from reviews.audit import GENESIS_HASH, compute_entry_hash
from reviews.models import AdminReview


class Command(BaseCommand):
    help = (
        "Verify the cryptographic integrity of the AdminReview hash chain. "
        "Checks link continuity and field hash validity in id order."
    )

    def handle(self, *args, **options):
        expected_prev = GENESIS_HASH
        count = 0

        # Ascending id order traversal; default ordering is newest-first.
        # Plain iteration is used to maintain compatibility with PgBouncer transaction pooling.
        for row in AdminReview.objects.order_by("id"):
            # Check a: LINK check
            if row.prev_hash != expected_prev:
                raise CommandError(f"record #{row.id} altered (chain link broken)")

            # Check b: CONTENT check
            recomputed_hash = compute_entry_hash(
                prev_hash=row.prev_hash,
                incident_id=row.incident_id,
                admin_id=row.admin_id,
                action_taken=row.action_taken,
                reason_given=row.reason_given,
                reviewed_at=row.reviewed_at,
            )
            if recomputed_hash != row.entry_hash:
                raise CommandError(
                    f"record #{row.id} altered (content does not match its hash)"
                )

            expected_prev = row.entry_hash
            count += 1

        self.stdout.write(f"all clear ({count} records checked)")
