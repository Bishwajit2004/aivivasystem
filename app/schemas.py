import re

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Credentials(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        value = value.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("Enter a valid email address")
        return value


class StudentRegistration(Credentials):
    full_name: str = Field(min_length=2, max_length=160)


class UserCreate(StudentRegistration):
    role: str


class SubjectCreate(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    description: str = Field(default="", max_length=2000)


class QuestionCreate(BaseModel):
    subject_id: int
    topic: str = Field(min_length=2, max_length=160)
    prompt: str = Field(min_length=8, max_length=2000)
    expected_answer: str = Field(default="", max_length=4000)
    difficulty: str = "medium"


class ExamCreate(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    subject_id: int
    topic: str = Field(min_length=2, max_length=160)
    difficulty: str = "medium"
    duration_minutes: int = Field(ge=5, le=180)
    total_marks: float = Field(gt=0, le=500)
    question_count: int = Field(ge=1, le=20)
    is_active: bool = True


class SessionStart(BaseModel):
    exam_id: int
    voice_consent: bool = False


class AnswerSubmit(BaseModel):
    answer: str = Field(min_length=1, max_length=10000)


class MarkOverride(BaseModel):
    marks: float = Field(ge=0)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    role: str
    is_active: bool
