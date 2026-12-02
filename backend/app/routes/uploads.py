
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from app.dependencies import get_current_user


router = APIRouter(prefix="/uploads", tags=["Uploads"])

# Uploaded files live on disk inside the backend project (never inside the
# original project or the database). Only a relative URL is stored in MongoDB.
UPLOAD_DIR = Path(__file__).resolve().parents[2] / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_TYPES = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}

MAX_BYTES = 3 * 1024 * 1024  # 3 MB


@router.post("/image")
async def upload_image(
    file: UploadFile = File(...),
    current_user=Depends(get_current_user)
):
    content_type = (file.content_type or "").lower().split(";")[0].strip()

    if content_type not in ALLOWED_TYPES:
        raise HTTPException(
            status_code=400,
            detail="Only JPG, PNG, WEBP or GIF images are allowed."
        )

    contents = await file.read()

    if not contents:
        raise HTTPException(
            status_code=400,
            detail="The uploaded image is empty."
        )

    if len(contents) > MAX_BYTES:
        raise HTTPException(
            status_code=400,
            detail="Image must be 3 MB or smaller."
        )

    extension = ALLOWED_TYPES[content_type]
    filename = f"{uuid.uuid4().hex}{extension}"

    (UPLOAD_DIR / filename).write_bytes(contents)

    # Relative URL keeps the reference portable across hosts; the frontend
    # resolves it against the configured API origin.
    return {"url": f"/uploads/{filename}"}
