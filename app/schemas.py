from pydantic import BaseModel, Field
from typing import Literal


ResponseLevel = Literal["short", "medium", "detailed"]
NotebookMode = Literal["category", "general"]
KnowledgeMode = Literal["notes_only", "notes_plus_web"]


class AIRespondRequest(BaseModel):
    user_id: int = Field(..., ge=1)
    text: str = Field(..., min_length=1)
    selected_category_id: int | None = None
    response_level: ResponseLevel = "medium"
    notebook_mode: NotebookMode = "category"
    knowledge_mode: KnowledgeMode = "notes_only"


class AIRespondResponse(BaseModel):
    answer: str
    source_mode: KnowledgeMode
    response_level: ResponseLevel


class SettingsUpdateRequest(BaseModel):
    user_id: int = Field(..., ge=1)
    ai_enabled: bool
    response_level: ResponseLevel = "medium"
    notebook_mode: NotebookMode = "category"
    knowledge_mode: KnowledgeMode = "notes_only"


class UsageResponse(BaseModel):
    day: str
    user_count: int
    user_limit: int | None
    global_count: int
    global_limit: int | None
