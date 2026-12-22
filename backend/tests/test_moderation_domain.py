"""Unit tests for pure moderation validation and anti-lockout guardrails."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.domain.moderation import (
    MAX_MODERATION_REASON_LENGTH,
    ModerationGuardrailError,
    ModerationValidationError,
    validate_moderation_pagination,
    validate_moderation_reason,
    validate_user_role_change,
    validate_user_status_change,
)


class TestModerationReasonValidation:
    def test_accepts_none_empty_or_clean_plain_text_reason(self) -> None:
        assert validate_moderation_reason(None) is None
        assert validate_moderation_reason("   \t\n ") is None
        assert (
            validate_moderation_reason("  Off-topic spam.\r\nRepeated links.  ")
            == "Off-topic spam.\nRepeated links."
        )
        assert (
            validate_moderation_reason("x" * MAX_MODERATION_REASON_LENGTH)
            == "x" * MAX_MODERATION_REASON_LENGTH
        )

    @pytest.mark.parametrize(
        "bad",
        [
            "a" * (MAX_MODERATION_REASON_LENGTH + 1),
            "<script>alert(1)</script>",
            "Reason with <b>tag</b>",
            "Null\x00byte",
            "Escape\x1bchar",
        ],
    )
    def test_rejects_oversized_html_or_control_char_reasons(self, bad: str) -> None:
        with pytest.raises(ModerationValidationError):
            validate_moderation_reason(bad)


class TestModerationPaginationValidation:
    def test_accepts_valid_bounds_and_rejects_out_of_range(self) -> None:
        assert validate_moderation_pagination(limit=25, offset=0) == (25, 0)
        assert validate_moderation_pagination(limit=100, offset=50) == (100, 50)

        for bad_limit, bad_offset in ((0, 0), (101, 0), (25, -1)):
            with pytest.raises(ModerationValidationError):
                validate_moderation_pagination(limit=bad_limit, offset=bad_offset)


class TestAdminAntiLockoutGuardrails:
    def test_prevents_self_suspension_and_suspending_last_active_admin(self) -> None:
        admin_id = uuid4()
        other_admin_id = uuid4()
        reader_id = uuid4()

        # Cannot suspend self.
        with pytest.raises(ModerationGuardrailError):
            validate_user_status_change(
                actor_user_id=admin_id,
                target_user_id=admin_id,
                target_current_role="ADMIN",
                target_current_status="active",
                next_status="suspended",
                active_admin_count=2,
            )

        # Cannot suspend the last active admin.
        with pytest.raises(ModerationGuardrailError):
            validate_user_status_change(
                actor_user_id=admin_id,
                target_user_id=other_admin_id,
                target_current_role="ADMIN",
                target_current_status="active",
                next_status="suspended",
                active_admin_count=1,
            )

        # Suspending another admin is allowed when >= 2 active admins exist.
        validate_user_status_change(
            actor_user_id=admin_id,
            target_user_id=other_admin_id,
            target_current_role="ADMIN",
            target_current_status="active",
            next_status="suspended",
            active_admin_count=2,
        )

        # Suspending a READER is always allowed even with 1 active admin.
        validate_user_status_change(
            actor_user_id=admin_id,
            target_user_id=reader_id,
            target_current_role="READER",
            target_current_status="active",
            next_status="suspended",
            active_admin_count=1,
        )

    def test_prevents_self_demotion_and_demoting_last_active_admin(self) -> None:
        admin_id = uuid4()
        other_admin_id = uuid4()
        reader_id = uuid4()

        # Cannot demote self.
        with pytest.raises(ModerationGuardrailError):
            validate_user_role_change(
                actor_user_id=admin_id,
                target_user_id=admin_id,
                target_current_role="ADMIN",
                target_current_status="active",
                next_role="READER",
                active_admin_count=2,
            )

        # Cannot demote the last active admin.
        with pytest.raises(ModerationGuardrailError):
            validate_user_role_change(
                actor_user_id=admin_id,
                target_user_id=other_admin_id,
                target_current_role="ADMIN",
                target_current_status="active",
                next_role="READER",
                active_admin_count=1,
            )

        # Demoting another admin succeeds when >= 2 active admins exist.
        validate_user_role_change(
            actor_user_id=admin_id,
            target_user_id=other_admin_id,
            target_current_role="ADMIN",
            target_current_status="active",
            next_role="READER",
            active_admin_count=2,
        )

        # Promoting a READER to ADMIN is always allowed.
        validate_user_role_change(
            actor_user_id=admin_id,
            target_user_id=reader_id,
            target_current_role="READER",
            target_current_status="active",
            next_role="ADMIN",
            active_admin_count=1,
        )
