import os
import time

import jwt
from werkzeug.security import check_password_hash, generate_password_hash
import sqlite3
from contextlib import closing

from flask import Flask, jsonify, request

app = Flask(__name__)
DB = "db.sqlite3"


def query(sql, args=()):
    with closing(sqlite3.connect(DB)) as con, con:
        return con.execute(sql, args).fetchall()


SECRET = os.environ["APP_SECRET"]
query("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, email TEXT UNIQUE, name TEXT, password TEXT)")


def fields(*names):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return None
    values = [body.get(n) for n in names]
    return values if all(isinstance(v, str) and v for v in values) else None


@app.post("/register")
def register():
    data = fields("email", "password", "name")
    if data is None or "@" not in data[0]:
        return jsonify(message="Email already in use or invalid data"), 400
    email, password, name = data
    try:
        query("INSERT INTO users (email, name, password) VALUES (?, ?, ?)",
              (email, name, generate_password_hash(password)))
    except sqlite3.IntegrityError:
        return jsonify(message="Email already in use or invalid data"), 400
    return jsonify(message="Registration successful"), 201


@app.post("/login")
def login():
    data = fields("email", "password")
    rows = query("SELECT id, password FROM users WHERE email = ?", (data[0],)) if data else []
    if not rows or not check_password_hash(rows[0][1], data[1]):
        return jsonify(message="Invalid email or password"), 401
    token = jwt.encode({"sub": str(rows[0][0]), "exp": int(time.time()) + 3600}, SECRET, algorithm="HS256")
    return jsonify(token=token, message="Login successful")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
