# AI Viva Examination System

A locally runnable viva application with a FastAPI backend, a responsive browser interface, SQLAlchemy persistence, role-based access, configurable Gemini evaluation, and a no-key demo examiner. The default database is SQLite; MySQL can be selected with `DATABASE_URL`.

## Features

- Admin: manage student/faculty/admin accounts, subjects, question bank, examinations, and results.
- Faculty: create exams, review submitted answers and rubric scores, and override individual marks.
- Student: self-register, view active exams and saved results, and take timed text or browser speech-input vivas.
- AI examiner: asks one question at a time and creates answer-aware follow-ups. Demo mode is deterministic/local; Gemini mode generates questions and rubric feedback.
- Evaluation rubric: technical correctness, conceptual understanding, relevance, explanation quality, and completeness. Each dimension is scored 0–5 and mapped to the question's share of total marks.
- Persistence: users, subjects, question bank, exams, sessions, answers, scores, feedback, and overrides are stored in the database.
- Voice privacy: speech recognition and speech playback use browser APIs. Depending on browser configuration, speech recognition may use a browser speech service outside this application. Viva does not receive or store audio; submitted transcript text is saved. The student can explicitly consent to speech input or use text-only mode.

The application does **not** make claims about emotion, honesty, cheating, or other inferences from voice or facial expressions. AI scores are assistive and faculty can review/override them.

The offline demo evaluator compares answer content against faculty reference answers, so unrelated responses receive zero rather than length-based marks. It shows the reference answer in the evaluation and saved result. Add at least one question-bank entry with a reference answer per exam question, using the same subject and topic, before creating a demo exam. The local demo evaluator is a lightweight keyword heuristic, not a substitute for academic judgment; configure Gemini for model-based assessment. Faculty review remains available in either mode.

## Windows installation and run

Open PowerShell in this directory:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000>. Interactive API documentation is at <http://127.0.0.1:8000/docs>, and `/health` is the health check. `schema.sql` documents the SQLite schema; SQLAlchemy creates tables on startup.

If PowerShell blocks activation, run `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` in that terminal before activating the environment.

## Demo logins

| Role | Email | Initial password |
|---|---|---|
| Admin | `admin@viva.local` | `Admin123!` |
| Faculty | `faculty@viva.local` | `Faculty123!` |
| Student | `student@viva.local` | `Student123!` |

Seed users, one Computer Science subject, sample question-bank entries, and a sample exam are created when the database is empty. Missing sample question-bank entries are added on startup, including for an existing demo database. Set `DEMO_*_PASSWORD` in `.env` **before the first launch** to choose different initial credentials. These demo credentials and the default token secret are not suitable for deployment.

## Gemini provider

The default `AI_PROVIDER=demo` needs no API key or network connection. To enable Gemini, set the following values in `.env`, then restart the server:

```dotenv
AI_PROVIDER=gemini
GEMINI_API_KEY=your-key
GEMINI_MODEL=gemini-2.0-flash
```

The backend sends the current question, student answer, subject/topic/difficulty, and an optional faculty-maintained reference answer to Gemini for question generation/evaluation. A provider/network/format failure is reported as an API error; the application does not silently substitute demo marks. If evaluation succeeds but generating the next question fails, the answer is still saved and the student can retry follow-up generation from the same session.

## Database configuration

SQLite is the default and stores data in `viva.db` in the working directory. For MySQL, create a database and configure a SQLAlchemy URL; the PyMySQL driver is included:

```dotenv
DATABASE_URL=mysql+pymysql://viva_user:your-password@127.0.0.1:3306/viva_db?charset=utf8mb4
```

For a deployment, use TLS/reverse-proxy configuration, a private database, a strong random `TOKEN_SECRET`, non-demo account passwords, backups, and your institution's consent/retention policies. Do not commit `.env` or expose the development server directly to the internet.

## Examination workflow

1. Sign in as admin, create accounts for faculty/students, and add subjects and question-bank entries. For demo mode, add a reference answer to each question.
2. Sign in as faculty or admin and create an examination. In demo mode, it needs at least as many reference-answer question-bank entries for the selected subject and topic as the number of questions. The system asks those questions once each and evaluates against their reference answers.
3. Sign in as a student, choose an active exam, choose whether to enable browser speech input, and submit answers as questions appear. In-progress sessions are saved and can be resumed from **My results**; early exits preserve submitted answers.
4. The system saves each answer, rubric assessment, feedback, total, and completion state. Faculty can open **Student results → View answers** and save a manual mark override.

Student self-registration is also available on the sign-in screen. The student portal exposes only active examinations and that student's own sessions; faculty/admin review endpoints require role authentication.

## API overview

All protected routes use `Authorization: Bearer <access_token>`. Tokens expire after 12 hours.

| Method | Route | Access | Purpose |
|---|---|---|---|
| `POST` | `/api/auth/login` | Public | Sign in |
| `POST` | `/api/auth/register` | Public | Register as student |
| `GET` | `/api/auth/me` | Authenticated | Current account |
| `GET/POST` | `/api/admin/users` | Admin | List/create accounts |
| `GET/POST` | `/api/subjects` | Authenticated / Admin | List/create subjects |
| `GET/POST` | `/api/questions` | Admin | List/add questions and optional reference answers |
| `GET/POST` | `/api/exams` | Authenticated / Faculty or Admin | List/create examinations |
| `POST` | `/api/sessions/start` | Student | Start an active examination |
| `GET` | `/api/sessions/{id}/resume` | Owning Student | Resume an in-progress viva |
| `POST` | `/api/sessions/{id}/answer` | Owning Student | Evaluate and submit an answer |
| `POST` | `/api/sessions/{id}/expire` | Owning Student | Complete a session after its time limit |
| `POST` | `/api/sessions/{id}/end` | Owning Student | End early while saving submitted answers |
| `GET` | `/api/results` | Student | Own results and feedback |
| `GET` | `/api/faculty/sessions` | Faculty or Admin | Review all student sessions |
| `PATCH` | `/api/responses/{id}/marks` | Faculty or Admin | Override marks (within question maximum) |
| `GET` | `/api/admin/summary` | Admin | Dashboard counts |

Full request/response schemas and the interactive OpenAPI UI are available at `/docs`.

## Tests

Install the requirements, then run:

```powershell
pytest -q
```

Tests use a separate in-memory database and cover authentication, role boundaries, the complete student exam workflow, persistence of evaluated responses, faculty mark overrides, and mark validation.
