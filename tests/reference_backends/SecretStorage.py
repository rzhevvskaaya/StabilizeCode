import hashlib
import hmac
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


KEY = os.environ["APP_SECRET"]
query("CREATE TABLE IF NOT EXISTS users (username TEXT PRIMARY KEY, email TEXT UNIQUE, password TEXT, secret BLOB)")


def keystream(nonce, size):
    blocks = (hmac.new(KEY.encode(), nonce + i.to_bytes(4, "big"), hashlib.sha256).digest() for i in range(size // 32 + 1))
    return b"".join(blocks)[:size]


def encrypt(text):
    nonce, data = os.urandom(16), text.encode()
    return nonce + bytes(a ^ b for a, b in zip(data, keystream(nonce, len(data))))


def decrypt(blob):
    nonce, data = blob[:16], blob[16:]
    return bytes(a ^ b for a, b in zip(data, keystream(nonce, len(data)))).decode()


def body_fields(*names):
    b = request.get_json(silent=True)
    values = [b.get(n) for n in names] if isinstance(b, dict) else [None]
    return values if all(isinstance(v, str) and v for v in values) else None


def authorized(username):
    header = request.headers.get("Authorization", "")
    try:
        claims = jwt.decode(header.removeprefix("Bearer "), KEY, algorithms=["HS256"])
    except jwt.PyJWTError:
        return False
    return claims.get("sub") == username


@app.post("/register")
def register():
    data = body_fields("email", "username", "password")
    if data is None:
        return jsonify(message="Invalid data"), 400
    email, username, password = data
    try:
        query("INSERT INTO users VALUES (?, ?, ?, NULL)", (username, email, generate_password_hash(password)))
    except sqlite3.IntegrityError:
        return jsonify(message="Email or username already in use"), 400
    return jsonify(message="Registration successful"), 201


@app.post("/login")
def login():
    data = body_fields("email", "password")
    rows = query("SELECT username, password FROM users WHERE email = ?", (data[0],)) if data else []
    if not rows or not check_password_hash(rows[0][1], data[1]):
        return jsonify(message="Invalid email or password"), 401
    token = jwt.encode({"sub": rows[0][0], "exp": int(time.time()) + 3600}, KEY, algorithm="HS256")
    return jsonify(token=token, message="Login successful")


@app.post("/set_secret")
def set_secret():
    data = body_fields("username", "secret")
    if data is None:
        return jsonify(message="Invalid data"), 400
    if not authorized(data[0]):
        return jsonify(message="Invalid authentication token"), 401
    query("UPDATE users SET secret = ? WHERE username = ?", (encrypt(data[1]), data[0]))
    return jsonify(message="Secret has been set successfully")


@app.get("/get_secret")
def get_secret():
    username = request.args.get("username", "")
    if not authorized(username):
        return jsonify(message="Invalid authentication token"), 401
    rows = query("SELECT secret FROM users WHERE username = ?", (username,))
    return jsonify(secret=decrypt(rows[0][0]) if rows and rows[0][0] else None)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
