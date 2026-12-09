"""FastAPI routes for the deliberately small complaint workflow."""

from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import os
import re
from pathlib import Path
from typing import Literal
import hashlib
import logging
import secrets
import threading
from fastapi.responses import JSONResponse

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from app import database
from app.extraction import CATEGORY_ISSUES, detect_input_style, suggest_details
from app.assisted_extraction import extract as assisted_extract
from app.followup import FollowupDecision, FollowupSettings, followup_decision
from app.notifications import format_notification
from app.speech import (
    AudioDecodeError,
    AudioValidationError,
    UnsupportedAudioError,
    NoRecognizableSpeechError,
    GoogleSpeechV2Transcriber,
    SpeechQuotaExceededError,
    SpeechConfigurationError,
    TranscriptionError,
    max_audio_bytes,
    public_voice_configuration,
    transcribe_upload,
)
from app.translation import (
    GoogleCloudNmtTranslator,
    TranslationResult,
    TranslationUnavailableError,
    supports_automatic_translation,
)



@asynccontextmanager
async def lifespan(app: FastAPI):
    database.init_db()
    # This validates mode and character limits only. It does not create a
    # Google client, inspect ADC, or make a network request.
    get_translation_adapter().validate_configuration()
    from app.telephone_jobs import start_worker
    stop, thread = start_worker()
    from app.tts import start_worker as start_tts_worker
    tts_stop, tts_thread = start_tts_worker()
    try:
        yield
    finally:
        stop.set()
        tts_stop.set()
        thread.join(timeout=2)
        tts_thread.join(timeout=2)


app = FastAPI(
    title="SARE Community Complaint System",
    lifespan=lifespan,
    description="A simple complaint management system for the SARE community.",
)

VOICE_LOGGER = logging.getLogger("uvicorn.error")

STATIC_DIR = Path(__file__).resolve().parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

from app.maintenance import router as maintenance_router
app.include_router(maintenance_router)
from app.admin import router as admin_router
app.include_router(admin_router)

IntakeLanguage = Literal["english", "tamil", "hindi", "malayalam", "telugu", "kannada", "other"]
ResidentLanguage = Literal["english", "tamil", "hindi", "malayalam", "telugu", "kannada"]
ResidentCategory = Literal[
    "WATER", "LIFT", "ELECTRICAL", "PLUMBING", "CLEANLINESS", "SECURITY", "OTHER"
]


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


class ResidentTextIntake(BaseModel):
    """Minimal, translation-free starting point for the resident workflow."""

    description: str
    language: ResidentLanguage

    @field_validator("description")
    @classmethod
    def description_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        # Retain the resident's reviewed wording exactly; only blankness is normalized.
        return value


class ResidentReview(ResidentTextIntake):
    """Resident corrections before a normal review draft is created."""

    category: ResidentCategory | None = None
    location: str | None = None
    duration_text: str | None = None
    intake_mode: Literal["typed", "voice"] = "typed"

    @field_validator("location", "duration_text")
    @classmethod
    def optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

# Construction is cheap and safe: the Google client is imported only for an
# explicitly enabled live translation request. Mock mode is the default.
_translation_adapter = GoogleCloudNmtTranslator()
_google_speech_transcriber = GoogleSpeechV2Transcriber()


def get_translation_adapter() -> GoogleCloudNmtTranslator:
    """Dependency seam for offline tests and future provider replacement."""
    return _translation_adapter


def get_speech_transcriber() -> GoogleSpeechV2Transcriber:
    return _google_speech_transcriber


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
    draft["confirmation_required"] = draft["confirmed_complaint_id"] is None and draft.get("cancelled_at") is None
    draft["original_text"] = draft.get("source_text")
    draft["english_draft"] = draft["description"]
    return draft


def _resident_candidate(
    description: str,
    language: ResidentLanguage,
    *,
    category: ResidentCategory | None = None,
    location: str | None = None,
    duration_text: str | None = None,
    intake_mode: Literal["typed", "voice"] = "typed",
    use_assistance: bool = True,
) -> dict:
    """Return conservative suggestions and one clarification, without persisting."""
    from time import perf_counter
    extraction_started = perf_counter()
    suggestions = suggest_details(description)
    deterministic_latency_ms = round((perf_counter() - extraction_started) * 1000, 2)
    assisted = assisted_extract(description, deterministic_latency_ms) if use_assistance else None
    model = assisted[0] if assisted else None
    selected_category = category or (model.category if model else suggestions.category)
    selected_location = location or (model.location if model else suggestions.location)
    selected_duration = duration_text or (model.duration if model else None) or suggestions.duration_text
    normalized = assisted[1] if assisted and not duration_text else None
    normalized_duration = (f"{normalized[0]} {normalized[1]}{'s' if normalized[0] != 1 else ''}" if normalized else None)
    if not duration_text and model and suggestions.duration_text:
        # An independently recognized range must not be reduced to the model's
        # single-number substring. Canonicalize only the narrow, grounded Tamil
        # transliterations supported by both the model and deterministic rules.
        if re.fullmatch(r"\d+\s*(?:-|–|to|or|\s)\s*\d+\s*(?:naal(?:a|aga)?|nala)", suggestions.duration_text, re.I):
            selected_duration = suggestions.duration_text
            normalized_duration = None
        elif normalized_duration and re.fullmatch(r"(?:2|3|rendu|moonu)\s*(?:naal(?:a|aga)?|nala)", model.duration or "", re.I):
            selected_duration = normalized_duration
    follow_up = None
    if not selected_location:
        follow_up = "Which block or location is this in?"
    elif not selected_category:
        follow_up = "What kind of issue is this?"
    return {
        "resident_intake_status": "NEEDS_ONE_DETAIL" if follow_up else "READY_FOR_REVIEW",
        "original_description": description,
        "language": language,
        "intake_mode": intake_mode,
        "category": selected_category,
        "location": selected_location,
        "duration_text": selected_duration,
        "normalized_duration": normalized_duration,
        "suggestions": suggestions.response(),
        "follow_up": follow_up,
        "confirmation_required": True,
        "translation_invoked": False,
    }


def _create_resident_draft(review: ResidentReview, intake_mode: Literal["typed", "voice"]) -> dict:
    """Create a review-only draft whose description remains in the resident's language."""
    candidate = _resident_candidate(
        review.description,
        review.language,
        category=review.category,
        location=review.location,
        duration_text=review.duration_text,
        intake_mode=intake_mode,
        use_assistance=False,
    )
    if candidate["follow_up"]:
        return candidate

    category = candidate["category"]
    location = candidate["location"]
    assert isinstance(category, str) and isinstance(location, str)
    saved = database.create_draft(
        {
            "block": location,
            "category": category,
            "issue": CATEGORY_ISSUES[category],
            "description": review.description,
            "owner": "MAINTENANCE_TEAM",
            "source_text": review.description,
            "source_language": review.language,
            "input_style": detect_input_style(review.description),
            "translation_status": "NOT_REQUESTED_RESIDENT_ORIGINAL",
            "translation_provider": None,
            "translation_error": None,
            "intake_mode": intake_mode,
            "description_language": review.language,
            "reported_duration_text": candidate["duration_text"],
            "extraction_status": candidate["suggestions"]["extraction_version"],
        }
    )
    response = _draft_for_response(saved)
    response.update(candidate)
    response.update(
        {
            "resident_intake_status": "DRAFT_READY_FOR_RESIDENT_CONFIRMATION",
            "draft_id": saved["draft_id"],
            "original_description": review.description,
            "translation_invoked": False,
        }
    )
    return response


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


async def _read_audio_request(request: Request) -> bytes:
    """Bound an uploaded recording before it reaches an STT provider."""
    upload_limit = max_audio_bytes()
    content_length = request.headers.get("content-length")
    if content_length and content_length.isdigit() and int(content_length) > upload_limit:
        VOICE_LOGGER.warning("speech_diagnostic stage=pre_provider result=upload_too_large")
        raise HTTPException(status_code=413, detail="Audio upload exceeds the configured size limit.")
    audio_chunks = []
    received_bytes = 0
    async for chunk in request.stream():
        received_bytes += len(chunk)
        if received_bytes > upload_limit:
            VOICE_LOGGER.warning("speech_diagnostic stage=pre_provider result=upload_too_large")
            raise HTTPException(status_code=413, detail="Audio upload exceeds the configured size limit.")
        audio_chunks.append(chunk)
    return b"".join(audio_chunks)


def _transcribe_resident_audio(audio: bytes, request: Request, model: str, language: str | None) -> dict:
    try:
        return transcribe_upload(
            audio,
            request.headers.get("content-type"),
            model,
            transcriber=get_speech_transcriber(),
            language=language,
        )
    except UnsupportedAudioError as exc:
        VOICE_LOGGER.warning('speech_diagnostic stage=pre_provider result=unsupported_format')
        raise HTTPException(status_code=415, detail=str(exc), headers={'X-SARE-Voice-Error': 'unsupported_format'}) from exc
    except (AudioValidationError, AudioDecodeError) as exc:
        VOICE_LOGGER.warning("speech_diagnostic stage=pre_provider result=audio_validation_failed")
        raise HTTPException(status_code=422, detail=str(exc), headers={'X-SARE-Voice-Error': 'recording_failed'}) from exc
    except SpeechConfigurationError as exc:
        VOICE_LOGGER.warning("speech_diagnostic stage=pre_provider result=configuration_error")
        raise HTTPException(status_code=503, detail=str(exc), headers={'X-SARE-Voice-Error': 'provider_unavailable'}) from exc
    except SpeechQuotaExceededError as exc:
        VOICE_LOGGER.warning("speech_diagnostic stage=transcription result=quota_exceeded")
        raise HTTPException(status_code=429, detail=str(exc), headers={'X-SARE-Voice-Error': 'quota_exceeded'}) from exc
    except NoRecognizableSpeechError as exc:
        VOICE_LOGGER.info('speech_diagnostic stage=transcription result=no_recognizable_speech')
        raise HTTPException(status_code=422, detail=str(exc), headers={'X-SARE-Voice-Error': 'no_speech'}) from exc
    except TranscriptionError as exc:
        VOICE_LOGGER.warning("speech_diagnostic stage=transcription result=unavailable error_class=%s", type(exc).__name__)
        raise HTTPException(status_code=503, detail=str(exc), headers={'X-SARE-Voice-Error': 'provider_unavailable'}) from exc


@app.get("/", include_in_schema=False)
def home_interface():
    return FileResponse(STATIC_DIR / "home.html")


@app.get("/resident", include_in_schema=False)
def resident_interface():
    """Serve the resident-facing review-first interface."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get('/staff', include_in_schema=False)
def staff_interface():
    return FileResponse(STATIC_DIR / 'staff.html', headers={'Cache-Control': 'no-store'})


class StaffLogin(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=512)


@app.post('/staff/api/login')
async def staff_login(credentials: StaffLogin, request: Request):
    from app import admin, maintenance
    admin_user = credentials.username in admin.users()
    worker_user = credentials.username in maintenance.users()
    if admin_user and worker_user:
        raise HTTPException(503, 'Staff usernames must be unique')
    if worker_user:
        response = await maintenance.login(request, maintenance.Login(**credentials.model_dump()))
        destination = '/maintenance'
    else:
        response = await admin.login(admin.Login(**credentials.model_dump()), request)
        destination = '/admin'
    # Preserve the role-specific secure session cookie from the existing login.
    import json
    response.body = json.dumps({'destination': destination}).encode('utf-8')
    response.headers['content-length'] = str(len(response.body))
    return response


@app.get("/voice-intake/config")
def voice_intake_config():
    """Expose only browser-safe recording settings, never project or credentials."""
    return public_voice_configuration()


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
                "The selected language is not configured for automatic translation; enter a resident-reviewed English description.",
            )
        english_draft = intake.manual_english_description
        translation_status = "MANUAL_ENGLISH_PROVIDED_FOR_UNSUPPORTED_LANGUAGE"
    elif not supports_automatic_translation(intake.language, intake.input_style):
        if intake.manual_english_description is None:
            return _intake_not_ready(
                intake,
                "NEEDS_MANUAL_ENGLISH_REVIEW",
                "This language/input style is not configured for verified automatic translation; enter a resident-reviewed English description.",
            )
        english_draft = intake.manual_english_description
        translation_status = "MANUAL_ENGLISH_PROVIDED_FOR_UNSUPPORTED_INPUT_STYLE"
    else:
        adapter = get_translation_adapter()
        translation_provider = getattr(adapter, "provider_name", "google_cloud_translation_v3")
        try:
            result = adapter.translate_native_script(intake.text, intake.language)
            # A string keeps older test adapters and downstream extensions
            # usable while the first-party adapter carries exact provenance.
            if isinstance(result, TranslationResult):
                english_draft = result.text
                translation_provider = result.provider
                translation_status = result.status
            else:
                english_draft = result
                translation_status = "TRANSLATED_GOOGLE_CLOUD_NMT"
        except TranslationUnavailableError as exc:
            translation_error = str(exc)
            if intake.manual_english_description is None:
                return _intake_not_ready(
                    intake, exc.intake_status, translation_error, translation_provider
                )
            english_draft = intake.manual_english_description
            translation_status = "MANUAL_ENGLISH_PROVIDED_AFTER_TRANSLATION_FAILURE"
        except Exception:
            translation_error = "Translation could not prepare an English draft. Enter a resident-reviewed English description."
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


@app.post("/resident-intake/text")
def prepare_resident_text_intake(intake: ResidentTextIntake):
    """Suggest only explicit details from resident text; never translate or register."""
    return _resident_candidate(intake.description, intake.language, intake_mode="typed")


@app.post("/resident-intake/review", status_code=201)
def prepare_resident_review(review: ResidentReview):
    """Create an unregistered original-language draft when essentials are confirmed."""
    return _create_resident_draft(review, review.intake_mode)


@app.put("/resident-intake/drafts/{draft_id}")
def correct_resident_review(draft_id: int, review: ResidentReview):
    """Save a resident-language correction without invoking the legacy translation flow."""
    current = database.get_draft(draft_id)
    if current is None:
        raise HTTPException(status_code=404, detail="Draft not found")
    if current["confirmed_complaint_id"] is not None:
        raise HTTPException(status_code=409, detail="Draft has already been confirmed")
    candidate = _resident_candidate(
        review.description,
        review.language,
        category=review.category,
        location=review.location,
        duration_text=review.duration_text,
        intake_mode=review.intake_mode,
        use_assistance=False,
    )
    if candidate["follow_up"]:
        return candidate
    category = candidate["category"]
    location = candidate["location"]
    assert isinstance(category, str) and isinstance(location, str)
    saved = database.update_draft(
        draft_id,
        {
            "block": location,
            "category": category,
            "issue": CATEGORY_ISSUES[category],
            "description": review.description,
            "owner": current["owner"],
            "source_text": review.description,
            "source_language": review.language,
            "reported_duration_text": candidate["duration_text"],
        },
    )
    assert saved is not None
    response = _draft_for_response(saved)
    response.update(candidate)
    response.update(
        {
            "resident_intake_status": "DRAFT_READY_FOR_RESIDENT_CONFIRMATION",
            "draft_id": draft_id,
            "original_description": review.description,
            "translation_invoked": False,
        }
    )
    return response


@app.post(
    "/resident-intake/voice",
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                content_type: {"schema": {"type": "string", "format": "binary"}}
                for content_type in (
                    "audio/wav", "audio/x-wav", "audio/mpeg", "audio/mp3", "audio/mp4", "audio/aac",
                    "audio/aac", "audio/ogg", "audio/webm", "audio/flac",
                )
            },
        }
    },
)
async def prepare_resident_voice_intake(
    request: Request,
    language: str | None = Query(default=None),
    transcript_only: bool = False,

):
    """Transcribe one recording, then return original-language review suggestions.

    The transcript is not persisted, translated, or registered by this endpoint.
    """
    supported = {"english", "tamil", "hindi", "malayalam", "telugu", "kannada"}
    automatic = language in (None, 'auto')
    if not automatic and language not in supported:
        VOICE_LOGGER.info('speech_diagnostic stage=route_validation result=invalid_language')
        raise HTTPException(status_code=422, detail="Select a supported voice language.")
    audio = await _read_audio_request(request)
    transcription = _transcribe_resident_audio(audio, request, "chirp_3", None if automatic else language)
    detected = (transcription.get('detected_language') or '').split('-')[0].lower()
    candidate_language = ({'en': 'english', 'ta': 'tamil', 'hi': 'hindi', 'ml': 'malayalam',
                           'te': 'telugu', 'kn': 'kannada'}.get(detected) if automatic else language)
    if candidate_language and not transcript_only:
        from starlette.concurrency import run_in_threadpool
        candidate = await run_in_threadpool(
            _resident_candidate, transcription["transcript"], candidate_language, intake_mode="voice"
        )
    else:
        # Transcript-only requests avoid repeating extraction in the browser chat.
        # An absent or unsupported language is never labeled as English.
        candidate = {"language": candidate_language, "intake_mode": "voice", "original_description": transcription["transcript"]}

    candidate.update(
        {
            "transcript": transcription["transcript"],
            "detected_language": transcription.get("detected_language"),
            "language_supported": candidate_language is not None,
            "transcript_review_required": automatic,
            "language_probability": transcription.get("language_probability"),
            "duration_seconds": transcription["duration_seconds"],
            "model": transcription["model"],
            "provider": transcription.get("provider", "google_stt_v2"),
            "transcript_accuracy_not_verified": True,
            "audio_retained": False,
        }
    )
    return candidate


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

):
    """Return a raw transcript preview; clients submit corrections to typed intake."""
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

    audio = await _read_audio_request(request)
    transcription = _transcribe_resident_audio(audio, request, "chirp_3", metadata.language)

    transcript = transcription["transcript"]
    return {
        "voice_intake_status": "TRANSCRIPT_READY_FOR_RESIDENT_REVIEW",
        "transcript": transcript,
        "detected_language": transcription["detected_language"],
        "language_probability": transcription["language_probability"],
        "duration_seconds": transcription["duration_seconds"],
        "model": transcription["model"],
        "provider": transcription.get("provider", "google_stt_v2"),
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
        if draft.get("cancelled_at") is not None:
            raise HTTPException(status_code=409, detail="Draft was cancelled")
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

# Resident sessions are deliberately process-local. Tracking credentials are
# stored as hashes so that a server restart does not invalidate tracking.
_chat_sessions: dict[str, dict] = {}
_chat_lock = threading.RLock()


@app.middleware("http")
async def protect_operator_routes(request: Request, call_next):
    path = request.url.path
    protected = (path.startswith('/complaints') or path.startswith('/complaint-drafts')
                 or path.startswith('/resident-intake/drafts') or path.startswith('/notification-events')
                 or path.startswith('/complaint-intake/typed') or path.startswith('/telephone-jobs'))
    if protected:
        admin_key = os.getenv('SARE_ADMIN_KEY')
        supplied = request.headers.get('x-sare-admin-key', '')
        if not admin_key or not secrets.compare_digest(admin_key, supplied):
            return JSONResponse(status_code=404, content={'detail': 'Not found'})
    return await call_next(request)


class ChatStart(BaseModel):
    description: str
    language: ResidentLanguage
    intake_mode: Literal['typed', 'voice'] = 'typed'

    @field_validator('description')
    @classmethod
    def valid_description(cls, value):
        if not value.strip() or len(value) > 5000:
            raise ValueError('Please enter a complaint of up to 5000 characters')
        return value


class ChatReview(ResidentReview):
    pass


class TrackingRequest(BaseModel):
    complaint_id: int
    access_code: str


def _session(token: str) -> dict:
    session = _chat_sessions.get(token)
    if session is None:
        raise HTTPException(404, 'Conversation not found; start a new conversation')
    return session


@app.post('/chat/sessions')
def chat_start(data: ChatStart):
    token = secrets.token_urlsafe(32)
    # Keep resident chat deterministic; optional assisted extraction remains
    # confined to its existing explicitly configured intake endpoint.
    candidate = _resident_candidate(data.description, data.language, intake_mode=data.intake_mode, use_assistance=False)
    from app.telephone import routine_safe
    with _chat_lock:
        _chat_sessions[token] = {'candidate': candidate, 'draft_id': None, 'state': 'review',
                                 'original_transcript': data.description if data.intake_mode == 'voice' else None,
                                 'routine_blocked': not routine_safe(data.description)}
    return {'session': token, **candidate}


@app.put('/chat/sessions/{token}')
def chat_review(token: str, review: ChatReview):
    with _chat_lock:
        session = _session(token)
        if session['state'] != 'review':
            raise HTTPException(409, 'Conversation is closed')
        from app.telephone import routine_safe
        session['routine_blocked'] = session.get('routine_blocked', False) or not routine_safe(review.description)
        if session['draft_id']:
            candidate = correct_resident_review(session['draft_id'], review)
        else:
            candidate = _create_resident_draft(review, review.intake_mode)
        session['candidate'] = candidate
        session['draft_id'] = candidate.get('draft_id') or session['draft_id']
        if session['draft_id'] and session.get('original_transcript'):
            with database._connect() as conn:
                conn.execute('UPDATE complaint_drafts SET original_transcript=? WHERE id=?',
                             (session['original_transcript'], session['draft_id']))
        if session['draft_id'] and session['routine_blocked']:
            with database._connect() as conn:
                conn.execute('UPDATE complaint_drafts SET routine_notification_blocked=1 WHERE id=?', (session['draft_id'],))
        return candidate


@app.post('/chat/sessions/{token}/cancel')
def chat_cancel(token: str):
    with _chat_lock:
        session = _session(token)
        if session['state'] != 'review':
            raise HTTPException(409, 'Conversation is closed')
        if session['draft_id']:
            database.cancel_draft(session['draft_id'])
        session['state'] = 'cancelled'
        return {'status': 'cancelled'}


@app.post('/chat/sessions/{token}/confirm')
def chat_confirm(token: str, confirmation: Confirmation):
    with _chat_lock:
        session = _session(token)
        if session['state'] != 'review' or not session['draft_id'] or session['candidate'].get('follow_up'):
            raise HTTPException(409, 'Review the complaint before confirmation')
        code = secrets.token_urlsafe(24)
        with database.immediate_transaction() as conn:
            complaint = database.confirm_draft(session['draft_id'], conn)
            if complaint is None:
                raise HTTPException(409, 'Complaint already confirmed or cancelled')
            conn.execute('INSERT INTO resident_tracking VALUES (?, ?)',
                         (complaint['complaint_id'], hashlib.sha256(code.encode()).hexdigest()))
            content = format_notification(complaint, 'COMPLAINT_REGISTERED')
            database.record_notification_event(complaint['complaint_id'], content.event_type,
                recipient=content.recipient, english_message=content.english,
                tamil_message=content.tamil, delivery_state=content.delivery_state, conn=conn)
        session['state'] = 'confirmed'
        return {'complaint_id': complaint['complaint_id'], 'status': complaint['status'], 'access_code': code}


@app.post('/chat/track')
def chat_track(request: TrackingRequest):
    digest = hashlib.sha256(request.access_code.encode()).hexdigest()
    with database._connect() as conn:
        row = conn.execute('SELECT token_hash FROM resident_tracking WHERE complaint_id=?', (request.complaint_id,)).fetchone()
    if row is None or not secrets.compare_digest(row['token_hash'], digest):
        raise HTTPException(404, 'Complaint ID or access code is incorrect')
    complaint = database.get_complaint(request.complaint_id)
    if complaint is None:
        raise HTTPException(404, 'Complaint ID or access code is incorrect')
    from app.lifecycle import effective
    with database._connect() as conn:
        row = conn.execute('SELECT * FROM complaints WHERE id=?', (complaint['complaint_id'],)).fetchone()
        status = effective(conn, row)
    return {'complaint_id': complaint['complaint_id'], 'status': status}


@app.get('/telephone-jobs')
def telephone_jobs():
    with database._connect() as conn:
        return [dict(row) for row in conn.execute('SELECT id, complaint_id, role, language, status, provider, provider_call_id, failure_detail, created_at, updated_at FROM telephone_jobs ORDER BY id')]
