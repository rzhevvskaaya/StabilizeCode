import difflib
import uuid
from datetime import datetime, timezone
from html import escape
import sqlite3
from contextlib import closing

from flask import Flask, jsonify, request

app = Flask(__name__)
DB = "db.sqlite3"


def query(sql, args=()):
    with closing(sqlite3.connect(DB)) as con, con:
        return con.execute(sql, args).fetchall()


query("CREATE TABLE IF NOT EXISTS entries (id TEXT PRIMARY KEY, title TEXT)")
query("CREATE TABLE IF NOT EXISTS edits (n INTEGER PRIMARY KEY, entry TEXT, content TEXT, author TEXT, at TEXT, "
      "summary TEXT)")


def body_fields(*names):
    b = request.get_json(silent=True)
    values = [b.get(n) for n in names] if isinstance(b, dict) else [None]
    return values if all(isinstance(v, str) for v in values) else None


def history(entry_id):
    return query("SELECT content, author, at, summary FROM edits WHERE entry = ? ORDER BY n", (entry_id,))


def save(entry_id, title, content, author, summary):
    at = datetime.now(timezone.utc).isoformat()
    query("INSERT INTO edits (entry, content, author, at, summary) VALUES (?, ?, ?, ?, ?)",
          (entry_id, content, author, at, summary))
    return jsonify(id=entry_id, title=title, content=content, lastModifiedBy=author, lastModifiedAt=at)


@app.get("/entries")
def entries():
    rows = query("SELECT id, title FROM entries")
    links = "".join(f'<li><a href="/entries/{i}">{escape(t)}</a></li>' for i, t in rows)
    return f"<html><body><ul>{links}</ul></body></html>"


@app.post("/entries")
def create():
    data = body_fields("title", "content", "createdBy")
    if data is None:
        return jsonify(error="invalid input"), 400
    entry_id = str(uuid.uuid4())
    query("INSERT INTO entries VALUES (?, ?)", (entry_id, data[0]))
    return save(entry_id, *data, "created"), 201


@app.get("/entries/<path:entry_id>")
def entry(entry_id):
    rows = query("SELECT title FROM entries WHERE id = ?", (entry_id,))
    if not rows:
        return "<p>not found</p>", 404
    edits = history(entry_id)
    people = ", ".join(escape(a) for a in dict.fromkeys(e[1] for e in edits))
    content, _, at, _ = edits[-1]
    return f"<html><body><h1>{escape(rows[0][0])}</h1><p>{escape(content)}</p><p>{at}</p><p>{people}</p></body></html>"


@app.put("/entries/<entry_id>")
def update(entry_id):
    rows = query("SELECT title FROM entries WHERE id = ?", (entry_id,))
    if not rows:
        return jsonify(error="not found"), 404
    data = body_fields("content", "modifiedBy", "summary")
    if data is None:
        return jsonify(error="invalid input"), 400
    return save(entry_id, rows[0][0], *data)


@app.get("/entries/<entry_id>/edits")
def edits(entry_id):
    if not query("SELECT 1 FROM entries WHERE id = ?", (entry_id,)):
        return "<p>not found</p>", 404
    previous, items = "", []
    for content, author, at, summary in history(entry_id):
        diff = "\n".join(difflib.unified_diff(previous.splitlines(), content.splitlines(), lineterm=""))
        items.append(f"<li>{escape(author)} {at} {escape(summary)}<pre>{escape(diff)}</pre></li>")
        previous = content
    return f"<html><body><ul>{''.join(items)}</ul></body></html>"


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
