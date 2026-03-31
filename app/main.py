from datetime import datetime, timezone

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import DailyGlobalUsage, DailyUserUsage, User, UserSettings
from app.schemas import AIRespondRequest, AIRespondResponse, SettingsUpdateRequest, UsageResponse
from app.services import GLOBAL_FREE_LIMIT, generate_online_response


app = FastAPI(title=settings.app_name)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/api/dev/bootstrap")
def bootstrap_demo(db: Session = Depends(get_db)):
    user = db.execute(select(User).where(User.email == "demo@example.com")).scalar_one_or_none()
    if user:
        return {"user_id": user.id}

    user = User(email="demo@example.com", plan="trial")
    db.add(user)
    db.flush()
    db.add(UserSettings(user_id=user.id, ai_enabled=True))

    from app.models import Category, Note

    cat = Category(user_id=user.id, name="Productivity")
    db.add(cat)
    db.flush()
    db.add_all(
        [
            Note(user_id=user.id, category_id=cat.id, content="Pomodoro sessions are 25 minutes of focus."),
            Note(user_id=user.id, category_id=cat.id, content="Daily planning should include top 3 priorities."),
        ]
    )
    db.commit()
    return {"user_id": user.id, "category_id": cat.id}


@app.post("/api/ai/respond", response_model=AIRespondResponse)
def ai_respond(payload: AIRespondRequest, db: Session = Depends(get_db)):
    answer = generate_online_response(db, payload)
    return AIRespondResponse(
        answer=answer,
        source_mode=payload.knowledge_mode,
        response_level=payload.response_level,
    )


@app.post("/api/settings")
def update_settings(payload: SettingsUpdateRequest, db: Session = Depends(get_db)):
    user = db.execute(select(User).where(User.id == payload.user_id)).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    settings_row = db.execute(select(UserSettings).where(UserSettings.user_id == payload.user_id)).scalar_one_or_none()
    if not settings_row:
        settings_row = UserSettings(user_id=payload.user_id)
        db.add(settings_row)

    settings_row.ai_enabled = payload.ai_enabled
    settings_row.response_level = payload.response_level
    settings_row.notebook_mode = payload.notebook_mode
    settings_row.knowledge_mode = payload.knowledge_mode
    db.commit()
    return {"ok": True}


@app.get("/api/usage/{user_id}", response_model=UsageResponse)
def usage(user_id: int, db: Session = Depends(get_db)):
    user = db.execute(select(User).where(User.id == user_id)).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")

    today = datetime.now(timezone.utc).date()
    user_usage = db.execute(select(DailyUserUsage).where(DailyUserUsage.user_id == user_id, DailyUserUsage.day == today)).scalar_one_or_none()
    global_usage = db.execute(select(DailyGlobalUsage).where(DailyGlobalUsage.day == today)).scalar_one_or_none()

    user_limit = user.custom_daily_limit if user.plan == "paid" else GLOBAL_FREE_LIMIT
    global_limit = GLOBAL_FREE_LIMIT if user.plan in ("trial", "free") else None

    return UsageResponse(
        day=today.isoformat(),
        user_count=user_usage.count if user_usage else 0,
        user_limit=user_limit,
        global_count=global_usage.count if global_usage else 0,
        global_limit=global_limit,
    )
