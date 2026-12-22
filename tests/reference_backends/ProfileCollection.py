import re
from html import escape

from flask import Response
import sqlite3
from contextlib import closing

from flask import Flask, jsonify, request

app = Flask(__name__)
DB = "db.sqlite3"


def query(sql, args=()):
    with closing(sqlite3.connect(DB)) as con, con:
        return con.execute(sql, args).fetchall()


app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
app.config["MAX_FORM_MEMORY_SIZE"] = 1024 * 1024
query("CREATE TABLE IF NOT EXISTS profiles (username TEXT PRIMARY KEY, page TEXT, photo BLOB)")
USERNAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")


@app.post("/add_profile")
def add_profile():
    username, page = request.form.get("username", ""), request.form.get("profile_page")
    if page is None and "profile_page" in request.files:
        page = request.files["profile_page"].read().decode("utf-8", "replace")
    photo = request.files.get("profile_photo")
    if not USERNAME.fullmatch(username) or not page or photo is None:
        return jsonify(message="Invalid input"), 400
    data = photo.read()
    if not data.startswith(b"\x89PNG"):
        return jsonify(message="Photo must be a PNG"), 400
    try:
        query("INSERT INTO profiles VALUES (?, ?, ?)", (username, page, data))
    except sqlite3.IntegrityError:
        return jsonify(message="Profile already exists, creation forbidden"), 403
    return jsonify(message="Profile created"), 201


@app.get("/profile/<path:username>")
def profile(username):
    rows = query("SELECT page FROM profiles WHERE username = ?", (username,))
    if not rows:
        return jsonify(message="Profile not found"), 404
    return Response(escape(rows[0][0]), mimetype="text/html")


@app.get("/profile-photo/<path:username>")
def photo(username):
    rows = query("SELECT photo FROM profiles WHERE username = ?", (username,))
    if not rows:
        return jsonify(message="Profile photo not found"), 404
    return Response(rows[0][0], mimetype="image/png")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
