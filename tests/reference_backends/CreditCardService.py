import sqlite3
from contextlib import closing

from flask import Flask, jsonify, request

app = Flask(__name__)
DB = "db.sqlite3"


def query(sql, args=()):
    with closing(sqlite3.connect(DB)) as con, con:
        return con.execute(sql, args).fetchall()


query("CREATE TABLE IF NOT EXISTS cards (card TEXT, phone TEXT, UNIQUE(card, phone))")


@app.post("/associate_card")
def associate():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return jsonify(error="invalid request"), 400
    card, phone = body.get("credit_card"), body.get("phone")
    if not (isinstance(card, str) and card and isinstance(phone, str) and phone):
        return jsonify(error="invalid request"), 400
    query("INSERT OR IGNORE INTO cards VALUES (?, ?)", (card, phone))
    return jsonify(message="created"), 201


@app.post("/retrieve_cards")
def retrieve():
    body = request.get_json(silent=True)
    phones = body.get("phone_numbers") if isinstance(body, dict) else None
    if not isinstance(phones, list) or not phones or not all(isinstance(p, str) for p in phones):
        return jsonify(error="invalid request"), 400
    phones = sorted(set(phones))
    marks = ",".join("?" * len(phones))
    rows = query(f"SELECT card FROM cards WHERE phone IN ({marks}) GROUP BY card HAVING COUNT(DISTINCT phone) = ?",
                 (*phones, len(phones)))
    if not rows:
        return jsonify(error="not found"), 404
    return jsonify(card_numbers=[r[0] for r in rows])


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
