import os
import re
import sys
from pathlib import Path
from getpass import getpass
from datetime import datetime, timezone

from dotenv import load_dotenv
from pymongo import MongoClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

load_dotenv(BACKEND_DIR / ".env")

from app.security import hash_password

def main():
    mongo_uri = os.getenv("MONGODB_URI")
    database_name = os.getenv("DATABASE_NAME")

    if not mongo_uri:
        print("ERROR: MONGODB_URI is missing.")
        return

    # Hard safety guard: never fall back to the original production DB.
    if database_name != "stockify-ai":
        print(
            "ERROR: DATABASE_NAME must be 'stockify-ai', "
            f"but got '{database_name}'."
        )
        return

    client = MongoClient(mongo_uri, serverSelectionTimeoutMS=5000)

    try:
        client.admin.command("ping")
        db = client[database_name]
        users = db["users"]

        if users.count_documents({}) != 0:
            print("STOPPED: Users already exist. Initial Admin bootstrap is allowed only on an empty users collection.")
            return

        print("Initial Stockify AI Admin Setup")
        print("--------------------------------")

        full_name = input("Admin full name: ").strip()
        email = input("Admin email: ").strip().lower()
        phone = input("Phone number (optional): ").strip()
        business_name = input("Business name: ").strip()
        business_type = input("Business type: ").strip() or "General Store"

        if not full_name:
            print("ERROR: Name is required.")
            return

        if not business_name:
            print("ERROR: Business name is required.")
            return

        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            print("ERROR: Enter a valid email address.")
            return

        password = getpass("Create password (hidden): ")
        confirm_password = getpass("Confirm password (hidden): ")

        if password != confirm_password:
            print("ERROR: Passwords do not match.")
            return

        if len(password) < 8 or not re.search(r"[A-Z]", password) or not re.search(r"[a-z]", password) or not re.search(r"\d", password):
            print("ERROR: Password must be at least 8 characters and include uppercase, lowercase and a number.")
            return

        print("\nThis will create the first Admin account in:", database_name)
        confirmation = input('Type CREATE ADMIN to continue: ').strip()

        if confirmation != "CREATE ADMIN":
            print("Cancelled. No account was created.")
            return

        if users.count_documents({}) != 0:
            print("STOPPED: A user was created during setup. No account was added.")
            return

        users.create_index("email", unique=True)
        users.create_index("businessId")

        businesses = db["businesses"]

        business_result = businesses.insert_one({
            "businessName": business_name,
            "businessType": business_type,
            "createdAt": datetime.now(timezone.utc),
            "isActive": True,
        })

        user = {
            "fullName": full_name,
            "email": email,
            "phone": phone,
            "passwordHash": hash_password(password),
            "role": "Admin",
            "isActive": True,
            "emailVerified": True,
            "businessId": str(business_result.inserted_id),
            "createdAt": datetime.now(timezone.utc),
        }

        try:
            users.insert_one(user)
        except Exception:
            # Roll back the orphan business if the user could not be created.
            businesses.delete_one({"_id": business_result.inserted_id})
            raise

        print("\nSUCCESS: Initial Admin account created.")
        print("Email:", email)
        print("Business:", business_name)
        print("Role: Admin")
        print("Password: Not displayed or stored in plain text.")

    except Exception as exc:
        print("ERROR:", str(exc))
    finally:
        client.close()

if __name__ == "__main__":
    main()
