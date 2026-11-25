import sys
from getpass import getpass

sys.path.insert(0, "backend")

from fastapi.testclient import TestClient
from app.main import app

email = input("Admin email: ").strip()
password = getpass("Admin password: ")

with TestClient(app) as client:
    login = client.post(
        "/auth/login",
        json={"email": email, "password": password}
    )

    if login.status_code != 200:
        print("Login failed:", login.json())
        sys.exit(1)

    token = login.json()["access_token"]
    user_id = login.json()["user"]["id"]

    headers = {"Authorization": f"Bearer {token}"}

    role_test = client.patch(
        f"/users/{user_id}/role",
        json={"role": "Staff"},
        headers=headers
    )

    status_test = client.patch(
        f"/users/{user_id}/status",
        json={"isActive": False},
        headers=headers
    )

    print("Self-demotion HTTP Status:", role_test.status_code)
    print("Self-deactivation HTTP Status:", status_test.status_code)