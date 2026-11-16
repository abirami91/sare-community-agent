from fastapi.testclient import TestClient
from app.main import app
from app import database

client = TestClient(app)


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