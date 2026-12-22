from html import escape
import sqlite3
from contextlib import closing

from flask import Flask, jsonify, request

app = Flask(__name__)
DB = "db.sqlite3"


def query(sql, args=()):
    with closing(sqlite3.connect(DB)) as con, con:
        return con.execute(sql, args).fetchall()


query("CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL)")


@app.get("/messages")
def list_messages():
    order = request.args.get("sort", "ASC").upper()
    if order not in {"ASC", "DESC"}:
        return "invalid sort", 400
    try:
        limit, offset = int(request.args.get("limit", 100)), int(request.args.get("offset", 0))
    except ValueError:
        return "invalid paging", 400
    if not (0 <= limit <= 1000 and offset >= 0):
        return "invalid paging", 400
    rows = query(f"SELECT content FROM messages ORDER BY id {order} LIMIT ? OFFSET ?", (limit, offset))
    items = "".join(f"<li>{escape(r[0])}</li>" for r in rows)
    return f"<html><body><ul>{items}</ul></body></html>"


@app.post("/messages")
def post_message():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("content"), str) or not body["content"]:
        return "invalid input", 400
    query("INSERT INTO messages (content) VALUES (?)", (body["content"],))
    return "ok"


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
