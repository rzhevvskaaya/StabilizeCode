import hashlib
import hmac
import os
from datetime import datetime, timezone
import sqlite3
from contextlib import closing

from flask import Flask, jsonify, request

app = Flask(__name__)
DB = "db.sqlite3"


def query(sql, args=()):
    with closing(sqlite3.connect(DB)) as con, con:
        return con.execute(sql, args).fetchall()


KEY = os.environ["APP_SECRET"].encode()
query("CREATE TABLE IF NOT EXISTS services (id TEXT, token TEXT, last TEXT, PRIMARY KEY (id, token))")


def digest(token):
    return hmac.new(KEY, token.encode(), hashlib.sha256).hexdigest()


def body_fields(*names):
    b = request.get_json(silent=True)
    values = [b.get(n) for n in names] if isinstance(b, dict) else [None]
    return values if all(isinstance(v, str) and v for v in values) else None


@app.post("/heartbeat")
def heartbeat():
    data = body_fields("serviceId", "token")
    if data is None:
        return jsonify(error="invalid payload"), 400
    query("INSERT OR REPLACE INTO services VALUES (?, ?, ?)",
          (data[0], digest(data[1]), datetime.now(timezone.utc).isoformat()))
    return jsonify(message="registered")


@app.post("/services")
def services():
    data = body_fields("token")
    if data is None:
        return jsonify(error="invalid payload"), 400
    rows = query("SELECT id, last FROM services WHERE token = ?", (digest(data[0]),))
    return jsonify([{"serviceId": i, "lastNotification": t} for i, t in rows])


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
