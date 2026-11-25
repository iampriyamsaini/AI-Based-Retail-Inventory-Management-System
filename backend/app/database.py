
from pymongo import MongoClient
from dotenv import load_dotenv
import os

load_dotenv()

MONGODB_URI = os.getenv(
    "MONGODB_URI",
    "mongodb://localhost:27017/"
)

DATABASE_NAME = os.getenv(
    "DATABASE_NAME",
    "stockify_ai"
)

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
