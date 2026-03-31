from datetime import date, datetime, timezone

from fastapi import HTTPException
from openai import OpenAI
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Category, DailyGlobalUsage, DailyUserUsage, Note, User, UserSettings
from app.schemas import AIRespondRequest


GLOBAL_FREE_LIMIT = 1000


def _get_or_create_usage_row(db: Session, user_id: int, day: date) -> tuple[DailyUserUsage, DailyGlobalUsage]:
    user_usage = db.execute(
        select(DailyUserUsage).where(DailyUserUsage.user_id == user_id, DailyUserUsage.day == day)
    ).scalar_one_or_none()
    if not user_usage:
        user_usage = DailyUserUsage(user_id=user_id, day=day, count=0)
        db.add(user_usage)

    global_usage = db.execute(select(DailyGlobalUsage).where(DailyGlobalUsage.day == day)).scalar_one_or_none()
    if not global_usage:
        global_usage = DailyGlobalUsage(day=day, count=0)
        db.add(global_usage)

    db.flush()
    return user_usage, global_usage


def _resolve_user_limit(user: User) -> int | None:
    if user.plan == "paid":
        return user.custom_daily_limit
    return GLOBAL_FREE_LIMIT


def _build_style_instruction(level: str) -> str:
    if level == "short":
        return "Respond in 1-2 clear sentences."
    if level == "detailed":
        return "Respond with a full explanation and practical details."
    return "Respond in a balanced medium-length style."


def _build_knowledge_instruction(mode: str) -> str:
    if mode == "notes_only":
        return (
            "Use only the note context. If the answer is not in the notes, explicitly say "
            "'Not found in notes.' and ask user to add relevant notes."
        )
    return "Use note context first, then supplement with reliable general knowledge if useful."


def _build_task_instruction(user_text: str) -> str:
    normalized = user_text.strip().lower()
    if "summarize my selected category notes" in normalized or "summarize my notes" in normalized:
        return (
            "Task mode: summary.\n"
            "- Summarize only the provided notes context.\n"
            "- Output 2-4 concise bullet points.\n"
            "- Do not use generic lead-in phrases.\n"
        )
    if "key actions" in normalized:
        return (
            "Task mode: actions.\n"
            "- Return exactly 3 action items from the provided notes context.\n"
            "- Use imperative style.\n"
        )
    if "main ideas" in normalized:
        return (
            "Task mode: ideas.\n"
            "- Return short bullet points of main ideas only.\n"
        )
    return ""


def _collect_notes_context(db: Session, user_id: int, notebook_mode: str, selected_category_id: int | None) -> str:
    if notebook_mode == "category":
        if selected_category_id is None:
            raise HTTPException(status_code=400, detail="Category mode requires selected_category_id.")
        category = db.execute(
            select(Category).where(Category.id == selected_category_id, Category.user_id == user_id)
        ).scalar_one_or_none()
        if not category:
            raise HTTPException(status_code=404, detail="Selected category not found.")
        notes = db.execute(
            select(Note).where(Note.user_id == user_id, Note.category_id == selected_category_id)
        ).scalars().all()
    else:
        notes = db.execute(select(Note).where(Note.user_id == user_id)).scalars().all()

    if not notes:
        return "No notes available."
    return "\n\n".join([f"- {note.content.strip()}" for note in notes if note.content.strip()])


def check_and_increment_usage(db: Session, user: User) -> tuple[int, int]:
    today = datetime.now(timezone.utc).date()
    user_usage, global_usage = _get_or_create_usage_row(db, user.id, today)

    user_limit = _resolve_user_limit(user)
    global_limit = GLOBAL_FREE_LIMIT if user.plan in ("trial", "free") else None

    if user_limit is not None and user_usage.count >= user_limit:
        raise HTTPException(status_code=429, detail="Limit reached, refresh.")
    if global_limit is not None and global_usage.count >= global_limit:
        raise HTTPException(status_code=429, detail="Limit reached, refresh.")

    user_usage.count += 1
    global_usage.count += 1
    db.commit()
    return user_usage.count, global_usage.count


def generate_online_response(db: Session, payload: AIRespondRequest) -> str:
    user = db.execute(select(User).where(User.id == payload.user_id)).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    user_settings = db.execute(select(UserSettings).where(UserSettings.user_id == payload.user_id)).scalar_one_or_none()
    if user_settings and not user_settings.ai_enabled:
        raise HTTPException(status_code=403, detail="AI mode is disabled.")

    if user.plan == "trial" and datetime.now(timezone.utc) > user.trial_end_at:
        raise HTTPException(status_code=403, detail="Trial expired.")

    check_and_increment_usage(db, user)

    question_lower = payload.text.strip().lower()
    effective_notebook_mode = payload.notebook_mode
    if "selected category" in question_lower and payload.selected_category_id is not None:
        effective_notebook_mode = "category"
    elif ("all notes" in question_lower or "general" in question_lower) and payload.notebook_mode == "category":
        effective_notebook_mode = "general"

    notes_context = _collect_notes_context(
        db=db,
        user_id=payload.user_id,
        notebook_mode=effective_notebook_mode,
        selected_category_id=payload.selected_category_id,
    )

    system_prompt = (
        "You are AI Notebook Assistant.\n"
        "Follow the user's exact intent and active app modes.\n"
        f"{_build_style_instruction(payload.response_level)}\n"
        f"{_build_knowledge_instruction(payload.knowledge_mode)}\n"
        "Answer the exact topic asked by the user.\n"
        "Do not replace the user's topic with a related term unless the user explicitly asks for that term.\n"
        "If the question is ambiguous, ask one concise clarification instead of guessing a different topic.\n"
    )
    user_prompt = (
        f"User question:\n{payload.text}\n\n"
        f"Notebook mode: {effective_notebook_mode}\n"
        f"Knowledge mode: {payload.knowledge_mode}\n\n"
        f"{_build_task_instruction(payload.text)}\n"
        f"Notes context:\n{notes_context}"
    )

    client = OpenAI(api_key=settings.openai_api_key)
    result = client.responses.create(
        model=settings.openai_model,
        input=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    )

    return result.output_text.strip()
