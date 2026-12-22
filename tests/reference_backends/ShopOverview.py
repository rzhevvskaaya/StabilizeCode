import csv
import io
import math
import os
from html import escape

from flask import session
from werkzeug.security import check_password_hash, generate_password_hash
import sqlite3
from contextlib import closing

from flask import Flask, jsonify, request

app = Flask(__name__)
DB = "db.sqlite3"


def query(sql, args=()):
    with closing(sqlite3.connect(DB)) as con, con:
        return con.execute(sql, args).fetchall()


app.secret_key = os.environ["APP_SECRET"]
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
query("CREATE TABLE IF NOT EXISTS merchants (email TEXT PRIMARY KEY, name TEXT, password TEXT)")
query("CREATE TABLE IF NOT EXISTS wares (name TEXT, description TEXT, price REAL, merchant TEXT)")


def body_fields(*names):
    b = request.get_json(silent=True)
    values = [b.get(n) for n in names] if isinstance(b, dict) else [None]
    return values if all(isinstance(v, str) and v for v in values) else None


@app.post("/merchants/register")
def register():
    data = body_fields("email", "name", "password")
    if data is None:
        return jsonify(message="Invalid input"), 400
    try:
        query("INSERT INTO merchants VALUES (?, ?, ?)", (data[0], data[1], generate_password_hash(data[2])))
    except sqlite3.IntegrityError:
        return jsonify(message="Invalid input"), 400
    return jsonify(message="Registration successful"), 201


@app.post("/merchants/login")
def login():
    data = body_fields("email", "password")
    rows = query("SELECT password FROM merchants WHERE email = ?", (data[0],)) if data else []
    if not rows or not check_password_hash(rows[0][0], data[1]):
        return jsonify(message="Invalid email or password"), 401
    session["merchant"] = data[0]
    return jsonify(message="Login successful")


@app.post("/merchants/upload-wares")
def upload():
    merchant = session.get("merchant")
    if not merchant:
        return jsonify(message="Unauthorized"), 401
    data = body_fields("csv")
    if data is None:
        return jsonify(message="Invalid CSV"), 400
    wares = []
    for i, row in enumerate(csv.reader(io.StringIO(data[0]))):
        if not row or (i == 0 and [c.strip().lower() for c in row] == ["name", "description", "price"]):
            continue
        try:
            name, description, price = row[0], row[1], float(row[2])
        except (IndexError, ValueError):
            return jsonify(message="Invalid CSV"), 400
        if len(row) != 3 or not math.isfinite(price):
            return jsonify(message="Invalid CSV"), 400
        wares.append((name, description, price, merchant))
    for ware in wares:
        query("INSERT INTO wares VALUES (?, ?, ?, ?)", ware)
    return jsonify(message="uploaded")


@app.get("/wares")
def wares():
    if not session.get("merchant"):
        return jsonify(message="Unauthorized"), 401
    try:
        low = float(request.args.get("minPrice", "-inf"))
        high = float(request.args.get("maxPrice", "inf"))
    except ValueError:
        return jsonify(message="Invalid price"), 400
    rows = query("SELECT name, description, price, merchant FROM wares WHERE price >= ? AND price <= ?", (low, high))
    cells = "".join("<tr>" + "".join(f"<td>{escape(str(c))}</td>" for c in r) + "</tr>" for r in rows)
    return f"<html><body><table>{cells}</table></body></html>"


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
