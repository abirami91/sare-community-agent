"""FastAPI routes for the deliberately small complaint workflow."""

from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, field_validator

from app import database
from app.followup import FollowupDecision, FollowupSettings, followup_decision
from app.notifications import format_notification
from app.speech import (
    AudioDecodeError,
    AudioValidationError,
    FasterWhisperTranscriber,
    TranscriptionError,
    default_stt_model,
    max_audio_bytes,
    transcribe_upload,
)
from app.translation import IndicTrans2Translator


@asynccontextmanager
async def lifespan(app: FastAPI):
    database.init_db()
    yield


app = FastAPI(
    title="SARE Community Complaint System",
    lifespan=lifespan,
    description="A simple complaint management system for the SARE community.",
)

STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

IntakeLanguage = Literal["english", "tamil", "hindi", "malayalam", "telugu", "kannada", "other"]


class Complaint(BaseModel):
    """Original request model retained for the backwards-compatible endpoint."""

    category: str
    location: str
    description: str


class DraftComplaint(BaseModel):
    """A human-reviewable English complaint. It is not a registered complaint."""

    block: str
    category: str
    issue: str
    description: str
    owner: str = "MAINTENANCE_TEAM"
    source_text: str | None = None
    source_language: str | None = None
    urgent: bool = False

    @field_validator("block", "category", "issue", "description", "owner")
    @classmethod
    def required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("source_text", "source_language")
    @classmethod
    def optional_text(cls, value: str | None) -> str | None:
        return value.strip() if value else None


class Confirmation(BaseModel):
    confirmed: Literal[True]


class StatusUpdate(BaseModel):
    status: Literal["OPEN", "ACKNOWLEDGED", "IN_PROGRESS", "RESOLVED", "CLOSED"]
    owner: str | None = None

    @field_validator("owner")
    @classmethod
    def owner_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class TypedComplaintIntake(BaseModel):
    """Typed multilingual input plus resident-supplied complaint fields.

    Translation is intentionally separate from field extraction: block,
    category, and issue are required rather than inferred from the text.
    """

    text: str
    language: IntakeLanguage
    input_style: Literal["native_script", "romanized", "code_mixed"] = "native_script"
    block: str
    category: str
    issue: str
    owner: str = "MAINTENANCE_TEAM"
    manual_english_description: str | None = None
    urgent: bool = False

    @field_validator("text", "block", "category", "issue", "owner")
    @classmethod
    def required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("manual_english_description")
    @classmethod
    def optional_english_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("must not be blank when supplied")
        return value


class VoiceIntakeMetadata(BaseModel):
    """Resident-provided context for a transcription preview, never extracted from speech."""

    block: str
    category: str
    issue: str
    owner: str = "MAINTENANCE_TEAM"
    urgent: bool = False
    language: IntakeLanguage | None = None
    input_style: Literal["native_script", "romanized", "code_mixed"] | None = None

    @field_validator("block", "category", "issue", "owner")
    @classmethod
    def required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

# Construction is cheap; model libraries and weights load only on the first
# supported native-script request and are then retained for the process.
_translation_adapter = IndicTrans2Translator()
_speech_transcriber = FasterWhisperTranscriber()
DEFAULT_STT_MODEL = default_stt_model()


def get_translation_adapter() -> IndicTrans2Translator:
    """Dependency seam for offline tests and later adapter replacement."""
    return _translation_adapter


def get_speech_transcriber() -> FasterWhisperTranscriber:
    """Dependency seam for offline voice-intake tests."""
    return _speech_transcriber


def _draft_payload(draft: DraftComplaint) -> dict:
    return draft.model_dump(exclude={"urgent"})


def _ensure_not_explicit_urgent(draft: DraftComplaint) -> None:
    # This does not infer emergencies from text. A UI/client must explicitly flag
    # danger and direct the resident to a human/emergency path.
    if draft.urgent:
        raise HTTPException(
            status_code=409,
            detail="Urgent danger requires immediate human/emergency assistance; it is not queued for normal 24/48-hour follow-up.",
        )


def _draft_for_response(draft: dict) -> dict:
    """Expose the original and English text without changing stored content."""
    draft["confirmation_required"] = draft["confirmed_complaint_id"] is None
    draft["original_text"] = draft.get("source_text")
    draft["english_draft"] = draft["description"]
    return draft


def _intake_not_ready(
    intake: TypedComplaintIntake, status: str, error: str, translation_provider: str | None = None
) -> dict:
    """Return a clear correction state without creating a draft or complaint."""
    return {
        "intake_status": status,
        "needs_manual_english_review": True,
        "draft_id": None,
        "original_text": intake.text,
        "source_language": intake.language,
        "input_style": intake.input_style,
        "english_draft": None,
        "translation_status": status,
        "translation_provider": translation_provider,
        "translation_error": error,
        "confirmation_required": False,
    }


def _queue_bilingual_notification(complaint: dict, event_type: str) -> bool:
    """Snapshot pending local content once; this function never delivers it."""
    content = format_notification(complaint, event_type)
    return database.record_notification_event(
        complaint["complaint_id"],
        content.event_type,
        recipient=content.recipient,
        english_message=content.english,
        tamil_message=content.tamil,
        delivery_state=content.delivery_state,
    )


@app.get("/", include_in_schema=False)
def resident_interface():
    """Serve the local, resident-facing review-first interface."""
    return FileResponse(STATIC_DIR / "index.html")


@app.post("/complaints", status_code=201)
def register_complaint(complaint: Complaint):
    """Legacy immediate-registration endpoint; kept unchanged for old consumers."""
    complaint_id = database.save_complaint(complaint.category, complaint.location, complaint.description)
    return {
        "complaint_id": complaint_id,
        "category": complaint.category,
        "location": complaint.location,
        "description": complaint.description,
        "status": "OPEN",
    }


@app.get("/complaints")
def get_complaints():
    return database.get_all_complaints()


@app.get("/complaints/{complaint_id}/notification-preview")
def notification_preview(complaint_id: int, event_type: str = Query(default="COMPLAINT_REGISTERED")):
    """Read-only bilingual content preview. It does not enqueue, send, or mark delivery."""
    complaint = database.get_complaint(complaint_id)
    if complaint is None:
        raise HTTPException(status_code=404, detail="Complaint not found")
    return {"complaint_id": complaint_id, **asdict(format_notification(complaint, event_type))}


@app.post("/complaint-drafts", status_code=201)
def create_complaint_draft(draft: DraftComplaint):
    _ensure_not_explicit_urgent(draft)
    saved = database.create_draft(_draft_payload(draft))
    return _draft_for_response(saved)


@app.get("/complaint-drafts/{draft_id}")
def get_complaint_draft(draft_id: int):
    draft = database.get_draft(draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Draft not found")
    return _draft_for_response(draft)


@app.put("/complaint-drafts/{draft_id}")
def correct_complaint_draft(draft_id: int, draft: DraftComplaint):
    _ensure_not_explicit_urgent(draft)
    saved = database.update_draft(draft_id, _draft_payload(draft))
    if saved is None:
        raise HTTPException(status_code=409, detail="Draft not found or has already been confirmed")
    return _draft_for_response(saved)


@app.post("/complaint-intake/typed", status_code=201)
def create_typed_complaint_intake(intake: TypedComplaintIntake):
    """Create a reviewable English draft from typed input; never registers a complaint."""
    if intake.urgent:
        raise HTTPException(
            status_code=409,
            detail="Urgent danger requires immediate human/emergency assistance; it is not queued for normal intake.",
        )

    translation_error = None
    translation_provider = None
    if intake.language == "english":
        english_draft = intake.text
        translation_status = "ENGLISH_SOURCE_NO_TRANSLATION"
    elif intake.language == "other":
        if intake.manual_english_description is None:
            return _intake_not_ready(
                intake,
                "NEEDS_MANUAL_ENGLISH_REVIEW",
                "The selected language is not configured for local translation; enter a resident-reviewed English description.",
            )
        english_draft = intake.manual_english_description
        translation_status = "MANUAL_ENGLISH_PROVIDED_FOR_UNSUPPORTED_LANGUAGE"
    elif intake.input_style != "native_script":
        if intake.manual_english_description is None:
            return _intake_not_ready(
                intake,
                "NEEDS_MANUAL_ENGLISH_REVIEW",
                "Romanized and code-mixed input is not translated as verified native-script text.",
            )
        english_draft = intake.manual_english_description
        translation_status = "MANUAL_ENGLISH_PROVIDED_FOR_UNSUPPORTED_INPUT_STYLE"
    else:
        translation_provider = "local_indictrans2"
        try:
            english_draft = get_translation_adapter().translate_native_script(intake.text, intake.language)
            translation_status = "TRANSLATED_LOCAL_INDIC_TRANS2"
        except Exception as exc:
            translation_error = str(exc)
            if intake.manual_english_description is None:
                return _intake_not_ready(
                    intake, "TRANSLATION_FAILED", translation_error, translation_provider
                )
            english_draft = intake.manual_english_description
            translation_status = "MANUAL_ENGLISH_PROVIDED_AFTER_TRANSLATION_FAILURE"

    draft = DraftComplaint(
        block=intake.block,
        category=intake.category,
        issue=intake.issue,
        description=english_draft,
        owner=intake.owner,
        source_text=intake.text,
        source_language=intake.language,
    )
    saved = database.create_draft(
        {
            **_draft_payload(draft),
            "input_style": intake.input_style,
            "translation_status": translation_status,
            "translation_provider": translation_provider,
            "translation_error": translation_error,
        }
    )
    response = _draft_for_response(saved)
    response["intake_status"] = "DRAFT_READY_FOR_RESIDENT_REVIEW"
    response["needs_manual_english_review"] = translation_status.startswith("MANUAL_")
    return response


@app.post(
    "/complaint-intake/voice",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                content_type: {"schema": {"type": "string", "format": "binary"}}
                for content_type in (
                    "audio/wav", "audio/x-wav", "audio/mpeg", "audio/mp3", "audio/mp4",
                    "audio/ogg", "audio/webm", "audio/flac",
                )
            },
        }
    },
)
async def preview_voice_complaint_intake(
    request: Request,
    block: str = Query(...),
    category: str = Query(...),
    issue: str = Query(...),
    owner: str = Query(default="MAINTENANCE_TEAM"),
    urgent: bool = Query(default=False),
    language: IntakeLanguage | None = Query(default=None),
    input_style: Literal["native_script", "romanized", "code_mixed"] | None = Query(default=None),
    model: Literal["base", "small"] = Query(default=DEFAULT_STT_MODEL),
):
    """Return a raw local transcript preview; clients submit corrections to typed intake."""
    metadata = VoiceIntakeMetadata(
        block=block,
        category=category,
        issue=issue,
        owner=owner,
        urgent=urgent,
        language=language,
        input_style=input_style,
    )
    if metadata.urgent:
        raise HTTPException(
            status_code=409,
            detail="Urgent danger requires immediate human/emergency assistance; it is not queued for voice intake.",
        )

    upload_limit = max_audio_bytes()
    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > upload_limit:
        raise HTTPException(status_code=413, detail="Audio upload exceeds the configured size limit.")
    audio_chunks = []
    received_bytes = 0
    async for chunk in request.stream():
        received_bytes += len(chunk)
        if received_bytes > upload_limit:
            raise HTTPException(status_code=413, detail="Audio upload exceeds the configured size limit.")
        audio_chunks.append(chunk)
    audio = b"".join(audio_chunks)
    try:
        transcription = transcribe_upload(
            audio,
            request.headers.get("content-type"),
            model,
            transcriber=get_speech_transcriber(),
            language=metadata.language,
        )
    except AudioValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except AudioDecodeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except TranscriptionError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    transcript = transcription["transcript"]
    return {
        "voice_intake_status": "TRANSCRIPT_READY_FOR_RESIDENT_REVIEW",
        "transcript": transcript,
        "detected_language": transcription["detected_language"],
        "language_probability": transcription["language_probability"],
        "duration_seconds": transcription["duration_seconds"],
        "model": transcription["model"],
        "transcript_accuracy_not_verified": True,
        "audio_retained": False,
        "resident_metadata": metadata.model_dump(),
        "next_step": "Edit the transcript if needed, then submit it to POST /complaint-intake/typed. That endpoint still requires selected language and input_style before creating a draft.",
    }


@app.post("/complaint-drafts/{draft_id}/confirm", status_code=201)
def confirm_complaint_draft(draft_id: int, confirmation: Confirmation):
    # Literal[True] makes omission or false invalid rather than implicit registration.
    complaint = database.confirm_draft(draft_id)
    if complaint is None:
        draft = database.get_draft(draft_id)
        if draft is None:
            raise HTTPException(status_code=404, detail="Draft not found")
        raise HTTPException(status_code=409, detail="Draft has already been confirmed")
    _queue_bilingual_notification(complaint, "COMPLAINT_REGISTERED")
    return complaint


@app.post("/complaints/overdue-check")
def overdue_check(record_events: bool = Query(default=False)):
    """Evaluate overdue rules. Default is read-only; event recording is local-only."""
    settings = FollowupSettings(
        reminder_after=timedelta(hours=float(os.getenv("SARE_ACK_REMINDER_HOURS", "24"))),
        escalation_after=timedelta(hours=float(os.getenv("SARE_ESCALATION_HOURS", "48"))),
    )
    now = datetime.now(timezone.utc)
    actionable = []
    for complaint in database.get_all_complaints_for_followup():
        decision = followup_decision(complaint, now, settings)
        if decision == FollowupDecision.NONE:
            continue
        full_complaint = database.get_complaint(complaint["complaint_id"])
        event_recorded = _queue_bilingual_notification(full_complaint or complaint, decision.value) if record_events else False
        actionable.append(
            {
                "complaint_id": complaint["complaint_id"],
                "decision": decision.value,
                "event_recorded": event_recorded,
            }
        )
    return {"checked_at": now.isoformat(), "record_events": record_events, "actionable": actionable}


@app.get("/notification-events")
def notification_events():
    """Reviewable local queue only; no provider, network request, or call is made."""
    return database.get_notification_events()


@app.get("/complaints/{complaint_id}")
def get_complaint_detail(complaint_id: int):
    complaint = database.get_complaint(complaint_id)
    if complaint is None:
        raise HTTPException(status_code=404, detail="Complaint not found")
    return complaint


@app.patch("/complaints/{complaint_id}")
def update_complaint(complaint_id: int, update: StatusUpdate):
    previous = database.get_complaint(complaint_id)
    complaint, error = database.update_complaint_status(complaint_id, update.status, update.owner)
    if error == "NOT_FOUND":
        raise HTTPException(status_code=404, detail="Complaint not found")
    if error == "INVALID_TRANSITION":
        raise HTTPException(status_code=409, detail="Invalid status transition")
    if previous is not None and previous["status"] != complaint["status"]:
        status_event = {
            "ACKNOWLEDGED": "STATUS_ACKNOWLEDGED",
            "IN_PROGRESS": "STATUS_IN_PROGRESS",
            "RESOLVED": "STATUS_RESOLVED",
        }.get(complaint["status"])
        if status_event:
            _queue_bilingual_notification(complaint, status_event)
    return complaint
