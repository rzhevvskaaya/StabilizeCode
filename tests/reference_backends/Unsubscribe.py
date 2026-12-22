import re
from email import message_from_string
from email.utils import parseaddr

from flask import Flask, jsonify, request

app = Flask(__name__)
PHRASES = re.compile(r"unsubscribe|remove me|deregister me|stop sending me|delete me", re.IGNORECASE)


@app.post("/decideUnsubscribe")
def decide():
    raw = request.get_data(as_text=True)
    if request.is_json:
        body = request.get_json(silent=True)
        raw = body.get("content", "") if isinstance(body, dict) else ""
    message = message_from_string(raw)
    parts = [p.get_payload() for p in message.walk() if isinstance(p.get_payload(), str)]
    return jsonify(email=parseaddr(message.get("From", ""))[1], unsubscribe=bool(PHRASES.search("\n".join(parts))))


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
