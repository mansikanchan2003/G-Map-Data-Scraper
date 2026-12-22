import pytest

from src.services import template_workers as workers


def test_worker_contract_runs_and_returns_typed_result():
    task = workers.WorkerTask(
        "parent-1", "template_writer", workers.WorkerType.CONTENT,
        {"template_ids": ["t1"], "state": "Punjab", "language_code": "pa",
         "brief": "synthetic", "angles": ["a1"]},
    )

    result = workers.execute(task, lambda data: {"variants": [{"body": data.brief}]})

    assert task.status == workers.TaskStatus.SUCCEEDED
    assert result.task_id == task.task_id
    assert result.worker_type is workers.WorkerType.CONTENT
    assert result.output.variants == [{"body": "synthetic"}]


def test_worker_output_contract_rejects_unexpected_top_level_fields():
    task = workers.WorkerTask(
        "parent-output-check", "template_writer", workers.WorkerType.CONTENT,
        {"template_ids": ["synthetic"], "state": "Synthetic", "language_code": "en", "angles": []},
    )
    with pytest.raises(Exception):
        workers.execute(task, lambda _data: {"variants": [], "provider_secret": "must-not-be-accepted"})
    assert task.status is workers.TaskStatus.FAILED
    assert task.error_kind is workers.ErrorKind.VALIDATION


def test_generation_workers_reject_unrelated_parent_identity():
    task = workers.WorkerTask(
        "reply-run", "reply_reader", workers.WorkerType.CONTENT,
        {"template_ids": ["synthetic"], "state": "Synthetic", "language_code": "en", "angles": []},
    )
    with pytest.raises(ValueError, match="require template_writer or business_agent"):
        workers.execute(task, lambda _data: {"variants": []})


@pytest.mark.parametrize("error, kind", [
    (ValueError("bad output"), workers.ErrorKind.VALIDATION),
    (TimeoutError("provider timeout"), workers.ErrorKind.TIMEOUT),
    (RuntimeError("worker failed"), workers.ErrorKind.INTERNAL),
])
def test_worker_contract_classifies_failure_without_retry(error, kind):
    task = workers.WorkerTask(
        "parent-1", "template_writer", workers.WorkerType.CONTENT,
        {"template_ids": ["t1"], "state": "Punjab", "language_code": "pa", "angles": []},
        max_attempts=1,
    )

    with pytest.raises(type(error)):
        workers.execute(task, lambda _data: (_ for _ in ()).throw(error))

    assert task.status == workers.TaskStatus.FAILED
    assert task.error_kind is kind
    assert task.attempt == task.max_attempts == 1


def test_worker_contract_classifies_requests_timeout_as_timeout_without_retry():
    import requests
    task = workers.WorkerTask(
        "parent-timeout", "template_writer", workers.WorkerType.CONTENT,
        {"template_ids": ["synthetic"], "state": "Synthetic", "language_code": "en", "angles": []},
    )
    error = requests.Timeout("synthetic timeout")
    with pytest.raises(requests.Timeout):
        workers.execute(task, lambda _data: (_ for _ in ()).throw(error))
    assert task.status is workers.TaskStatus.FAILED
    assert task.error_kind is workers.ErrorKind.TIMEOUT
    assert task.attempt == task.max_attempts == 1


def test_worker_contract_rejects_unknown_parent_and_non_object_output():
    task = workers.WorkerTask(
        "parent-1", "unknown", workers.WorkerType.CONTENT,
        {"template_ids": ["t1"], "state": "Punjab", "language_code": "pa", "angles": []},
    )
    with pytest.raises(ValueError, match="unsupported parent"):
        workers.execute(task, lambda _data: {})

    task.parent_agent = "template_writer"
    with pytest.raises(ValueError, match="valid dictionary"):
        workers.execute(task, lambda _data: "not-json-object")


def test_parent_claim_prevents_duplicate_local_dispatch_and_releases():
    parent_id = "template_writer:test-parent"
    assert workers.claim_parent(parent_id)
    assert not workers.claim_parent(parent_id)
    workers.release_parent(parent_id)
    assert workers.claim_parent(parent_id)
    workers.release_parent(parent_id)


def test_business_context_has_its_own_typed_contract():
    task = workers.WorkerTask(
        "parent-2", "business_agent", workers.WorkerType.BUSINESS_CONTEXT,
        {"template_ids": ["t1"], "state": "Punjab", "language_code": "pa",
         "audience": {"rows": 1}, "allowed_fields": ["name"]},
    )

    result = workers.execute(task, lambda data: {
        "summary": data.audience, "learned": {"lessons": []}, "angles": ["a1"],
        "plans": [{"layout": "classic"}], "prompt": "synthetic prompt", "context": [],
    })

    assert result.output.summary == {"rows": 1}
    assert task.status == workers.TaskStatus.SUCCEEDED


def test_business_context_worker_cannot_be_delegated_by_template_writer():
    task = workers.WorkerTask(
        "parent-3", "template_writer", workers.WorkerType.BUSINESS_CONTEXT,
        {"template_ids": ["t1"], "language_code": "pa", "audience": {}, "allowed_fields": []},
    )
    with pytest.raises(ValueError, match="requires business_agent"):
        workers.execute(task, lambda _data: {})


@pytest.mark.parametrize("worker_error, expected", [
    (None, workers.TaskStatus.SUCCEEDED),
    ("provider", workers.TaskStatus.FAILED),
    ("timeout", workers.TaskStatus.FAILED),
])
def test_external_claude_worker_result_is_typed_and_classified(worker_error, expected):
    task = workers.WorkerTask(
        "claude_answers:ask-1", "claude_answers", workers.WorkerType.CLAUDE_CONTENT,
        {"ask_id": "ask-1", "prompt": "redacted synthetic prompt"}, task_id="ask-1",
    )

    result = workers.accept_external_result(
        task, {"raw_response": '{"can_answer":false}', "worker_error": worker_error})

    assert result.output.raw_response == '{"can_answer":false}'
    assert task.status is expected
    if worker_error == "timeout":
        assert task.error_kind is workers.ErrorKind.TIMEOUT
    elif worker_error:
        assert task.error_kind is workers.ErrorKind.PROVIDER


def test_bot_coach_external_worker_is_typed_scoped_and_single_attempt():
    task = workers.WorkerTask(
        "coach-run-1", "bot_coach", workers.WorkerType.BOT_COACH_CONTENT,
        {"prompt": "redacted synthetic evidence", "timeout_seconds": 180}, task_id="coach-task-1",
    )
    result = workers.accept_external_result(task, {"raw_response": '{"nudge_timing": []}'})

    assert result.task_id == "coach-task-1"
    assert result.output.raw_response == '{"nudge_timing": []}'
    assert task.status is workers.TaskStatus.SUCCEEDED
    assert task.attempt == task.max_attempts == 1


@pytest.mark.parametrize("worker_error, expected", [
    ("timeout", workers.ErrorKind.TIMEOUT),
    ("provider", workers.ErrorKind.PROVIDER),
])
def test_bot_coach_external_worker_classifies_timeout_and_provider_failure(worker_error, expected):
    task = workers.WorkerTask(
        "coach-run-error", "bot_coach", workers.WorkerType.BOT_COACH_CONTENT,
        {"prompt": "redacted synthetic evidence"},
    )
    result = workers.accept_external_result(task, {"raw_response": "", "worker_error": worker_error})
    assert result.output.worker_error == worker_error
    assert task.status is workers.TaskStatus.FAILED
    assert task.error_kind is expected


def test_bot_coach_worker_rejects_other_parent_and_invalid_result():
    task = workers.WorkerTask(
        "coach-run-2", "claude_answers", workers.WorkerType.BOT_COACH_CONTENT,
        {"prompt": "synthetic"},
    )
    with pytest.raises(ValueError, match="Bot Coach workers"):
        workers.execute(task, lambda _data: {"raw_response": "ok"})

    task.parent_agent = "bot_coach"
    with pytest.raises(Exception):
        workers.accept_external_result(task, {"unknown": True})
    assert task.status is workers.TaskStatus.FAILED
    assert task.error_kind is workers.ErrorKind.VALIDATION


def test_discovery_batch_contract_is_parent_scoped_and_validates_result():
    task = workers.WorkerTask(
        "round-1", "discovery_autopilot", workers.WorkerType.DISCOVERY_BATCH,
        {"round_id": "round-1", "batch_number": 1, "state": "Synthetic State",
         "job_ids": ["job-1"], "delay_between_jobs_seconds": 4, "delay_jitter_seconds": 6},
        task_id="round-1:1",
    )
    result = workers.execute(task, lambda data: {
        "status": "completed", "jobs_processed": len(data.job_ids), "jobs_completed": 1,
        "businesses_saved": 2, "run_id": "synthetic-run",
    })
    assert task.status is workers.TaskStatus.SUCCEEDED
    assert result.task_id == "round-1:1"
    assert result.output.jobs_completed == 1 and result.output.run_id == "synthetic-run"


def test_discovery_batch_contract_rejects_wrong_parent_or_invalid_scraper_result():
    task = workers.WorkerTask(
        "round-2", "bot_coach", workers.WorkerType.DISCOVERY_BATCH,
        {"round_id": "round-2", "batch_number": 1, "state": "Synthetic State",
         "job_ids": ["job-1"], "delay_between_jobs_seconds": 0, "delay_jitter_seconds": 0},
    )
    with pytest.raises(ValueError, match="requires discovery_autopilot"):
        workers.execute(task, lambda _data: {"status": "completed"})
    task.parent_agent = "discovery_autopilot"
    with pytest.raises(Exception):
        workers.execute(task, lambda _data: {"status": "unknown"})
    assert task.status is workers.TaskStatus.FAILED
    assert task.error_kind is workers.ErrorKind.VALIDATION


def test_campaign_execution_contract_is_parent_scoped_and_single_attempt():
    task = workers.WorkerTask(
        "camp-synthetic", "campaign_sender", workers.WorkerType.CAMPAIGN_EXECUTION,
        {"campaign_id": "camp-synthetic"}, task_id="campaign:camp-synthetic",
    )
    result = workers.execute(task, lambda data: {
        "campaign_id": data.campaign_id, "handler_returned": True,
    })
    assert task.status is workers.TaskStatus.SUCCEEDED
    assert task.attempt == task.max_attempts == 1
    assert result.task_id == "campaign:camp-synthetic"
    assert result.output.campaign_id == "camp-synthetic"


def test_campaign_execution_contract_rejects_wrong_parent_and_invalid_result():
    task = workers.WorkerTask(
        "camp-synthetic", "discovery_autopilot", workers.WorkerType.CAMPAIGN_EXECUTION,
        {"campaign_id": "camp-synthetic"},
    )
    with pytest.raises(ValueError, match="requires campaign_sender"):
        workers.execute(task, lambda _data: {})
    task.parent_agent = "campaign_sender"
    with pytest.raises(Exception):
        workers.execute(task, lambda _data: {"campaign_id": "other", "handler_returned": True})
    assert task.status is workers.TaskStatus.FAILED
    assert task.error_kind is workers.ErrorKind.VALIDATION


def test_followup_schedule_contract_is_typed_and_parent_scoped():
    from datetime import datetime, timezone
    now = datetime(2026, 12, 20, tzinfo=timezone.utc)
    task = workers.WorkerTask(
        "schedule-parent", "followups", workers.WorkerType.FOLLOWUP_SCHEDULE,
        {"phone": "+919000000001", "disposition": "rnr_no_answer", "scheduled_at": now},
    )
    result = workers.execute(task, lambda data: {
        "phone": data.phone, "followup_id": "followup-synthetic",
        "due_at": data.scheduled_at, "status": "scheduled",
    })
    assert task.status is workers.TaskStatus.SUCCEEDED
    assert result.output.followup_id == "followup-synthetic"


def test_followup_worker_rejects_wrong_parent_and_mismatched_phone():
    from datetime import datetime, timezone
    now = datetime(2026, 12, 20, tzinfo=timezone.utc)
    task = workers.WorkerTask(
        "schedule-parent", "campaign_sender", workers.WorkerType.FOLLOWUP_SCHEDULE,
        {"phone": "+919000000001", "disposition": "rnr_no_answer", "scheduled_at": now},
    )
    with pytest.raises(ValueError, match="requires followups parent"):
        workers.execute(task, lambda _data: {})
    task.parent_agent = "followups"
    with pytest.raises(ValueError, match="does not match its input phone"):
        workers.execute(task, lambda data: {
            "phone": "+919000000002", "followup_id": "followup-synthetic",
            "due_at": data.scheduled_at, "status": "scheduled",
        })
    assert task.status is workers.TaskStatus.FAILED
    assert task.error_kind is workers.ErrorKind.VALIDATION


def test_nudge_eligibility_contract_is_typed_and_parent_scoped():
    from datetime import datetime, timezone
    checked_at = datetime(2026, 12, 20, tzinfo=timezone.utc)
    task = workers.WorkerTask(
        "nudges-tick", "nudges", workers.WorkerType.NUDGE_ELIGIBILITY,
        {"phone": "+919000000001", "bot_step": "ASK_PIN", "checked_at": checked_at},
    )
    result = workers.execute(task, lambda data: {
        "phone": data.phone, "eligible": data.bot_step == "ASK_PIN",
    })
    assert result.output.eligible is True
    assert result.task_id == task.task_id
    assert task.attempt == task.max_attempts == 1


def test_nudge_eligibility_contract_rejects_wrong_parent_and_mismatched_phone():
    from datetime import datetime, timezone
    task = workers.WorkerTask(
        "nudges-tick", "followups", workers.WorkerType.NUDGE_ELIGIBILITY,
        {"phone": "+919000000001", "bot_step": "ASK_PIN",
         "checked_at": datetime(2026, 12, 20, tzinfo=timezone.utc)},
    )
    with pytest.raises(ValueError, match="requires nudges parent"):
        workers.execute(task, lambda _data: {})
    task.parent_agent = "nudges"
    with pytest.raises(ValueError, match="does not match its input phone"):
        workers.execute(task, lambda _data: {
            "phone": "+919000000002", "eligible": True,
        })
    assert task.status is workers.TaskStatus.FAILED
    assert task.error_kind is workers.ErrorKind.VALIDATION


def test_reply_disposition_contract_is_typed_and_message_scoped():
    from datetime import datetime, timezone
    at = datetime(2026, 12, 20, 11, tzinfo=timezone.utc)
    task = workers.WorkerTask(
        "inbound:message-1", "reply_reader", workers.WorkerType.REPLY_DISPOSITION,
        {"phone": "+919000000001", "message_id": "message-1", "bot_step": "ASK_PIN",
         "text": "busy hoon, 5 baje call karna"},
    )
    result = workers.execute(task, lambda data: {
        "phone": data.phone, "message_id": data.message_id, "found": True,
        "disposition": "busy_at_time", "scheduled_at": at,
    })
    assert result.output.disposition == "busy_at_time"
    assert result.output.scheduled_at == at
    assert result.task_id == task.task_id


def test_reply_disposition_contract_rejects_wrong_parent_bad_input_and_mismatched_result():
    task_data = {"phone": "+919000000001", "message_id": "message-1", "bot_step": "ASK_PIN",
                 "text": "synthetic reply"}
    with pytest.raises(Exception):
        workers.WorkerTask("inbound:message-1", "reply_reader", workers.WorkerType.REPLY_DISPOSITION,
                           {**task_data, "unexpected": "field"})
    task = workers.WorkerTask("inbound:message-1", "nudges", workers.WorkerType.REPLY_DISPOSITION, task_data)
    with pytest.raises(ValueError, match="requires reply_reader parent"):
        workers.execute(task, lambda _data: {})
    task.parent_agent = "reply_reader"
    with pytest.raises(ValueError, match="does not match its input message"):
        workers.execute(task, lambda data: {
            "phone": data.phone, "message_id": "other-message", "found": True,
            "disposition": "busy_busy",
        })
    assert task.status is workers.TaskStatus.FAILED
    assert task.error_kind is workers.ErrorKind.VALIDATION


def test_document_key_worker_is_parent_scoped_and_returns_associated_metadata():
    task = workers.WorkerTask(
        "document:message-1", "chat_document_reader", workers.WorkerType.DOCUMENT_KEY_NORMALIZATION,
        {"phone": "+919000000001", "message_id": "message-1", "document_key": "bank",
         "esaf_program": True},
    )
    result = workers.execute(task, lambda data: {
        "phone": data.phone, "message_id": data.message_id,
        "document_key": "esaf_bank" if data.esaf_program else data.document_key,
    })
    assert result.output.document_key == "esaf_bank"
    assert result.output.message_id == "message-1"


def test_document_key_worker_rejects_raw_content_invalid_key_wrong_parent_and_bad_result():
    base = {"phone": "+919000000001", "message_id": "message-1", "document_key": "aadhaar",
            "esaf_program": False}
    with pytest.raises(Exception):
        workers.WorkerTask("document:message-1", "chat_document_reader",
                           workers.WorkerType.DOCUMENT_KEY_NORMALIZATION,
                           {**base, "ocr_text": "synthetic identity number"})
    with pytest.raises(Exception):
        workers.WorkerTask("document:message-1", "chat_document_reader",
                           workers.WorkerType.DOCUMENT_KEY_NORMALIZATION,
                           {**base, "document_key": "unrecognized"})
    task = workers.WorkerTask("document:message-1", "reply_reader",
                              workers.WorkerType.DOCUMENT_KEY_NORMALIZATION, base)
    with pytest.raises(ValueError, match="requires chat_document_reader parent"):
        workers.execute(task, lambda _data: {})
    task.parent_agent = "chat_document_reader"
    with pytest.raises(ValueError, match="does not match its input message"):
        workers.execute(task, lambda data: {
            "phone": data.phone, "message_id": "other-message", "document_key": "aadhaar",
        })
    assert task.status is workers.TaskStatus.FAILED
    assert task.error_kind is workers.ErrorKind.VALIDATION


def test_faq_resolution_worker_is_parent_scoped_and_associated():
    task = workers.WorkerTask(
        "faq:message-1", "faq_answer_bot", workers.WorkerType.FAQ_RESOLUTION,
        {"phone": "+919000000001", "message_id": "message-1", "bot_step": "ASK_INVEST",
         "text": "How much investment?"},
    )
    result = workers.execute(task, lambda data: {
        "phone": data.phone, "message_id": data.message_id, "faq_ids": ["investment"], "distrust": False,
    })
    assert result.output.faq_ids == ["investment"]
    assert result.output.message_id == "message-1"


def test_faq_resolution_worker_rejects_wrong_parent_and_mismatched_result():
    task = workers.WorkerTask(
        "faq:message-1", "reply_reader", workers.WorkerType.FAQ_RESOLUTION,
        {"phone": "+919000000001", "message_id": "message-1", "text": "synthetic question"},
    )
    with pytest.raises(ValueError, match="requires faq_answer_bot parent"):
        workers.execute(task, lambda _data: {})
    task.parent_agent = "faq_answer_bot"
    with pytest.raises(ValueError, match="does not match its input message"):
        workers.execute(task, lambda data: {
            "phone": data.phone, "message_id": "another-message", "faq_ids": [], "distrust": False,
        })
    assert task.status is workers.TaskStatus.FAILED
    assert task.error_kind is workers.ErrorKind.VALIDATION
