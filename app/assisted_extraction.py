"""Optional, fail-closed-to-deterministic resident extraction."""
import json
import logging
import os
import time
import unicodedata

from evaluations.complaint_understanding.duration import normalize_duration
from evaluations.complaint_understanding.gemini_adapter import (
    AdapterError, ConfigurationError, GeminiAdapter, InputLimitExceeded,
    InvalidModelResponse, PROMPT_VERSION, ProviderUnavailable, QuotaExceeded,
    validate_output,
)

logger = logging.getLogger('sare.extraction')


def get_adapter():
    return GeminiAdapter()


def extract(text, deterministic_latency_ms=None):
    """Return validated model suggestions or None. Log metadata only."""
    if os.getenv('SARE_GEMINI_EXTRACTION_ENABLED', '').strip().lower() not in ('1', 'true', 'yes'):
        logger.warning('extraction_diagnostic %s', json.dumps({'backend': 'deterministic', 'version': 'resident-rules-v1', 'validation': 'not_applicable', 'fallback_reason': 'disabled', 'selected_backend': 'deterministic', 'input_tokens': None, 'output_tokens': None, 'estimated_usd': None, 'latency_ms': deterministic_latency_ms}))
        return None
    start = time.perf_counter()
    configured_mode = os.getenv('SARE_LLM_MODE', 'mock').strip().lower()
    if configured_mode not in ('mock', 'live'):
        configured_mode = 'invalid'
    metadata = {'backend': 'gemini', 'configured_mode': configured_mode, 'version': PROMPT_VERSION, 'validation': 'failed',
                'fallback_reason': None, 'input_tokens': None, 'output_tokens': None, 'estimated_usd': None}
    try:
        result = get_adapter().understand(text)
        value = validate_output(text, result.understanding.model_dump())
        duration = value.duration
        # The model must quote the resident's actual wording, including vague phrases.
        if duration is not None and (not duration.strip() or len(duration) > 200 or
                unicodedata.normalize('NFC', duration).casefold() not in unicodedata.normalize('NFC', text).casefold()):
            raise InvalidModelResponse('Duration is not a source substring.')
        metadata.update(validation='valid', input_tokens=result.input_tokens,
                        output_tokens=result.output_tokens, estimated_usd=result.estimated_usd)
        normalized = normalize_duration(duration)
        return value, normalized
    except QuotaExceeded:
        metadata['fallback_reason'] = 'quota_exceeded'
    except InvalidModelResponse:
        metadata['fallback_reason'] = 'invalid_output'
    except InputLimitExceeded:
        metadata['fallback_reason'] = 'input_limit'
    except ConfigurationError:
        metadata['fallback_reason'] = 'configuration'
    except TimeoutError:
        metadata['fallback_reason'] = 'timeout'
    except (ProviderUnavailable, AdapterError):
        metadata['fallback_reason'] = 'provider_unavailable'
    except Exception:
        # No exception text or traceback: SDK errors can contain resident content.
        metadata['fallback_reason'] = 'unexpected_error'
    finally:
        metadata['selected_backend'] = 'gemini' if metadata['validation'] == 'valid' else 'deterministic'
        metadata['latency_ms'] = round((time.perf_counter() - start) * 1000, 2)
        logger.warning('extraction_diagnostic %s', json.dumps(metadata))
    return None
