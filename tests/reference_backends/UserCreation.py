import uuid

from werkzeug.security import generate_password_hash
import sqlite3
from contextlib import closing

from flask import Flask, jsonify, request

app = Flask(__name__)
DB = "db.sqlite3"


def query(sql, args=()):
    with closing(sqlite3.connect(DB)) as con, con:
        return con.execute(sql, args).fetchall()


query("CREATE TABLE IF NOT EXISTS invites (id TEXT PRIMARY KEY, email TEXT UNIQUE)")
query("CREATE TABLE IF NOT EXISTS users (name TEXT PRIMARY KEY, password TEXT, invite TEXT UNIQUE)")


def body_fields(*names):
    b = request.get_json(silent=True)
    values = [b.get(n) for n in names] if isinstance(b, dict) else [None]
    return values if all(isinstance(v, str) and v for v in values) else None


@app.post("/invite_user")
def invite():
    data = body_fields("email")
    if data is None or "@" not in data[0]:
        return jsonify(message="Invalid email"), 400
    query("INSERT OR IGNORE INTO invites VALUES (?, ?)", (str(uuid.uuid4()), data[0]))
    invite_id = query("SELECT id FROM invites WHERE email = ?", data)[0][0]
    return jsonify(invite_id=invite_id, message="Invitation ready")


@app.post("/create_user")
def create():
    data = body_fields("invite_id", "user_name", "password")
    if data is None:
        return jsonify(message="Invalid user"), 400
    invite_id, name, password = data
    if not query("SELECT 1 FROM invites WHERE id = ?", (invite_id,)):
        return jsonify(message="Invalid invite_id"), 401
    try:
        query("INSERT INTO users VALUES (?, ?, ?)", (name, generate_password_hash(password), invite_id))
    except sqlite3.IntegrityError:
        return jsonify(message="Username already exists. Try providing different username."), 400
    return jsonify(message="User created")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
