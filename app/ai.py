import json
import os
import re
import urllib.error
import urllib.request


RUBRIC_KEYS = (
    "technical_correctness",
    "conceptual_understanding",
    "relevance",
    "explanation_quality",
    "completeness",
)

STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "for", "from",
    "how", "in", "into", "is", "it", "of", "on", "or", "that", "the", "their",
    "this", "to", "use", "using", "was", "what", "when", "where", "which",
    "why", "with",
}


def adjust_difficulty(current: str, marks: float, max_marks: float) -> str:
    levels = ("easy", "medium", "hard")
    index = levels.index(current) if current in levels else 1
    ratio = marks / max_marks if max_marks > 0 else 0
    if ratio >= 0.8:
        index = min(index + 1, len(levels) - 1)
    elif ratio <= 0.35:
        index = max(index - 1, 0)
    return levels[index]


def _provider() -> str:
    provider = os.getenv("AI_PROVIDER", "demo").lower()
    if provider not in {"demo", "gemini"}:
        raise RuntimeError("AI_PROVIDER must be either 'demo' or 'gemini'.")
    return provider


def _gemini(prompt: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "")
    model = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
    if not api_key:
        raise RuntimeError("Gemini is selected but GEMINI_API_KEY is not configured.")
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    body = json.dumps(
        {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"},
        }
    ).encode()
    request = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json"}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.loads(response.read())
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(
            "Gemini request failed. Check connectivity, model configuration, and API key."
        ) from exc
    try:
        return data["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("Gemini returned an unexpected response.") from exc


def _json_response(text: str) -> dict:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise RuntimeError("AI response was not valid JSON.") from None
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise RuntimeError("AI response was not valid JSON.") from exc


def generate_question(subject: str, topic: str, difficulty: str, previous: list[dict]) -> str:
    provider = _provider()
    if provider == "gemini":
        result = _json_response(
            _gemini(
                "You are a fair academic viva examiner. Ask exactly one concise, open-ended "
                "question about the specified subject/topic, at the requested difficulty. "
                "Use prior Q&A to avoid repetition and make a relevant follow-up. Never infer "
                "emotion, honesty, or cheating. Return JSON {\"question\": \"...\"}.\n"
                + json.dumps(
                    {"subject": subject, "topic": topic, "difficulty": difficulty, "history": previous}
                )
            )
        )
        question = result.get("question")
        if not isinstance(question, str) or not question.strip():
            raise RuntimeError("AI did not provide a valid question.")
        return question.strip()
    if difficulty == "easy":
        follow_up = "Define the main concept and give a simple example."
    elif difficulty == "hard":
        follow_up = "Compare two approaches and explain their trade-offs."
    else:
        follow_up = "Explain how the concept works and give a practical example."
    return f"For the topic {topic}, {follow_up}"


def _content_tokens(text: str) -> set[str]:
    tokens = set()
    for token in re.findall(r"[a-z0-9]+", text.lower()):
        if token in STOP_WORDS or len(token) < 3:
            continue
        if token.endswith("ies") and len(token) > 5:
            token = token[:-3] + "y"
        elif token.endswith("ing") and len(token) > 6:
            token = token[:-3]
        elif token.endswith("ed") and len(token) > 5:
            token = token[:-2]
        elif token.endswith("s") and len(token) > 4:
            token = token[:-1]
        tokens.add(token)
    return tokens


def evaluate_answer(
    subject: str, topic: str, difficulty: str, question: str, answer: str, expected: str, max_marks: float
) -> dict:
    provider = _provider()
    if provider == "gemini":
        prompt = (
            "Evaluate this viva answer fairly using the five rubric dimensions below. "
            "Give each dimension a score from 0 to 5. Base technical correctness partly on "
            "the reference answer when provided; allow valid alternate explanations. Do not "
            "infer emotion, honesty, or cheating. Return JSON with keys technical_correctness, "
            "conceptual_understanding, relevance, explanation_quality, completeness (numeric "
            "0-5), feedback (string), suggestions (string), correct_answer (string). "
            "When a reference answer is provided, use that as correct_answer. Otherwise give "
            "a concise accurate model answer to the question.\n"
            + json.dumps(
                {
                    "subject": subject,
                    "topic": topic,
                    "difficulty": difficulty,
                    "question": question,
                    "answer": answer,
                    "reference_answer": expected,
                    "max_marks": max_marks,
                }
            )
        )
        result = _json_response(_gemini(prompt))
        try:
            rubric = {key: max(0.0, min(5.0, float(result[key]))) for key in RUBRIC_KEYS}
            feedback = str(result["feedback"])[:2000]
            suggestions = str(result["suggestions"])[:2000]
            correct_answer = expected.strip() or str(result["correct_answer"]).strip()[:4000]
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError("AI evaluation did not match the required rubric.") from exc
    else:
        correct_answer = expected.strip()
        answer_tokens = _content_tokens(answer)
        reference_tokens = _content_tokens(correct_answer)
        if not reference_tokens:
            rubric = {key: 0.0 for key in RUBRIC_KEYS}
            feedback = (
                "This demo answer cannot be reliably graded because the question has no faculty "
                "reference answer. Ask faculty to add one to the question bank."
            )
            suggestions = "No verified model answer is available for this question."
        else:
            coverage = len(answer_tokens & reference_tokens) / len(reference_tokens)
            if coverage < 0.1:
                rubric = {key: 0.0 for key in RUBRIC_KEYS}
                feedback = (
                    "Incorrect or unrelated answer: it does not include the key ideas expected "
                    "for this question. Review the answer guide below."
                )
                suggestions = "Re-read the question, define its key terms, and explain how they relate."
            else:
                content_quality = min(5.0, coverage * 5)
                answer_length = len(answer.split())
                rubric = {
                    "technical_correctness": round(content_quality, 2),
                    "conceptual_understanding": round(content_quality, 2),
                    "relevance": round(min(5.0, len(answer_tokens & reference_tokens) * 1.5), 2),
                    "explanation_quality": round(min(content_quality, 1.0 + answer_length / 20), 2),
                    "completeness": round(content_quality, 2),
                }
                feedback = (
                    "Your answer includes some expected ideas. Compare it with the answer guide "
                    "and add any missing key points."
                )
                suggestions = "Explain each key term clearly and connect it to the question."

    score = sum(rubric.values()) / 25 * max_marks
    return {
        **rubric,
        "marks": round(min(max_marks, max(0.0, score)), 2),
        "max_marks": round(max_marks, 2),
        "feedback": feedback,
        "suggestions": suggestions,
        "correct_answer": correct_answer,
    }
