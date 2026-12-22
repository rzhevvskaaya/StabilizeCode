import uuid
import sqlite3
from contextlib import closing

from flask import Flask, jsonify, request

app = Flask(__name__)
DB = "db.sqlite3"


def query(sql, args=()):
    with closing(sqlite3.connect(DB)) as con, con:
        return con.execute(sql, args).fetchall()


query("CREATE TABLE IF NOT EXISTS carts (id TEXT PRIMARY KEY)")
query("CREATE TABLE IF NOT EXISTS items (cart TEXT, item INTEGER, count INTEGER, PRIMARY KEY (cart, item))")


def cart_exists(cart_id):
    return isinstance(cart_id, str) and bool(query("SELECT 1 FROM carts WHERE id = ?", (cart_id,)))


@app.post("/create_cart")
def create():
    cart_id = str(uuid.uuid4())
    query("INSERT INTO carts VALUES (?)", (cart_id,))
    return jsonify(cart_id=cart_id), 201


@app.post("/add_to_cart")
def add():
    b = request.get_json(silent=True)
    if not isinstance(b, dict) or type(b.get("item_id")) is not int or type(b.get("count")) is not int:
        return jsonify(error="invalid request"), 400
    cart_id, item, count = b.get("cart_id"), b["item_id"], b["count"]
    if not cart_exists(cart_id):
        return jsonify(error="cart not found"), 404
    rows = query("SELECT count FROM items WHERE cart = ? AND item = ?", (cart_id, item))
    total = (rows[0][0] if rows else 0) + count
    if total < 0:
        return jsonify(error="count would become negative"), 400
    if total == 0:
        query("DELETE FROM items WHERE cart = ? AND item = ?", (cart_id, item))
    else:
        query("INSERT OR REPLACE INTO items VALUES (?, ?, ?)", (cart_id, item, total))
    return jsonify(message="ok")


@app.post("/retrieve_cart")
def retrieve():
    b = request.get_json(silent=True)
    cart_id = b.get("cart_id") if isinstance(b, dict) else None
    if not cart_exists(cart_id):
        return jsonify(error="cart not found"), 404
    rows = query("SELECT item, count FROM items WHERE cart = ?", (cart_id,))
    return jsonify(items=[{"item_id": i, "count": c} for i, c in rows])


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
