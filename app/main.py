import os
import math
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, inspect, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, selectinload

from app.ai import adjust_difficulty, evaluate_answer, generate_question
from app.database import Base, SessionLocal, engine, get_db
from app.models import Exam, Question, Response, Subject, User, VivaSession
from app.schemas import (
    AnswerSubmit,
    Credentials,
    ExamCreate,
    MarkOverride,
    QuestionCreate,
    SessionStart,
    StudentRegistration,
    SubjectCreate,
    UserCreate,
    UserOut,
)
from app.security import create_token, get_current_user, hash_password, require_roles, verify_password


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(bind=engine)
    ensure_response_schema(engine)
    with SessionLocal() as db:
        seed_demo_data(db)
    yield


app = FastAPI(
    title="AI Viva Examination System",
    description="Role-based viva examinations with persistent results and a configurable AI examiner.",
    version="1.0.0",
    lifespan=lifespan,
)


def ensure_response_schema(database_engine: Engine) -> None:
    columns = {
        column["name"] for column in inspect(database_engine).get_columns("responses")
    }
    if "correct_answer" not in columns:
        with database_engine.begin() as connection:
            connection.execute(text("ALTER TABLE responses ADD COLUMN correct_answer TEXT"))


def seed_demo_data(db: Session) -> None:
    if not db.scalar(select(User.id).limit(1)):
        db.add_all(
            [
                User(email="admin@viva.local", full_name="Demo Administrator", role="admin",
                     password_hash=hash_password(os.getenv("DEMO_ADMIN_PASSWORD", "Admin123!"))),
                User(email="faculty@viva.local", full_name="Demo Faculty", role="faculty",
                     password_hash=hash_password(os.getenv("DEMO_FACULTY_PASSWORD", "Faculty123!"))),
                User(email="student@viva.local", full_name="Demo Student", role="student",
                     password_hash=hash_password(os.getenv("DEMO_STUDENT_PASSWORD", "Student123!"))),
            ]
        )
        db.flush()
    subject = db.scalar(select(Subject).where(Subject.name == "Computer Science"))
    if not subject and not db.scalar(select(Subject.id).limit(1)):
        subject = Subject(name="Computer Science", description="Foundational computer science concepts")
        db.add(subject)
        db.flush()
    if subject:
        demo_questions = [
            (
                "What is database normalization, and why is it useful?",
                "Normalization organizes relational data into related tables to reduce duplication "
                "and prevent insertion, update, and deletion anomalies.",
                "medium",
            ),
            (
                "What does ACID stand for in database transactions?",
                "ACID stands for atomicity, consistency, isolation, and durability. These properties "
                "ensure a transaction completes reliably and preserves valid database state.",
                "medium",
            ),
            (
                "What is a database index, and what trade-off does it introduce?",
                "An index is a data structure that speeds up reads and lookups. It uses additional "
                "storage and can make inserts, updates, and deletes slower because the index must be maintained.",
                "medium",
            ),
            (
                "What is the purpose of a SQL JOIN?",
                "A JOIN combines rows from related tables using a matching condition, commonly a "
                "primary key and foreign key, so related data can be queried together.",
                "medium",
            ),
            (
                "Explain the difference between a primary key and a foreign key.",
                "A primary key uniquely identifies a row in its own table. A foreign key references "
                "a key in another table and helps enforce the relationship between the tables.",
                "easy",
            ),
        ]
        existing_prompts = set(
            db.scalars(
                select(Question.prompt).where(
                    Question.subject_id == subject.id,
                    func.lower(Question.topic) == "database systems",
                )
            )
        )
        db.add_all(
            [
                Question(
                    subject_id=subject.id,
                    topic="Database Systems",
                    prompt=prompt,
                    expected_answer=answer,
                    difficulty=difficulty,
                )
                for prompt, answer, difficulty in demo_questions
                if prompt not in existing_prompts
            ]
        )
        db.flush()
    if subject and not db.scalar(select(Exam.id).limit(1)):
        admin_id = db.scalar(select(User.id).where(User.role == "admin"))
        db.add(
            Exam(
                title="Database Systems Viva — Demo",
                subject_id=subject.id,
                topic="Database Systems",
                difficulty="medium",
                duration_minutes=15,
                total_marks=20,
                question_count=4,
                is_active=True,
                created_by=admin_id,
            )
        )
    db.commit()


def user_payload(user: User) -> dict:
    return {"id": user.id, "email": user.email, "full_name": user.full_name, "role": user.role}


def exam_payload(exam: Exam) -> dict:
    return {
        "id": exam.id, "title": exam.title, "subject": exam.subject.name,
        "subject_id": exam.subject_id, "topic": exam.topic, "difficulty": exam.difficulty,
        "duration_minutes": exam.duration_minutes, "total_marks": exam.total_marks,
        "question_count": exam.question_count, "is_active": exam.is_active,
    }


def response_payload(response: Response, reference_answer: str = "") -> dict:
    return {
        "id": response.id, "question": response.question_text, "answer": response.answer_text,
        "marks": response.marks, "max_marks": response.max_marks,
        "final_marks": response.overridden_marks if response.overridden_marks is not None else response.marks,
        "overridden_marks": response.overridden_marks,
        "rubric": {
            "technical_correctness": response.technical_correctness,
            "conceptual_understanding": response.conceptual_understanding,
            "relevance": response.relevance,
            "explanation_quality": response.explanation_quality,
            "completeness": response.completeness,
        },
        "feedback": response.feedback, "suggestions": response.suggestions,
        "correct_answer": response.correct_answer or reference_answer,
    }


def session_payload(
    session: VivaSession, db: Session, include_answers: bool = False
) -> dict:
    reference_answers = {}
    if include_answers and session.responses:
        prompts = {response.question_text for response in session.responses}
        reference_answers = {
            question.prompt: question.expected_answer
            for question in db.scalars(
                select(Question).where(
                    Question.subject_id == session.exam.subject_id,
                    Question.prompt.in_(prompts),
                )
            )
        }
    result = {
        "id": session.id, "exam_id": session.exam_id, "exam_title": session.exam.title,
        "student_id": session.student_id, "student_name": session.student.full_name,
        "student_email": session.student.email, "status": session.status,
        "started_at": session.started_at.isoformat(),
        "completed_at": session.completed_at.isoformat() if session.completed_at else None,
        "responses": [
            response_payload(response, reference_answers.get(response.question_text, ""))
            for response in session.responses
        ],
        "current_question": session.current_question,
        "question_number": len(session.responses) + 1,
        "question_count": session.exam.question_count,
    }
    if not include_answers:
        result.pop("responses")
    result["score"] = round(
        sum(
            r.overridden_marks if r.overridden_marks is not None else r.marks
            for r in session.responses
        ), 2
    )
    return result


def load_session(db: Session, session_id: int) -> VivaSession:
    session = db.scalar(
        select(VivaSession).where(VivaSession.id == session_id).options(
            selectinload(VivaSession.exam).selectinload(Exam.subject),
            selectinload(VivaSession.student),
            selectinload(VivaSession.responses),
        )
    )
    if not session:
        raise HTTPException(status_code=404, detail="Viva session not found")
    return session


def get_demo_question_bank(db: Session, exam: Exam) -> list[Question]:
    return list(
        db.scalars(
            select(Question).where(
                Question.subject_id == exam.subject_id,
                func.lower(Question.topic) == exam.topic.lower(),
                Question.expected_answer.is_not(None),
                func.trim(Question.expected_answer) != "",
            ).order_by(Question.id)
        )
    )


def choose_bank_question(
    questions: list[Question], difficulty: str, used_prompts: set[str]
) -> Question | None:
    available = [question for question in questions if question.prompt not in used_prompts]
    return next(
        (question for question in available if question.difficulty == difficulty),
        available[0] if available else None,
    )


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/api/auth/register", status_code=201)
def register(payload: StudentRegistration, db: Session = Depends(get_db)):
    email = payload.email.strip().lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(status_code=409, detail="An account with this email already exists")
    user = User(
        email=email, full_name=payload.full_name.strip(), role="student",
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"access_token": create_token(user), "token_type": "bearer", "user": user_payload(user)}


@app.post("/api/auth/login")
def login(payload: Credentials, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == payload.email.strip().lower()))
    if not user or not user.is_active or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect email or password")
    return {"access_token": create_token(user), "token_type": "bearer", "user": user_payload(user)}


@app.get("/api/auth/me")
def me(user: User = Depends(get_current_user)):
    return user_payload(user)


@app.get("/api/admin/summary")
def admin_summary(
    _: User = Depends(require_roles("admin")), db: Session = Depends(get_db)
):
    return {
        "students": db.scalar(select(func.count()).select_from(User).where(User.role == "student")),
        "faculty": db.scalar(select(func.count()).select_from(User).where(User.role == "faculty")),
        "subjects": db.scalar(select(func.count()).select_from(Subject)),
        "exams": db.scalar(select(func.count()).select_from(Exam)),
        "completed_sessions": db.scalar(
            select(func.count()).select_from(VivaSession).where(VivaSession.status == "completed")
        ),
    }


@app.get("/api/admin/users", response_model=list[UserOut])
def list_users(
    _: User = Depends(require_roles("admin")), db: Session = Depends(get_db)
):
    return list(db.scalars(select(User).order_by(User.created_at.desc())))


@app.post("/api/admin/users", response_model=UserOut, status_code=201)
def create_user(
    payload: UserCreate, _: User = Depends(require_roles("admin")), db: Session = Depends(get_db)
):
    if payload.role not in {"student", "faculty", "admin"}:
        raise HTTPException(status_code=422, detail="Role must be student, faculty, or admin")
    email = payload.email.strip().lower()
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(status_code=409, detail="An account with this email already exists")
    user = User(
        email=email, full_name=payload.full_name.strip(), role=payload.role,
        password_hash=hash_password(payload.password),
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@app.get("/api/subjects")
def list_subjects(_: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return [
        {"id": item.id, "name": item.name, "description": item.description}
        for item in db.scalars(select(Subject).order_by(Subject.name))
    ]


@app.post("/api/subjects", status_code=201)
def create_subject(
    payload: SubjectCreate, _: User = Depends(require_roles("admin")), db: Session = Depends(get_db)
):
    if db.scalar(select(Subject.id).where(func.lower(Subject.name) == payload.name.strip().lower())):
        raise HTTPException(status_code=409, detail="Subject already exists")
    subject = Subject(name=payload.name.strip(), description=payload.description.strip())
    db.add(subject)
    db.commit()
    db.refresh(subject)
    return {"id": subject.id, "name": subject.name, "description": subject.description}


@app.post("/api/questions", status_code=201)
def create_question(
    payload: QuestionCreate,
    _: User = Depends(require_roles("admin")),
    db: Session = Depends(get_db),
):
    if payload.difficulty not in {"easy", "medium", "hard"}:
        raise HTTPException(status_code=422, detail="Difficulty must be easy, medium, or hard")
    if not db.get(Subject, payload.subject_id):
        raise HTTPException(status_code=404, detail="Subject not found")
    question = Question(**payload.model_dump())
    db.add(question)
    db.commit()
    db.refresh(question)
    return {"id": question.id, "topic": question.topic, "prompt": question.prompt}


@app.get("/api/questions")
def list_questions(
    _: User = Depends(require_roles("admin")), db: Session = Depends(get_db)
):
    questions = db.scalars(
        select(Question).options(selectinload(Question.subject)).order_by(Question.id.desc())
    )
    return [
        {
            "id": item.id, "subject": item.subject.name, "topic": item.topic,
            "prompt": item.prompt, "expected_answer": item.expected_answer,
            "difficulty": item.difficulty,
        }
        for item in questions
    ]


@app.get("/api/exams")
def list_exams(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    query = select(Exam).options(selectinload(Exam.subject)).order_by(Exam.created_at.desc())
    if user.role == "student":
        query = query.where(Exam.is_active.is_(True))
    return [exam_payload(exam) for exam in db.scalars(query)]


@app.post("/api/exams", status_code=201)
def create_exam(
    payload: ExamCreate,
    user: User = Depends(require_roles("admin", "faculty")),
    db: Session = Depends(get_db),
):
    if payload.difficulty not in {"easy", "medium", "hard"}:
        raise HTTPException(status_code=422, detail="Difficulty must be easy, medium, or hard")
    if not math.isfinite(payload.total_marks):
        raise HTTPException(status_code=422, detail="Total marks must be finite")
    subject = db.get(Subject, payload.subject_id)
    if not subject:
        raise HTTPException(status_code=404, detail="Subject not found")
    if os.getenv("AI_PROVIDER", "demo").lower() == "demo":
        matching_questions = db.scalar(
            select(func.count()).select_from(Question).where(
                Question.subject_id == subject.id,
                func.lower(Question.topic) == payload.topic.strip().lower(),
                Question.expected_answer.is_not(None),
                func.trim(Question.expected_answer) != "",
            )
        )
        if matching_questions < payload.question_count:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Demo mode needs {payload.question_count} question-bank entries with reference "
                    f"answers for {payload.topic}. Add {payload.question_count - matching_questions} "
                    "more or reduce the question count."
                ),
            )
    exam = Exam(**payload.model_dump(), created_by=user.id)
    db.add(exam)
    db.commit()
    db.refresh(exam)
    exam = db.scalar(select(Exam).where(Exam.id == exam.id).options(selectinload(Exam.subject)))
    return exam_payload(exam)


@app.post("/api/sessions/start", status_code=201)
def start_session(
    payload: SessionStart, user: User = Depends(require_roles("student")), db: Session = Depends(get_db)
):
    exam = db.scalar(
        select(Exam).where(Exam.id == payload.exam_id, Exam.is_active.is_(True)).options(
            selectinload(Exam.subject)
        )
    )
    if not exam:
        raise HTTPException(status_code=404, detail="Active exam not found")
    question_bank = get_demo_question_bank(db, exam)
    if os.getenv("AI_PROVIDER", "demo").lower() == "demo" and len(question_bank) < exam.question_count:
        raise HTTPException(
            status_code=409,
            detail=(
                f"This demo exam needs {exam.question_count} question-bank entries with reference "
                f"answers, but only {len(question_bank)} are available. Ask faculty to update it."
            ),
        )
    bank_question = choose_bank_question(question_bank, exam.difficulty, set())
    try:
        question = bank_question.prompt if bank_question else generate_question(
            exam.subject.name, exam.topic, exam.difficulty, []
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    session = VivaSession(
        exam_id=exam.id, student_id=user.id, voice_consent=payload.voice_consent,
        current_question=question,
        current_difficulty=bank_question.difficulty if bank_question else exam.difficulty,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return {
        "session_id": session.id, "question": question, "question_number": 1,
        "question_count": exam.question_count, "duration_minutes": exam.duration_minutes,
        "voice_consent": session.voice_consent,
    }


@app.get("/api/sessions/{session_id}/resume")
def resume_session(
    session_id: int,
    user: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
):
    session = load_session(db, session_id)
    if session.student_id != user.id:
        raise HTTPException(status_code=404, detail="Viva session not found")
    if session.status != "in_progress":
        raise HTTPException(status_code=409, detail="This viva cannot be resumed")
    elapsed = (utcnow() - session.started_at).total_seconds()
    remaining = max(0, math.ceil(session.exam.duration_minutes * 60 - elapsed))
    if remaining == 0:
        session.status, session.completed_at, session.current_question = "completed", utcnow(), None
        db.commit()
        raise HTTPException(status_code=409, detail="The examination time has expired")
    if not session.current_question:
        history = [
            {"question": item.question_text, "answer": item.answer_text}
            for item in session.responses
        ]
        used_prompts = {item["question"] for item in history}
        bank_question = choose_bank_question(
            get_demo_question_bank(db, session.exam), session.current_difficulty, used_prompts
        )
        if bank_question:
            session.current_question = bank_question.prompt
        else:
            try:
                session.current_question = generate_question(
                    session.exam.subject.name, session.exam.topic,
                    session.current_difficulty, history,
                )
            except RuntimeError as exc:
                raise HTTPException(status_code=502, detail=str(exc)) from exc
        db.commit()
    return {
        "session_id": session.id,
        "question": session.current_question,
        "question_number": len(session.responses) + 1,
        "question_count": session.exam.question_count,
        "duration_minutes": session.exam.duration_minutes,
        "remaining_seconds": remaining,
        "voice_consent": session.voice_consent,
    }


@app.post("/api/sessions/{session_id}/answer")
def submit_answer(
    session_id: int,
    payload: AnswerSubmit,
    user: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
):
    session = load_session(db, session_id)
    if session.student_id != user.id:
        raise HTTPException(status_code=404, detail="Viva session not found")
    if session.status != "in_progress":
        raise HTTPException(status_code=409, detail="This viva has already ended")
    elapsed = (utcnow() - session.started_at).total_seconds()
    if elapsed >= session.exam.duration_minutes * 60:
        session.status, session.completed_at, session.current_question = "completed", utcnow(), None
        db.commit()
        raise HTTPException(status_code=409, detail="The examination time has expired")
    if not payload.answer.strip():
        raise HTTPException(status_code=422, detail="Answer cannot be blank")
    previous = [
        {"question": item.question_text, "answer": item.answer_text} for item in session.responses
    ]
    max_marks = session.exam.total_marks / session.exam.question_count
    question = session.current_question
    if not question:
        raise HTTPException(status_code=409, detail="No question is awaiting an answer")
    bank_question = db.scalar(
        select(Question).where(
            Question.subject_id == session.exam.subject_id,
            Question.prompt == question,
        )
    )
    expected = bank_question.expected_answer if bank_question else ""
    try:
        evaluation = evaluate_answer(
            session.exam.subject.name, session.exam.topic, session.current_difficulty,
            question, payload.answer.strip(), expected, max_marks,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    response = Response(
        session_id=session.id, question_text=question, answer_text=payload.answer.strip(),
        technical_correctness=evaluation["technical_correctness"],
        conceptual_understanding=evaluation["conceptual_understanding"],
        relevance=evaluation["relevance"], explanation_quality=evaluation["explanation_quality"],
        completeness=evaluation["completeness"], marks=evaluation["marks"],
        max_marks=evaluation["max_marks"], feedback=evaluation["feedback"],
        suggestions=evaluation["suggestions"],
        correct_answer=evaluation["correct_answer"],
    )
    session.responses.append(response)
    db.flush()
    answered_count = len(session.responses)
    done = answered_count >= session.exam.question_count
    result = {"evaluation": response_payload(response), "done": done}
    if done:
        session.status, session.completed_at, session.current_question = "completed", utcnow(), None
    else:
        history = previous + [{"question": question, "answer": payload.answer.strip()}]
        next_difficulty = adjust_difficulty(
            session.current_difficulty, evaluation["marks"], evaluation["max_marks"]
        )
        used_prompts = {item["question"] for item in history}
        bank_question = choose_bank_question(
            get_demo_question_bank(db, session.exam), next_difficulty, used_prompts
        )
        if bank_question:
            next_question = bank_question.prompt
            next_difficulty = bank_question.difficulty
        else:
            try:
                next_question = generate_question(
                    session.exam.subject.name, session.exam.topic, next_difficulty, history
                )
            except RuntimeError as exc:
                session.current_question = None
                session.current_difficulty = next_difficulty
                db.commit()
                raise HTTPException(
                    status_code=502,
                    detail=f"Your answer was saved, but the next question could not be generated: {exc}",
                ) from exc
        session.current_question, session.current_difficulty = next_question, next_difficulty
        result.update(
            {
                "next_question": next_question,
                "question_number": answered_count + 1,
                "question_count": session.exam.question_count,
            }
        )
    db.commit()
    return result


@app.post("/api/sessions/{session_id}/expire")
def expire_session(
    session_id: int,
    user: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
):
    session = load_session(db, session_id)
    if session.student_id != user.id:
        raise HTTPException(status_code=404, detail="Viva session not found")
    if session.status != "in_progress":
        raise HTTPException(status_code=409, detail="This viva has already ended")
    if (utcnow() - session.started_at).total_seconds() < session.exam.duration_minutes * 60:
        raise HTTPException(status_code=409, detail="The examination time has not expired")
    session.status, session.completed_at, session.current_question = "completed", utcnow(), None
    db.commit()
    return {"status": session.status, "saved_answers": len(session.responses)}


@app.post("/api/sessions/{session_id}/end")
def end_session(
    session_id: int,
    user: User = Depends(require_roles("student")),
    db: Session = Depends(get_db),
):
    session = load_session(db, session_id)
    if session.student_id != user.id:
        raise HTTPException(status_code=404, detail="Viva session not found")
    if session.status != "in_progress":
        raise HTTPException(status_code=409, detail="This viva has already ended")
    session.status, session.completed_at, session.current_question = "abandoned", utcnow(), None
    db.commit()
    return {"status": session.status, "saved_answers": len(session.responses)}


@app.get("/api/results")
def student_results(
    user: User = Depends(require_roles("student")), db: Session = Depends(get_db)
):
    sessions = db.scalars(
        select(VivaSession).where(VivaSession.student_id == user.id).options(
            selectinload(VivaSession.exam), selectinload(VivaSession.student),
            selectinload(VivaSession.responses),
        ).order_by(VivaSession.started_at.desc())
    )
    return [session_payload(item, db, include_answers=True) for item in sessions]


@app.get("/api/faculty/sessions")
def faculty_sessions(
    _: User = Depends(require_roles("faculty", "admin")), db: Session = Depends(get_db)
):
    sessions = db.scalars(
        select(VivaSession).options(
            selectinload(VivaSession.exam), selectinload(VivaSession.student),
            selectinload(VivaSession.responses),
        ).order_by(VivaSession.started_at.desc())
    )
    return [session_payload(item, db, include_answers=True) for item in sessions]


@app.patch("/api/responses/{response_id}/marks")
def override_marks(
    response_id: int,
    payload: MarkOverride,
    _: User = Depends(require_roles("faculty", "admin")),
    db: Session = Depends(get_db),
):
    response = db.get(Response, response_id)
    if not response:
        raise HTTPException(status_code=404, detail="Response not found")
    if not math.isfinite(payload.marks):
        raise HTTPException(status_code=422, detail="Marks must be a finite number")
    if payload.marks > response.max_marks:
        raise HTTPException(status_code=422, detail=f"Marks cannot exceed {response.max_marks}")
    response.overridden_marks = payload.marks
    db.commit()
    return {"id": response.id, "marks": response.marks, "final_marks": response.overridden_marks}


app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
