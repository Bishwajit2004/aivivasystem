import os

os.environ["DATABASE_URL"] = "sqlite://"
os.environ["AI_PROVIDER"] = "demo"

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.database import Base, get_db
from app.ai import adjust_difficulty


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "demo")
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    Base.metadata.create_all(bind=engine)
    with TestingSession() as db:
        main.seed_demo_data(db)

    def override_get_db():
        with TestingSession() as db:
            yield db

    main.app.dependency_overrides[get_db] = override_get_db
    with TestClient(main.app) as test_client:
        yield test_client
    main.app.dependency_overrides.clear()
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def access_token(client, email="student@viva.local", password="Student123!"):
    response = client.post("/api/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


def headers(token):
    return {"Authorization": f"Bearer {token}"}


def test_login_rejects_bad_password_and_limits_admin_routes(client):
    bad = client.post(
        "/api/auth/login", json={"email": "student@viva.local", "password": "not-the-password"}
    )
    assert bad.status_code == 401
    student_token = access_token(client)
    assert client.get("/api/admin/users", headers=headers(student_token)).status_code == 403


def test_student_can_complete_viva_and_faculty_can_override_marks(client):
    student_token = access_token(client)
    exams = client.get("/api/exams", headers=headers(student_token))
    assert exams.status_code == 200
    exam = exams.json()[0]

    started = client.post(
        "/api/sessions/start",
        headers=headers(student_token),
        json={"exam_id": exam["id"], "voice_consent": False},
    )
    assert started.status_code == 201
    state = started.json()
    assert state["question"]
    assert state["voice_consent"] is False
    resumed = client.get(
        f"/api/sessions/{state['session_id']}/resume", headers=headers(student_token)
    )
    assert resumed.status_code == 200
    assert resumed.json()["question"] == state["question"]

    for index in range(exam["question_count"]):
        response = client.post(
            f"/api/sessions/{state['session_id']}/answer",
            headers=headers(student_token),
            json={"answer": f"Database normalization reduces duplication and update anomalies. Example {index}."},
        )
        assert response.status_code == 200, response.text
        result = response.json()
        if index < exam["question_count"] - 1:
            assert result["done"] is False
            assert result["next_question"]
            state["question"] = result["next_question"]
        else:
            assert result["done"] is True

    saved_results = client.get("/api/results", headers=headers(student_token))
    assert saved_results.status_code == 200
    saved = saved_results.json()[0]
    assert saved["status"] == "completed"
    assert len(saved["responses"]) == exam["question_count"]
    assert saved["score"] > 0
    assert saved["responses"][0]["answer"]

    faculty_token = access_token(client, "faculty@viva.local", "Faculty123!")
    faculty_sessions = client.get("/api/faculty/sessions", headers=headers(faculty_token))
    assert faculty_sessions.status_code == 200
    reviewed = faculty_sessions.json()[0]
    first_response = reviewed["responses"][0]
    override = client.patch(
        f"/api/responses/{first_response['id']}/marks",
        headers=headers(faculty_token),
        json={"marks": 2.5},
    )
    assert override.status_code == 200
    assert override.json()["final_marks"] == 2.5


def test_mark_override_cannot_exceed_question_maximum(client):
    student_token = access_token(client)
    exam = client.get("/api/exams", headers=headers(student_token)).json()[0]
    state = client.post(
        "/api/sessions/start",
        headers=headers(student_token),
        json={"exam_id": exam["id"]},
    ).json()
    client.post(
        f"/api/sessions/{state['session_id']}/answer",
        headers=headers(student_token),
        json={"answer": "A clear explanation of database normalization."},
    )
    response = client.get("/api/faculty/sessions", headers=headers(
        access_token(client, "faculty@viva.local", "Faculty123!")
    )).json()[0]["responses"][0]
    faculty_token = access_token(client, "faculty@viva.local", "Faculty123!")
    result = client.patch(
        f"/api/responses/{response['id']}/marks",
        headers=headers(faculty_token),
        json={"marks": response["max_marks"] + 1},
    )
    assert result.status_code == 422


def test_unrelated_answer_gets_zero_and_reference_answer_is_saved(client):
    student_token = access_token(client)
    exam = client.get("/api/exams", headers=headers(student_token)).json()[0]
    state = client.post(
        "/api/sessions/start",
        headers=headers(student_token),
        json={"exam_id": exam["id"]},
    ).json()

    graded = client.post(
        f"/api/sessions/{state['session_id']}/answer",
        headers=headers(student_token),
        json={"answer": "The capital of India is New Delhi."},
    )
    assert graded.status_code == 200
    evaluation = graded.json()["evaluation"]
    assert evaluation["marks"] == 0
    assert evaluation["feedback"].startswith("Incorrect or unrelated")
    assert "Normalization organizes relational data" in evaluation["correct_answer"]

    saved = client.get("/api/results", headers=headers(student_token)).json()[0]
    assert saved["responses"][0]["marks"] == 0
    assert saved["responses"][0]["correct_answer"] == evaluation["correct_answer"]


def test_demo_exam_requires_reference_answers_for_each_question(client):
    faculty_token = access_token(client, "faculty@viva.local", "Faculty123!")
    subjects = client.get("/api/subjects", headers=headers(faculty_token)).json()
    result = client.post(
        "/api/exams",
        headers=headers(faculty_token),
        json={
            "title": "Too many questions",
            "subject_id": subjects[0]["id"],
            "topic": "Database Systems",
            "difficulty": "medium",
            "duration_minutes": 15,
            "total_marks": 20,
            "question_count": 6,
        },
    )
    assert result.status_code == 422
    assert "question-bank entries with reference answers" in result.json()["detail"]


def test_existing_database_gets_correct_answer_column():
    legacy_engine = create_engine("sqlite://")
    with legacy_engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE responses (id INTEGER PRIMARY KEY, feedback TEXT)")
    main.ensure_response_schema(legacy_engine)
    column_names = {column["name"] for column in inspect(legacy_engine).get_columns("responses")}
    assert "correct_answer" in column_names
    legacy_engine.dispose()


def test_difficulty_moves_with_answer_performance():
    assert adjust_difficulty("medium", 4, 5) == "hard"
    assert adjust_difficulty("medium", 1, 5) == "easy"
    assert adjust_difficulty("hard", 5, 5) == "hard"
    assert adjust_difficulty("easy", 0, 5) == "easy"


def test_answer_is_saved_when_followup_generation_fails(client, monkeypatch):
    student_token = access_token(client)
    exam = client.get("/api/exams", headers=headers(student_token)).json()[0]
    state = client.post(
        "/api/sessions/start",
        headers=headers(student_token),
        json={"exam_id": exam["id"]},
    ).json()

    def fail_generation(*_args, **_kwargs):
        raise RuntimeError("AI provider unavailable")

    monkeypatch.setattr(main, "choose_bank_question", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(main, "generate_question", fail_generation)
    failed = client.post(
        f"/api/sessions/{state['session_id']}/answer",
        headers=headers(student_token),
        json={"answer": "Normalization reduces data duplication."},
    )
    assert failed.status_code == 502
    assert "Your answer was saved" in failed.json()["detail"]
    result = client.get("/api/results", headers=headers(student_token)).json()[0]
    assert len(result["responses"]) == 1

    monkeypatch.setattr(
        main, "generate_question", lambda *_args, **_kwargs: "Explain a practical database example."
    )
    resumed = client.get(
        f"/api/sessions/{state['session_id']}/resume", headers=headers(student_token)
    )
    assert resumed.status_code == 200
    assert resumed.json()["question"] == "Explain a practical database example."
