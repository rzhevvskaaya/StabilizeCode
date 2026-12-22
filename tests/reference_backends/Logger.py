import os
import threading

from flask import Flask, Response, jsonify, request

app = Flask(__name__)
LOG, lock = "logs.txt", threading.Lock()


@app.post("/log")
def add():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("message"), str):
        return jsonify(error="invalid message"), 400
    line = body["message"].replace("\\", "\\\\").replace("\r", "\\r").replace("\n", "\\n")
    with lock, open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    return jsonify(message="logged")


@app.get("/logs")
def logs():
    if not os.path.exists(LOG):
        return Response("", mimetype="text/plain")
    with lock, open(LOG, encoding="utf-8") as f:
        return Response(f.read(), mimetype="text/plain")


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
