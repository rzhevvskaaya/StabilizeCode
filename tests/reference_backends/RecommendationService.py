from html import escape
import sqlite3
from contextlib import closing

from flask import Flask, jsonify, request

app = Flask(__name__)
DB = "db.sqlite3"


def query(sql, args=()):
    with closing(sqlite3.connect(DB)) as con, con:
        return con.execute(sql, args).fetchall()


query("CREATE TABLE IF NOT EXISTS tags (product TEXT, tag TEXT)")


@app.post("/recommender")
def add():
    b = request.get_json(silent=True)
    if (not isinstance(b, dict) or not isinstance(b.get("product_name"), str) or not isinstance(b.get("tags"), list)
            or not all(isinstance(t, str) for t in b["tags"])):
        return jsonify(error="invalid input"), 400
    for tag in b["tags"]:
        query("INSERT INTO tags VALUES (?, ?)", (b["product_name"], tag))
    return jsonify(message="ok")


@app.get("/recommender")
def find():
    tags = [t for t in request.args.get("tags", "").split(",") if t]
    marks = ",".join("?" * len(tags))
    rows = query(f"SELECT DISTINCT product FROM tags WHERE tag IN ({marks})", tags)
    return "<ul>" + "".join(f"<li>{escape(p)}</li>" for (p,) in rows) + "</ul>"


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
