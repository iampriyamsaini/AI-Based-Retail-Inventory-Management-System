
from pathlib import Path
import os

from dotenv import load_dotenv
from pymongo import MongoClient


# Load backend/.env using an absolute path so configuration never
# depends on the process working directory.
BACKEND_DIR = Path(__file__).resolve().parents[1]
ENV_FILE = BACKEND_DIR / ".env"
load_dotenv(ENV_FILE)


# The only database this project may ever use.
REQUIRED_DATABASE_NAME = "stockify-ai"

# Databases that must never be touched (e.g. the original production DB).
FORBIDDEN_DATABASE_NAMES = {
    "stockify_ai",
    "stockify",
    "stockify_prod",
    "stockify_production",
}


MONGODB_URI = os.getenv("MONGODB_URI")
DATABASE_NAME = os.getenv("DATABASE_NAME")


def assert_safe_database():
    """Abort when the configured database is missing, forbidden or incorrect.

    This is a hard safety guard: it prevents the application from silently
    falling back to the original production database.
    """
    if not MONGODB_URI:
        raise RuntimeError(
            "Aborting startup: MONGODB_URI is missing in backend/.env."
        )

    if not DATABASE_NAME:
        raise RuntimeError(
            "Aborting startup: DATABASE_NAME is missing in backend/.env "
            f"(expected '{REQUIRED_DATABASE_NAME}')."
        )

    normalized_name = DATABASE_NAME.strip().lower()

    if normalized_name in FORBIDDEN_DATABASE_NAMES:
        raise RuntimeError(
            f"Aborting startup: refusing to use forbidden database "
            f"'{DATABASE_NAME}'."
        )

    if normalized_name != REQUIRED_DATABASE_NAME:
        raise RuntimeError(
            "Aborting startup: DATABASE_NAME must be "
            f"'{REQUIRED_DATABASE_NAME}', but got '{DATABASE_NAME}'."
        )


def verify_effective_database():
    """Verify the live connection targets the required database.

    Call this before performing database writes.
    """
    assert_safe_database()

    if db.name != REQUIRED_DATABASE_NAME:
        raise RuntimeError(
            "Aborting database operation: effective database is "
            f"'{db.name}', expected '{REQUIRED_DATABASE_NAME}'."
        )

    return db.name


# Fail fast at import time if the configuration is unsafe.
assert_safe_database()


client = MongoClient(
    MONGODB_URI,
    serverSelectionTimeoutMS=5000
)

db = client[DATABASE_NAME]


def check_database_connection():
    try:
        client.admin.command("ping")
        print("MongoDB connected successfully!")
        print(f"Database: {DATABASE_NAME}")
        return True

    except Exception as error:
        print("MongoDB connection failed!")
        print(error)
        return False
