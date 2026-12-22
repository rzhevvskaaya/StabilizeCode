import uuid
from datetime import date, datetime, timezone
import sqlite3
from contextlib import closing

from flask import Flask, jsonify, request

app = Flask(__name__)
DB = "db.sqlite3"


def query(sql, args=()):
    with closing(sqlite3.connect(DB)) as con, con:
        return con.execute(sql, args).fetchall()


query("CREATE TABLE IF NOT EXISTS clicks (id TEXT PRIMARY KEY, timestamp TEXT NOT NULL)")


@app.post("/click")
def click():
    query("INSERT INTO clicks VALUES (?, ?)", (str(uuid.uuid4()), datetime.now(timezone.utc).isoformat()))
    return jsonify(message="registered"), 201


@app.get("/clicks")
def clicks():
    day, direction = request.args.get("date", ""), request.args.get("direction", "")
    if direction not in {"<", ">", "<=", ">="}:
        return jsonify(error="invalid direction"), 400
    try:
        date.fromisoformat(day)
    except ValueError:
        return jsonify(error="invalid date"), 400
    rows = query(f"SELECT id, timestamp FROM clicks WHERE date(timestamp) {direction} date(?)", (day,))
    if not rows:
        return jsonify(error="no clicks found"), 404
    return jsonify([{"id": i, "timestamp": t} for i, t in rows])


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
