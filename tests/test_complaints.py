import pytest
from fastapi.testclient import TestClient
from app.main import app
from app import database

client = TestClient(app)


@pytest.fixture(autouse=True)
def operator_access(monkeypatch):
    monkeypatch.setenv("SARE_ADMIN_KEY", "test-operator-key")
    client.headers["X-SARE-Admin-Key"] = "test-operator-key"
    yield
    client.headers.pop("X-SARE-Admin-Key", None)


def test_invalid_complaint():
    response = client.post(
        "/complaints",
        json={
            "category": "WATER",
            "location": "A Block"
        }
    )

    assert response.status_code == 422
    
def test_valid_complaint(tmp_path, monkeypatch):
    test_db = tmp_path / "test_complaints.db"

    monkeypatch.setattr(database, "DB_PATH", str(test_db))

    database.init_db()

    response = client.post(
        "/complaints",
        json={
            "category": "WATER",
            "location": "A Block",
            "description": "No water supply"
        }
    )

    assert response.status_code == 201

    result = response.json()

    assert result["complaint_id"] == 1
    assert result["category"] == "WATER"
    assert result["status"] == "OPEN"

    saved_complaints = database.get_all_complaints()

    assert len(saved_complaints) == 1
    assert saved_complaints[0]["description"] == "No water supply"
    
def test_get_complaints(tmp_path, monkeypatch):
    test_db = tmp_path / "test_get.db"

    monkeypatch.setattr(database, "DB_PATH", str(test_db))
    database.init_db()

    # Arrange: create a complaint
    client.post(
        "/complaints",
        json={
            "category": "STREETLIGHT",
            "location": "B Block",
            "description": "Streetlight not working"
        }
    )

    # Act: retrieve complaints
    response = client.get("/complaints")

    # Assert: verify the response
    assert response.status_code == 200

    complaints = response.json()

    assert len(complaints) == 1
    assert complaints[0]["category"] == "STREETLIGHT"
    assert complaints[0]["location"] == "B Block"
    assert complaints[0]["status"] == "OPEN"


def test_chat_http_privacy_and_tracking(tmp_path, monkeypatch):
    monkeypatch.setattr(database, 'DB_PATH', str(tmp_path / 'chat.db'))
    database.init_db()
    client.headers.pop('X-SARE-Admin-Key', None)
    assert client.get('/complaints').status_code == 404
    start = client.post('/chat/sessions', json={'description': 'B Block lift is broken', 'language': 'english'})
    assert start.status_code == 200
    data = start.json()
    session = data['session']
    assert client.post('/chat/sessions/' + session + '/confirm', json={'confirmed': False}).status_code == 422
    review = client.put('/chat/sessions/' + session, json={'description': data['original_description'], 'language': 'english', 'category': data['category'], 'location': data['location']})
    assert review.status_code == 200
    result = client.post('/chat/sessions/' + session + '/confirm', json={'confirmed': True})
    assert result.status_code == 200
    registered = result.json()
    assert client.post('/chat/track', json={'complaint_id': registered['complaint_id'], 'access_code': 'invalid'}).status_code == 404
    assert client.post('/chat/track', json={'complaint_id': registered['complaint_id'], 'access_code': registered['access_code']}).json()['status'] == 'ASSIGNED'
    assert client.post('/chat/sessions/' + session + '/confirm', json={'confirmed': True}).status_code == 409
