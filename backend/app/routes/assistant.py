"""Ask AI Assistant API route.

Answers business questions strictly from the authenticated user's own
business data in MongoDB, enforcing role-based access and business isolation.
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.assistant import answer_business_question
from app.dependencies import get_current_user


router = APIRouter(
    prefix="/assistant",
    tags=["AI Assistant"],
)


class AssistantAskRequest(BaseModel):
    question: str = Field(default="", max_length=1000)


@router.post("/ask")
def ask_assistant(
    data: AssistantAskRequest,
    current_user=Depends(get_current_user),
):
    return answer_business_question(data.question, current_user)
