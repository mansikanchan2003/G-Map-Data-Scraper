"""Small worker contracts for the existing Template Studio pipeline.

Workers are logical responsibilities executed by the existing background
entry point. This module deliberately owns no providers or database sessions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from threading import Lock
from typing import Any, Callable, Dict, List, Literal, Optional, Union
import uuid

from pydantic import BaseModel, ConfigDict, Field


class WorkerType(str, Enum):
    BUSINESS_CONTEXT = "business_context_preparation"
    CONTENT = "content_generation"
    VALIDATION = "deterministic_validation"
    CREATIVE = "creative_generation"
    QUALITY = "quality_check"
    CLAUDE_CONTENT = "claude_answer_content"
    CLAUDE_VALIDATION = "claude_answer_validation"
    BOT_COACH_CONTENT = "bot_coach_analysis"
    BOT_COACH_VALIDATION = "bot_coach_proposal_validation"
    DISCOVERY_BATCH = "discovery_batch_execution"
    CAMPAIGN_EXECUTION = "campaign_dispatch_execution"
    FOLLOWUP_SCHEDULE = "followup_offer_scheduling"
    NUDGE_ELIGIBILITY = "nudge_eligibility_check"
    REPLY_DISPOSITION = "reply_disposition_classification"
    DOCUMENT_KEY_NORMALIZATION = "document_key_normalization"
    FAQ_RESOLUTION = "faq_resolution"
    INBOUND_MESSAGE_EXECUTION = "inbound_message_execution"
    # DISHA's daily agents (24 Dec 2026): deterministic, they only show or propose.
    LEAD_PRIORITY_RANKING = "lead_priority_ranking"
    DROPOFF_DETECTION = "dropoff_stuck_detection"
    CAMPAIGN_PLANNING = "campaign_planning"
    DAILY_BRIEF = "daily_brief_compilation"


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    WAITING = "waiting"


class ErrorKind(str, Enum):
    VALIDATION = "validation"
    PROVIDER = "provider"
    TIMEOUT = "timeout"
    INTERNAL = "internal"


class ContentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template_ids: List[str] = Field(min_length=1)
    state: str
    language_code: str
    brief: Optional[str] = None
    angles: List[str]
    allowed_fields: List[str] = Field(default_factory=list)


class BusinessContextInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template_ids: List[str] = Field(min_length=1)
    state: Optional[str] = None
    language_code: str
    brief: Optional[str] = None
    audience: dict
    allowed_fields: List[str]


class ValidationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    count: int = Field(ge=0)
    language_code: str
    allowed_fields: List[str] = Field(default_factory=list)


class CreativeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template_id: str
    state: str


class QualityInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    template_id: str


class ClaudeContentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ask_id: str
    prompt: str = Field(min_length=1)
    timeout_seconds: int = Field(default=180, ge=1, le=600)


class ClaudeValidationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ask_id: str
    raw_response: str


class BotCoachContentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str = Field(min_length=1)
    timeout_seconds: int = Field(default=180, ge=1, le=600)


class BotCoachValidationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    raw_response: str


class DiscoveryBatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    round_id: str = Field(min_length=1)
    batch_number: int = Field(ge=1)
    state: str = Field(min_length=1)
    job_ids: List[str] = Field(min_length=1)
    trigger_source: Literal["autopilot"] = "autopilot"
    delay_between_jobs_seconds: float = Field(ge=0, le=60)
    delay_jitter_seconds: float = Field(ge=0, le=120)


class CampaignExecutionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    campaign_id: str = Field(min_length=1, max_length=64)


class FollowupScheduleInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phone: str = Field(min_length=1, max_length=20)
    disposition: str = Field(min_length=1, max_length=40)
    scheduled_at: datetime


class NudgeEligibilityInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phone: str = Field(min_length=1, max_length=20)
    bot_step: str = Field(min_length=1, max_length=100)
    checked_at: datetime


class ReplyDispositionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phone: str = Field(min_length=1, max_length=20)
    message_id: str = Field(min_length=1, max_length=64)
    bot_step: Optional[str] = Field(default=None, max_length=100)
    text: str


class DocumentKeyNormalizationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phone: str = Field(min_length=1, max_length=20)
    message_id: str = Field(min_length=1, max_length=64)
    document_key: Literal["aadhaar", "pan", "voter_dl", "bank", "cibil", "police",
                          "edu_higher", "edu_12", "edu_other", "photo"]
    esaf_program: bool


class FAQResolutionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phone: str = Field(min_length=1, max_length=20)
    message_id: str = Field(min_length=1, max_length=64)
    bot_step: Optional[str] = Field(default=None, max_length=100)
    text: str


class InboundMessageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message_id: str = Field(min_length=1, max_length=64)
    phone: str = Field(min_length=1, max_length=20)
    provider_account_id: Optional[str] = Field(default=None, max_length=100)
    fencing_token: int = Field(ge=1)


class InboundMessageOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message_id: str = Field(min_length=1, max_length=64)
    phone: str = Field(min_length=1, max_length=20)
    outcome: Literal["completed"]


class DailyAgentInput(BaseModel):
    """One run of a daily agent: when it looks from, why it runs, and how many items it may keep."""
    model_config = ConfigDict(extra="forbid")
    as_of: datetime
    trigger: Literal["schedule", "manual"] = "schedule"
    limit: int = Field(default=20, ge=1, le=200)


class LeadPriorityOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: List[dict]
    considered: int = Field(ge=0)
    excluded: Dict[str, int] = Field(default_factory=dict)


class DropoffOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proposals: List[dict]
    considered: int = Field(ge=0)
    excluded: Dict[str, int] = Field(default_factory=dict)


class CampaignPlanOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    proposals: List[dict]
    capacity: dict
    evidence: dict = Field(default_factory=dict)


class DailyBriefOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    day: str = Field(min_length=10, max_length=10)
    cards: List[dict]
    today: List[dict]


class BusinessContextOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    summary: dict
    learned: dict
    angles: List[str]
    plans: List[dict]
    prompt: str
    context: List[dict]


class ContentOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    variants: List[dict]


class ValidationOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    results: List[List[str]]


class CreativeOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    header: dict


class QualityOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    evaluation: dict


class ClaudeContentOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    raw_response: str
    worker_error: Optional[str] = None


class ClaudeValidationOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    valid: bool
    answer: Optional[str] = None
    answers: Dict[str, str] = Field(default_factory=dict)
    why: Optional[str] = None


class BotCoachContentOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    raw_response: str
    worker_error: Optional[str] = None


class BotCoachValidationOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kept: int = Field(ge=0)
    dropped: List[str] = Field(default_factory=list)
    summary: Optional[str] = None


class DiscoveryBatchOutput(BaseModel):
    # The legacy scraper runner returns extra metrics; the parent consumes a stable subset.
    model_config = ConfigDict(extra="ignore")
    status: Literal["completed", "blocked", "cancelled"]
    offline: bool = False
    run_id: Optional[str] = None
    jobs_processed: int = Field(default=0, ge=0)
    jobs_completed: int = Field(default=0, ge=0)
    businesses_saved: int = Field(default=0, ge=0)


class CampaignExecutionOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    campaign_id: str = Field(min_length=1, max_length=64)
    handler_returned: Literal[True]


class FollowupScheduleOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phone: str = Field(min_length=1, max_length=20)
    followup_id: str = Field(min_length=1, max_length=64)
    due_at: datetime
    status: Literal["scheduled"]


class NudgeEligibilityOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phone: str = Field(min_length=1, max_length=20)
    eligible: bool


class ReplyDispositionOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phone: str = Field(min_length=1, max_length=20)
    message_id: str = Field(min_length=1, max_length=64)
    found: bool
    disposition: Optional[str] = Field(default=None, max_length=40)
    scheduled_at: Optional[datetime] = None
    learned: bool = False
    ambiguous: List[str] = Field(default_factory=list)


class DocumentKeyNormalizationOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phone: str = Field(min_length=1, max_length=20)
    message_id: str = Field(min_length=1, max_length=64)
    document_key: Literal["aadhaar", "pan", "voter_dl", "bank", "cibil", "police",
                          "edu_higher", "edu_12", "edu_other", "photo", "esaf_bank",
                          "esaf_edu", "esaf_shop_photo"]


class FAQResolutionOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    phone: str = Field(min_length=1, max_length=20)
    message_id: str = Field(min_length=1, max_length=64)
    faq_ids: List[str] = Field(default_factory=list, max_length=2)
    distrust: bool


_INPUTS = {
    WorkerType.BUSINESS_CONTEXT: BusinessContextInput,
    WorkerType.CONTENT: ContentInput,
    WorkerType.VALIDATION: ValidationInput,
    WorkerType.CREATIVE: CreativeInput,
    WorkerType.QUALITY: QualityInput,
    WorkerType.CLAUDE_CONTENT: ClaudeContentInput,
    WorkerType.CLAUDE_VALIDATION: ClaudeValidationInput,
    WorkerType.BOT_COACH_CONTENT: BotCoachContentInput,
    WorkerType.BOT_COACH_VALIDATION: BotCoachValidationInput,
    WorkerType.DISCOVERY_BATCH: DiscoveryBatchInput,
    WorkerType.CAMPAIGN_EXECUTION: CampaignExecutionInput,
    WorkerType.FOLLOWUP_SCHEDULE: FollowupScheduleInput,
    WorkerType.NUDGE_ELIGIBILITY: NudgeEligibilityInput,
    WorkerType.REPLY_DISPOSITION: ReplyDispositionInput,
    WorkerType.DOCUMENT_KEY_NORMALIZATION: DocumentKeyNormalizationInput,
    WorkerType.FAQ_RESOLUTION: FAQResolutionInput,
    WorkerType.INBOUND_MESSAGE_EXECUTION: InboundMessageInput,
    WorkerType.LEAD_PRIORITY_RANKING: DailyAgentInput,
    WorkerType.DROPOFF_DETECTION: DailyAgentInput,
    WorkerType.CAMPAIGN_PLANNING: DailyAgentInput,
    WorkerType.DAILY_BRIEF: DailyAgentInput,
}
_OUTPUTS = {
    WorkerType.BUSINESS_CONTEXT: BusinessContextOutput,
    WorkerType.CONTENT: ContentOutput,
    WorkerType.VALIDATION: ValidationOutput,
    WorkerType.CREATIVE: CreativeOutput,
    WorkerType.QUALITY: QualityOutput,
    WorkerType.CLAUDE_CONTENT: ClaudeContentOutput,
    WorkerType.CLAUDE_VALIDATION: ClaudeValidationOutput,
    WorkerType.BOT_COACH_CONTENT: BotCoachContentOutput,
    WorkerType.BOT_COACH_VALIDATION: BotCoachValidationOutput,
    WorkerType.DISCOVERY_BATCH: DiscoveryBatchOutput,
    WorkerType.CAMPAIGN_EXECUTION: CampaignExecutionOutput,
    WorkerType.FOLLOWUP_SCHEDULE: FollowupScheduleOutput,
    WorkerType.NUDGE_ELIGIBILITY: NudgeEligibilityOutput,
    WorkerType.REPLY_DISPOSITION: ReplyDispositionOutput,
    WorkerType.DOCUMENT_KEY_NORMALIZATION: DocumentKeyNormalizationOutput,
    WorkerType.FAQ_RESOLUTION: FAQResolutionOutput,
    WorkerType.INBOUND_MESSAGE_EXECUTION: InboundMessageOutput,
    WorkerType.LEAD_PRIORITY_RANKING: LeadPriorityOutput,
    WorkerType.DROPOFF_DETECTION: DropoffOutput,
    WorkerType.CAMPAIGN_PLANNING: CampaignPlanOutput,
    WorkerType.DAILY_BRIEF: DailyBriefOutput,
}

# Each daily agent runs its own worker only (24 Dec 2026).
DAILY_AGENT_WORKERS = {
    "lead_priority": WorkerType.LEAD_PRIORITY_RANKING,
    "dropoff_rescuer": WorkerType.DROPOFF_DETECTION,
    "campaign_planner": WorkerType.CAMPAIGN_PLANNING,
    "daily_brief": WorkerType.DAILY_BRIEF,
}


@dataclass
class WorkerTask:
    parent_id: str
    parent_agent: str
    worker_type: WorkerType
    input: Union[ContentInput, ValidationInput, CreativeInput, QualityInput, ClaudeContentInput,
                 ClaudeValidationInput, BotCoachContentInput, BotCoachValidationInput,
                 DiscoveryBatchInput,
                 CampaignExecutionInput,
                 FollowupScheduleInput,
                 NudgeEligibilityInput,
                 ReplyDispositionInput,
                 DocumentKeyNormalizationInput,
                 FAQResolutionInput,
                 InboundMessageInput,
                 DailyAgentInput,
                 BusinessContextInput, dict]
    task_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    status: TaskStatus = TaskStatus.PENDING
    attempt: int = 1
    max_attempts: int = 1
    output: Optional[Dict[str, Any]] = None
    error_kind: Optional[ErrorKind] = None
    error: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.worker_type, WorkerType):
            self.worker_type = WorkerType(self.worker_type)
        self.input = _INPUTS[self.worker_type].model_validate(self.input)


@dataclass(frozen=True)
class WorkerResult:
    task_id: str
    worker_type: WorkerType
    output: Union[ContentOutput, ValidationOutput, CreativeOutput, QualityOutput,
                  ClaudeContentOutput, ClaudeValidationOutput, BotCoachContentOutput,
                  BotCoachValidationOutput, DiscoveryBatchOutput, CampaignExecutionOutput,
                  FollowupScheduleOutput, NudgeEligibilityOutput, ReplyDispositionOutput,
                  DocumentKeyNormalizationOutput, FAQResolutionOutput, InboundMessageOutput,
                  LeadPriorityOutput, DropoffOutput, CampaignPlanOutput, DailyBriefOutput,
                  BusinessContextOutput]


def execute(task: WorkerTask, handler: Callable[[Any], Dict[str, Any]]) -> WorkerResult:
    """Run one allowlisted logical worker and validate its result envelope."""
    if task.parent_agent not in {"template_writer", "business_agent", "claude_answers", "bot_coach",
                                 "discovery_autopilot", "campaign_sender", "followups", "nudges",
                                 "reply_reader", "chat_document_reader", "faq_answer_bot",
                                 "lead_priority", "dropoff_rescuer", "campaign_planner", "daily_brief"}:
        raise ValueError("unsupported parent agent")
    # DISHA's daily agents (24 Dec 2026): each runs its own worker, and only its own.
    if task.worker_type is WorkerType.LEAD_PRIORITY_RANKING and task.parent_agent != "lead_priority":
        raise ValueError("lead priority ranking requires lead_priority parent")
    if task.worker_type is WorkerType.DROPOFF_DETECTION and task.parent_agent != "dropoff_rescuer":
        raise ValueError("drop-off detection requires dropoff_rescuer parent")
    if task.worker_type is WorkerType.CAMPAIGN_PLANNING and task.parent_agent != "campaign_planner":
        raise ValueError("campaign planning requires campaign_planner parent")
    if task.worker_type is WorkerType.DAILY_BRIEF and task.parent_agent != "daily_brief":
        raise ValueError("daily brief compilation requires daily_brief parent")
    if task.parent_agent in DAILY_AGENT_WORKERS and task.worker_type is not DAILY_AGENT_WORKERS[task.parent_agent]:
        raise ValueError(f"{task.parent_agent} only supports its own worker")
    if task.parent_agent == "chat_document_reader" and task.worker_type is not WorkerType.DOCUMENT_KEY_NORMALIZATION:
        raise ValueError("chat document reader only supports document key normalization")
    if task.parent_agent == "faq_answer_bot" and task.worker_type is not WorkerType.FAQ_RESOLUTION:
        raise ValueError("FAQ Answer Bot only supports FAQ resolution")
    if task.worker_type in {WorkerType.CONTENT, WorkerType.VALIDATION,
                            WorkerType.CREATIVE, WorkerType.QUALITY} and \
            task.parent_agent not in {"template_writer", "business_agent"}:
        raise ValueError("generation workers require template_writer or business_agent parent")
    if task.worker_type is WorkerType.DOCUMENT_KEY_NORMALIZATION and task.parent_agent != "chat_document_reader":
        raise ValueError("document key normalization requires chat_document_reader parent")
    if task.worker_type is WorkerType.FAQ_RESOLUTION and task.parent_agent != "faq_answer_bot":
        raise ValueError("FAQ resolution requires faq_answer_bot parent")
    if task.worker_type is WorkerType.INBOUND_MESSAGE_EXECUTION and task.parent_agent != "reply_reader":
        raise ValueError("inbound message execution requires reply_reader parent")
    if task.worker_type is WorkerType.BUSINESS_CONTEXT and task.parent_agent != "business_agent":
        raise ValueError("business context worker requires business_agent parent")
    if task.worker_type in {WorkerType.CLAUDE_CONTENT, WorkerType.CLAUDE_VALIDATION} \
            and task.parent_agent != "claude_answers":
        raise ValueError("Claude answer workers require claude_answers parent")
    if task.worker_type in {WorkerType.BOT_COACH_CONTENT, WorkerType.BOT_COACH_VALIDATION} \
            and task.parent_agent != "bot_coach":
        raise ValueError("Bot Coach workers require bot_coach parent")
    if task.worker_type is WorkerType.DISCOVERY_BATCH and task.parent_agent != "discovery_autopilot":
        raise ValueError("discovery batch worker requires discovery_autopilot parent")
    if task.worker_type is WorkerType.CAMPAIGN_EXECUTION and task.parent_agent != "campaign_sender":
        raise ValueError("campaign execution worker requires campaign_sender parent")
    if task.worker_type is WorkerType.FOLLOWUP_SCHEDULE and task.parent_agent != "followups":
        raise ValueError("follow-up scheduling worker requires followups parent")
    if task.worker_type is WorkerType.NUDGE_ELIGIBILITY and task.parent_agent != "nudges":
        raise ValueError("nudge eligibility worker requires nudges parent")
    if task.worker_type is WorkerType.REPLY_DISPOSITION and task.parent_agent != "reply_reader":
        raise ValueError("reply disposition worker requires reply_reader parent")
    if task.attempt < 1 or task.attempt > task.max_attempts:
        raise ValueError("worker attempt exceeds policy")
    task.status = TaskStatus.RUNNING
    try:
        raw_output = handler(task.input)
        output = _OUTPUTS[task.worker_type].model_validate(raw_output)
        if task.worker_type is WorkerType.CAMPAIGN_EXECUTION and \
                output.campaign_id != task.input.campaign_id:
            raise ValueError("campaign worker result does not match its input campaign")
        if task.worker_type is WorkerType.FOLLOWUP_SCHEDULE and output.phone != task.input.phone:
            raise ValueError("follow-up worker result does not match its input phone")
        if task.worker_type is WorkerType.NUDGE_ELIGIBILITY and output.phone != task.input.phone:
            raise ValueError("nudge worker result does not match its input phone")
        if task.worker_type is WorkerType.REPLY_DISPOSITION and (
                output.phone != task.input.phone or output.message_id != task.input.message_id):
            raise ValueError("reply disposition result does not match its input message")
        if task.worker_type is WorkerType.DOCUMENT_KEY_NORMALIZATION and (
                output.phone != task.input.phone or output.message_id != task.input.message_id):
            raise ValueError("document worker result does not match its input message")
        if task.worker_type is WorkerType.FAQ_RESOLUTION and (
                output.phone != task.input.phone or output.message_id != task.input.message_id):
            raise ValueError("FAQ worker result does not match its input message")
        if task.worker_type is WorkerType.INBOUND_MESSAGE_EXECUTION and (
                output.phone != task.input.phone or output.message_id != task.input.message_id):
            raise ValueError("inbound worker result does not match its input message")
        task.output = output.model_dump()
        task.status = TaskStatus.SUCCEEDED
        return WorkerResult(task.task_id, task.worker_type, output)
    except Exception as exc:
        task.status = TaskStatus.FAILED
        # Inbound errors may carry private message text from an underlying
        # service exception; durable task telemetry keeps only the class.
        task.error = (exc.__class__.__name__ if task.worker_type is WorkerType.INBOUND_MESSAGE_EXECUTION
                      else str(exc)[:500])
        if isinstance(exc, TimeoutError) or "timeout" in exc.__class__.__name__.lower():
            task.error_kind = ErrorKind.TIMEOUT
        elif isinstance(exc, ValueError):
            task.error_kind = ErrorKind.VALIDATION
        elif exc.__class__.__module__.startswith(("requests", "httpx", "src.services.gemini_client")):
            task.error_kind = ErrorKind.PROVIDER
        else:
            task.error_kind = ErrorKind.INTERNAL
        raise


def accept_external_result(task: WorkerTask, raw_output: Dict[str, Any]) -> WorkerResult:
    """Validate a result returned by an out-of-process worker, such as host Claude CLI."""
    allowed = {
        WorkerType.CLAUDE_CONTENT: "claude_answers",
        WorkerType.BOT_COACH_CONTENT: "bot_coach",
    }
    if task.worker_type not in allowed:
        raise ValueError("external result is only supported for restricted Claude content tasks")
    if task.parent_agent != allowed[task.worker_type]:
        raise ValueError("external Claude result parent does not match worker type")
    task.status = TaskStatus.RUNNING
    try:
        output = _OUTPUTS[task.worker_type].model_validate(raw_output)
        task.output = output.model_dump()
        if output.worker_error:
            task.status = TaskStatus.FAILED
            task.error_kind = (ErrorKind.TIMEOUT if output.worker_error == "timeout" else ErrorKind.PROVIDER)
            task.error = "external provider worker failed"
        else:
            task.status = TaskStatus.SUCCEEDED
        return WorkerResult(task.task_id, task.worker_type, output)
    except Exception as exc:
        task.status = TaskStatus.FAILED
        task.error = str(exc)[:500]
        task.error_kind = ErrorKind.VALIDATION
        raise


_active: set[str] = set()
_active_lock = Lock()


def claim_parent(parent_id: str) -> bool:
    """Prevent duplicate dispatch in this process; DB state remains authoritative."""
    with _active_lock:
        if parent_id in _active:
            return False
        _active.add(parent_id)
        return True


def release_parent(parent_id: str) -> None:
    with _active_lock:
        _active.discard(parent_id)
