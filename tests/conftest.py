"""Prevent accidental network access and real data use during automated tests."""
import socket
import pytest


@pytest.fixture(autouse=True)
def block_network(monkeypatch, tmp_path):
    # Unix socket pairs are needed by asyncio's in-process test transport.
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    original_sendto = socket.socket.sendto

    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            raise RuntimeError('Network access is disabled in tests')
        return original_connect(sock, address)

    def connect_ex(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            raise RuntimeError('Network access is disabled in tests')
        return original_connect_ex(sock, address)

    def sendto(sock, *args):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            raise RuntimeError('Network access is disabled in tests')
        return original_sendto(sock, *args)

    monkeypatch.setattr(socket.socket, 'connect', connect)
    monkeypatch.setattr(socket.socket, 'connect_ex', connect_ex)
    monkeypatch.setattr(socket.socket, 'sendto', sendto)
    # gRPC can create sockets in native code and bypass Python's socket hooks.
    # Tests that exercise adapters inject fake clients through their factories.
    from google.cloud import speech_v2, translate_v3, texttospeech
    from google import genai

    def forbidden(*args, **kwargs):
        raise RuntimeError('Live external clients are disabled in tests')

    monkeypatch.setattr(speech_v2, 'SpeechClient', forbidden)
    monkeypatch.setattr(translate_v3, 'TranslationServiceClient', forbidden)
    monkeypatch.setattr(texttospeech, 'TextToSpeechClient', forbidden)
    monkeypatch.setattr(genai, 'Client', forbidden)
