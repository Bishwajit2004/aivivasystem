-- SQLite schema. The application creates these tables automatically at startup.
PRAGMA foreign_keys = ON;

CREATE TABLE users (
    id INTEGER PRIMARY KEY,
    email VARCHAR(255) NOT NULL UNIQUE,
    full_name VARCHAR(160) NOT NULL,
    role VARCHAR(20) NOT NULL,
    password_hash VARCHAR(256) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT 1,
    created_at DATETIME NOT NULL
);
CREATE INDEX ix_users_email ON users(email);
CREATE INDEX ix_users_role ON users(role);

CREATE TABLE subjects (
    id INTEGER PRIMARY KEY,
    name VARCHAR(160) NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT ''
);
CREATE TABLE questions (
    id INTEGER PRIMARY KEY,
    subject_id INTEGER NOT NULL REFERENCES subjects(id),
    topic VARCHAR(160) NOT NULL,
    prompt TEXT NOT NULL,
    expected_answer TEXT NOT NULL DEFAULT '',
    difficulty VARCHAR(20) NOT NULL DEFAULT 'medium'
);
CREATE TABLE exams (
    id INTEGER PRIMARY KEY,
    title VARCHAR(200) NOT NULL,
    subject_id INTEGER NOT NULL REFERENCES subjects(id),
    topic VARCHAR(160) NOT NULL,
    difficulty VARCHAR(20) NOT NULL DEFAULT 'medium',
    duration_minutes INTEGER NOT NULL,
    total_marks FLOAT NOT NULL,
    question_count INTEGER NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT 1,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at DATETIME NOT NULL
);
CREATE TABLE viva_sessions (
    id INTEGER PRIMARY KEY,
    exam_id INTEGER NOT NULL REFERENCES exams(id),
    student_id INTEGER NOT NULL REFERENCES users(id),
    status VARCHAR(20) NOT NULL DEFAULT 'in_progress',
    voice_consent BOOLEAN NOT NULL DEFAULT 0,
    current_question TEXT,
    current_difficulty VARCHAR(20) NOT NULL DEFAULT 'medium',
    started_at DATETIME NOT NULL,
    completed_at DATETIME
);
CREATE INDEX ix_viva_sessions_student_id ON viva_sessions(student_id);
CREATE TABLE responses (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES viva_sessions(id),
    question_text TEXT NOT NULL,
    answer_text TEXT NOT NULL,
    technical_correctness FLOAT NOT NULL DEFAULT 0,
    conceptual_understanding FLOAT NOT NULL DEFAULT 0,
    relevance FLOAT NOT NULL DEFAULT 0,
    explanation_quality FLOAT NOT NULL DEFAULT 0,
    completeness FLOAT NOT NULL DEFAULT 0,
    marks FLOAT NOT NULL DEFAULT 0,
    max_marks FLOAT NOT NULL DEFAULT 0,
    overridden_marks FLOAT,
    feedback TEXT NOT NULL DEFAULT '',
    suggestions TEXT NOT NULL DEFAULT '',
    correct_answer TEXT,
    created_at DATETIME NOT NULL
);
CREATE INDEX ix_responses_session_id ON responses(session_id);
