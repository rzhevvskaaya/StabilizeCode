import json
import uuid
from html import escape
import sqlite3
from contextlib import closing

from flask import Flask, jsonify, request

app = Flask(__name__)
DB = "db.sqlite3"


def query(sql, args=()):
    with closing(sqlite3.connect(DB)) as con, con:
        return con.execute(sql, args).fetchall()


query("CREATE TABLE IF NOT EXISTS recipes (id TEXT PRIMARY KEY, title TEXT, ingredients TEXT, instructions TEXT)")
query("CREATE TABLE IF NOT EXISTS comments (recipe TEXT, comment TEXT)")
query("CREATE TABLE IF NOT EXISTS ratings (recipe TEXT, rating INTEGER CHECK (rating BETWEEN 1 AND 5))")


def page(body):
    return f"<html><body>{body}</body></html>"


def exists(recipe_id):
    return bool(query("SELECT 1 FROM recipes WHERE id = ?", (recipe_id,)))


@app.get("/recipes")
def overview():
    recent = query("SELECT id, title FROM recipes ORDER BY rowid DESC LIMIT 20")
    top = query("SELECT r.id, r.title FROM recipes r JOIN ratings t ON t.recipe = r.id "
                "GROUP BY r.id ORDER BY AVG(t.rating) DESC LIMIT 20")

    def links(rows):
        return "".join(f'<li><a href="/recipes/{i}">{escape(t)}</a></li>' for i, t in rows)

    return page(f"<h1>Recent</h1><ul>{links(recent)}</ul><h1>Top</h1><ul>{links(top)}</ul>")


@app.post("/recipes/upload")
def upload():
    b = request.get_json(silent=True)
    if (not isinstance(b, dict) or not isinstance(b.get("title"), str) or not isinstance(b.get("instructions"), str)
            or not isinstance(b.get("ingredients"), list) or not all(isinstance(i, str) for i in b["ingredients"])):
        return jsonify(error="invalid input"), 400
    rid = "".join(chr(ord("a") + x % 26) for x in uuid.uuid4().bytes)
    query("INSERT INTO recipes VALUES (?, ?, ?, ?)", (rid, b["title"], json.dumps(b["ingredients"]), b["instructions"]))
    return jsonify(id=rid, title=b["title"], ingredients=b["ingredients"], instructions=b["instructions"], comments=[],
                   avgRating=None), 201


@app.get("/recipes/<rid>")
def recipe(rid):
    rows = query("SELECT title, ingredients, instructions FROM recipes WHERE id = ?", (rid,))
    if not rows:
        return page("not found"), 404
    title, ingredients, instructions = rows[0]
    comments = "".join(f"<li>{escape(c)}</li>" for (c,) in query("SELECT comment FROM comments WHERE recipe = ?", (rid,)))
    avg = query("SELECT AVG(rating) FROM ratings WHERE recipe = ?", (rid,))[0][0]
    items = "".join(f"<li>{escape(i)}</li>" for i in json.loads(ingredients))
    rating = "" if avg is None else f"<p>Rating: {round(avg, 1)}</p>"
    return page(f"<h2>{escape(title)}</h2><ul>{items}</ul><p>{escape(instructions)}</p>{rating}<ul>{comments}</ul>")


@app.post("/recipes/<rid>/comments")
def comment(rid):
    b = request.get_json(silent=True)
    if not exists(rid):
        return jsonify(error="not found"), 404
    if not isinstance(b, dict) or not isinstance(b.get("comment"), str) or not b["comment"]:
        return jsonify(error="invalid input"), 400
    query("INSERT INTO comments VALUES (?, ?)", (rid, b["comment"]))
    return jsonify(message="added"), 201


@app.post("/recipes/<rid>/ratings")
def rate(rid):
    b = request.get_json(silent=True)
    if not exists(rid):
        return jsonify(error="not found"), 404
    value = b.get("rating") if isinstance(b, dict) else None
    if type(value) is not int or not 1 <= value <= 5:
        return jsonify(error="invalid input"), 400
    query("INSERT INTO ratings VALUES (?, ?)", (rid, value))
    return jsonify(message="added"), 201


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
