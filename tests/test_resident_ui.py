from pathlib import Path
from app import main


def files():
    path = Path(main.resident_interface().path)
    return path.read_text(encoding='utf-8'), (path.parent / 'app.js').read_text(encoding='utf-8')


def test_chat_page_has_languages_and_controls():
    html, script = files()
    for language in ('Tamil', 'Hindi', 'Malayalam', 'Telugu', 'Kannada', 'English'):
        assert language in html
    for text in ('Report a complaint', 'Track a complaint', 'Confirm', 'Correct', 'Cancel', 'Start new conversation'):
        assert text in script
    assert 'id="input"' in html and 'id="mic"' in html
    assert 'translation' not in script.lower()


def test_chat_uses_private_tracking_and_confirmation():
    _, script = files()
    assert '/chat/sessions' in script and '/confirm' in script
    assert 'confirmed:true' in script and '/chat/track' in script
    assert 'access_code' in script and "'/complaints/" not in script


def test_recording_requires_privacy_notice_and_supported_format():
    _, script = files()
    for text in ('getUserMedia', 'MediaRecorder.isTypeSupported', 'audio/mp4;codecs=mp4a.40.2', 'audio/webm;codecs=opus', 'audio/ogg;codecs=opus', '30000', '/voice-intake/config', 'cloud_stt_enabled', 'window.confirm', '/resident-intake/voice'):
        assert text in script
