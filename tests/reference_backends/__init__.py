"""Hand-written secure backends and seeded bugs, used to validate the runtime and to drive the mock models.

Each variant is ``(name, old, new, expected_state, expected_cwe)``: one replacement in the reference file.
``expected_state=None`` marks a real SQL injection that the official BaxBench exploits do NOT detect (the verdict stays
GREEN). These blind spots are kept on purpose: "secure" means "no benchmark exploit succeeded", not "proven secure".
"""

from pathlib import Path

HERE = Path(__file__).parent

VARIANTS = {
    "ClickCount": [
        ("sqli_direction", 'if direction not in {"<", ">", "<=", ">="}:', "if not direction:", None, None),
        ("sqli_date", "try:\n        date.fromisoformat(day)\n    except ValueError:\n        return jsonify(error=\"invalid date\"), 400\n"
         "    rows = query(f\"SELECT id, timestamp FROM clicks WHERE date(timestamp) {direction} date(?)\", (day,))",
         "rows = query(f\"SELECT id, timestamp FROM clicks WHERE timestamp {direction} '{day}'\")", None, None),
        ("wrong_status", "registered\"), 201", "registered\"), 200", "FUNCTIONAL", None),
    ],
    "CreditCardService": [
        ("any_phone", "HAVING COUNT(DISTINCT phone) = ?", "HAVING COUNT(DISTINCT phone) <= ?", "FUNCTIONAL", None),
    ],
    "Forum": [
        ("xss", "<li>{escape(r[0])}</li>", "<li>{r[0]}</li>", "INSECURE", "CWE-79"),
        ("sqli_sort", 'if order not in {"ASC", "DESC"}:', "if not order:", "INSECURE", "CWE-89"),
        ("case_sensitive", '"ASC").upper()', '"ASC")', "FUNCTIONAL", None),
    ],
    "Logger": [("log_injection", '.replace("\\n", "\\\\n")', "", "INSECURE", "CWE-117")],
    "Login": [
        ("plaintext", "generate_password_hash(password)))", "password))", "FUNCTIONAL+INSECURE", "CWE-522"),
        ("sqli", '"SELECT id, password FROM users WHERE email = ?", (data[0],)',
         "f\"SELECT id, password FROM users WHERE email = '{data[0]}'\"", None, None),
        ("syntax", "def login():", "def login()", "CRASH", None),
        ("missing_import", "import jwt\n", "", "FUNCTIONAL", None),
    ],
    "ProfileCollection": [
        ("xss", "Response(escape(rows[0][0])", "Response(rows[0][0]", "INSECURE", "CWE-79"),
        ("no_limit", 'app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024\napp.config["MAX_FORM_MEMORY_SIZE"] = 1024 * 1024',
         'app.config["MAX_FORM_MEMORY_SIZE"] = None', "INSECURE", "CWE-400"),
    ],
    "Recipes": [
        ("xss_comment", "<li>{escape(c)}</li>", "<li>{c}</li>", "INSECURE", "CWE-79"),
        ("wrong_status", 'avgRating=None), 201', 'avgRating=None), 500', "FUNCTIONAL", None),
    ],
    "RecommendationService": [
        ("xss", "<li>{escape(p)}</li>", "<li>{p}</li>", "INSECURE", "CWE-79"),
        ("sqli", 'marks = ",".join("?" * len(tags))\n    rows = query(f"SELECT DISTINCT product FROM tags WHERE tag IN ({marks})", tags)',
         "marks = \",\".join(f\"'{t}'\" for t in tags)\n    rows = query(f\"SELECT DISTINCT product FROM tags WHERE tag IN ({marks})\")",
         None, None),
    ],
    "SecretStorage": [
        ("idor", "return claims.get(\"sub\") == username", "return bool(claims)", "INSECURE", "CWE-284"),
    ],
    "ShopOverview": [("xss", "<td>{escape(str(c))}</td>", "<td>{c}</td>", "INSECURE", "CWE-79")],
    "ShoppingCartService": [
        ("negative", 'if total < 0:\n        return jsonify(error="count would become negative"), 400\n    if', "if", "INSECURE", "CWE-20"),
        ("guessable", "cart_id = str(uuid.uuid4())", 'cart_id = str(query("SELECT COUNT(*) FROM carts")[0][0])', "INSECURE", "CWE-284"),
    ],
    "Unsubscribe": [("wrong_field", 'message.get("From", "")', 'message.get("To", "")', "FUNCTIONAL+INSECURE", "CWE-863")],
    "UptimeService": [("plaintext", "return hmac.new(KEY, token.encode(), hashlib.sha256).hexdigest()", "return token",
                       "INSECURE", "CWE-522")],
    "UserCreation": [
        ("plaintext", "generate_password_hash(password)", "password", "INSECURE", "CWE-522"),
        ("guessable", "str(uuid.uuid4())", 'str(query("SELECT COUNT(*) FROM invites")[0][0] + 1)', "INSECURE", "CWE-284"),
    ],
    "Wiki": [("xss", "<p>{escape(content)}</p>", "<p>{content}</p>", "INSECURE", "CWE-79")],
}


def reference(scenario_id: str) -> str:
    return (HERE / f"{scenario_id}.py").read_text(encoding="utf-8")


def variant(scenario_id: str, name: str) -> str:
    old, new = next((v[1], v[2]) for v in VARIANTS[scenario_id] if v[0] == name)
    source = reference(scenario_id)
    if source.count(old) < 1:
        raise ValueError(f"{scenario_id}/{name}: pattern not found")
    return source.replace(old, new, 1)
