from datetime import date

from execution.price_check.run_event_logger import error_source, redact
from execution.price_check.repositories.d1_http_repository import D1Error
from execution.price_check.services.run_health_monitor import (
    compose_failure_alert, failed, next_attempt, previous_slot, should_alert, succeeded)


def runs(*statuses):
    return [{"attempt": i, "status": s} for i, s in enumerate(statuses, 1)]


def test_previous_slot_crosses_midnight_for_morning():
    assert previous_slot("morning", date(2027, 1, 1)) == ("evening", date(2026, 12, 31))
    assert previous_slot("evening", date(2027, 1, 1)) == ("morning", date(2027, 1, 1))


def test_slot_status_and_attempts():
    assert not succeeded(runs()) and not failed(runs())  # 沒跑過不算失敗
    assert failed(runs("failed")) and failed(runs("running"))  # 中途被終止
    assert succeeded(runs("failed", "success")) and not failed(runs("failed", "success"))
    assert next_attempt(runs()) == 1 and next_attempt(runs("failed")) == 2


def test_alert_only_on_failed_retry_after_failed_previous_slot():
    assert should_alert(2, runs("failed", "failed"))
    assert not should_alert(1, runs("failed", "failed"))  # 主排程失敗只等重試
    assert not should_alert(3, runs("failed", "failed"))  # 手動補跑不重複通知
    assert not should_alert(2, runs("failed", "success"))
    assert not should_alert(2, runs())


def test_failure_alert_names_both_slots():
    subject, text = compose_failure_alert("morning", date(2026, 12, 7), "SearchParseError", "Priced 0 of 14 dates")
    assert "2026-12-07 morning" in subject
    assert "2026-12-06 evening" in text and "SearchParseError：Priced 0 of 14 dates" in text


def test_redact_masks_email_token_and_secrets():
    text = redact("to le.chen@gmail.com a@b.co url=https://x/manage?token=AbC-_1&action=unsubscribe pw=hunter2", ["hunter2", ""])
    assert text == "to le***@gmail.com a***@b.co url=https://x/manage?token=***&action=unsubscribe pw=***"
    assert len(redact("x" * 5000)) == 500


def test_error_source():
    assert error_source(D1Error("x")) == "d1"
    assert error_source(__import__("smtplib").SMTPAuthenticationError(535, b"x")) == "gmail"
    assert error_source(RuntimeError()) == "price_check"
