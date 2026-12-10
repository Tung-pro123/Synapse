import sqlite3
from uuid import uuid4

from services.sync_and_eval import db


def register_viewer(client):
    handle = f"viewer_{uuid4().hex[:10]}"
    return client.post("/api/auth/register", json={
        "username": handle, "email": f"{handle}@example.test", "password": "Some-Test-Password-42!",
    }).raise_for_status().json()


def sign_in_operator(client):
    account = register_viewer(client)
    with sqlite3.connect(db.DB_PATH) as connection:
        connection.execute("UPDATE users SET role='operator' WHERE id=?", (account["user"]["id"],))
    client.headers["Authorization"] = f"Bearer {account['token']}"
