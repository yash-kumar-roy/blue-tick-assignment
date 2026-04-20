"""URL shortener service.

Endpoints:
  POST /shorten  {"url": "https://example.com/..."} -> {"short_url": "..."}
  GET  /<code>                                       -> 301 redirect to long URL
  GET  /api/stats/<code>                             -> {"long_url": "...", "hits": N}
  GET  /health                                       -> {"status": "ok"}

Run:
  pip install flask
  python shortener.py
"""
import hashlib
import sqlite3
import string
import threading
from flask import Flask, request, jsonify, redirect, abort

# --- Config ---
DB_PATH = "urls.db"
BASE_URL = "http://localhost:5000"   # Change when deploying
MIN_CODE_LEN = 7                     # 62^7 ≈ 3.5 trillion combos
MAX_CODE_LEN = 12                    # Safety ceiling if hashes keep colliding
ALPHABET = string.ascii_letters + string.digits  # base62: a-z, A-Z, 0-9

app = Flask(__name__)
_db_lock = threading.Lock()          # SQLite write serialization


# --- Database ---

def get_db():
    """One connection per thread. check_same_thread=False since we guard writes."""
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")   # better concurrent reads
    conn.execute("PRAGMA synchronous=NORMAL") # faster writes, still crash-safe
    return conn


def init_db():
    conn = get_db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS urls (
            short_code TEXT PRIMARY KEY,
            long_url   TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            hits       INTEGER DEFAULT 0
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_long_url ON urls(long_url);
    """)
    conn.commit()
    conn.close()


# --- Short code generation ---

def _base62_encode(num):
    """Convert an integer to a base62 string."""
    if num == 0:
        return ALPHABET[0]
    chars = []
    base = len(ALPHABET)
    while num > 0:
        chars.append(ALPHABET[num % base])
        num //= base
    return "".join(reversed(chars))


def _hash_to_code(long_url, length):
    """Deterministic base62 code of given length from a SHA-256 hash."""
    digest = hashlib.sha256(long_url.encode("utf-8")).digest()
    # Use first 8 bytes as a 64-bit int — plenty of entropy for 1M URLs
    num = int.from_bytes(digest[:8], "big")
    encoded = _base62_encode(num)
    # Pad with leading 'a' if the number encoded shorter than requested
    return encoded[:length].rjust(length, ALPHABET[0])


def generate_short_code(long_url, conn):
    """Produce a short code for long_url. Idempotent: same URL → same code.

    Collision strategy: start at MIN_CODE_LEN. If the code is already taken
    by a *different* URL, extend length by 1 and try again, up to MAX_CODE_LEN.
    With SHA-256 + base62, collisions at 7 chars are astronomically unlikely
    for 1M URLs, but the extension logic makes the service robust either way.
    """
    for length in range(MIN_CODE_LEN, MAX_CODE_LEN + 1):
        code = _hash_to_code(long_url, length)
        row = conn.execute(
            "SELECT long_url FROM urls WHERE short_code = ?", (code,)
        ).fetchone()
        if row is None:
            return code              # free — use it
        if row["long_url"] == long_url:
            return code              # same URL already shortened — idempotent
        # else: collision with a different URL, try a longer code
    raise RuntimeError(f"Could not generate unique short code for {long_url!r}")


# --- URL validation ---

def is_valid_url(url):
    """Basic sanity check — must start with http:// or https:// and be reasonable length."""
    if not isinstance(url, str):
        return False
    url = url.strip()
    if len(url) < 10 or len(url) > 2048:
        return False
    return url.startswith(("http://", "https://"))


# --- Routes ---

@app.route("/shorten", methods=["POST"])
def shorten():
    data = request.get_json(silent=True) or {}
    long_url = (data.get("url") or "").strip()

    if not is_valid_url(long_url):
        return jsonify({"error": "Invalid URL. Must be http(s) and under 2048 chars."}), 400

    with _db_lock:
        conn = get_db()
        try:
            # Check if this URL was already shortened — idempotent short-circuit
            row = conn.execute(
                "SELECT short_code FROM urls WHERE long_url = ?", (long_url,)
            ).fetchone()
            if row:
                code = row["short_code"]
            else:
                code = generate_short_code(long_url, conn)
                conn.execute(
                    "INSERT INTO urls (short_code, long_url) VALUES (?, ?)",
                    (code, long_url),
                )
                conn.commit()
        finally:
            conn.close()

    return jsonify({
        "short_url": f"{BASE_URL}/{code}",
        "short_code": code,
        "long_url": long_url,
    }), 201


@app.route("/<code>", methods=["GET"])
def redirect_to_long(code):
    # Reject obvious non-codes early — keeps /health, /shorten, etc. clean
    if not code or len(code) > MAX_CODE_LEN or not all(c in ALPHABET for c in code):
        abort(404)

    conn = get_db()
    try:
        row = conn.execute(
            "SELECT long_url FROM urls WHERE short_code = ?", (code,)
        ).fetchone()
        if row is None:
            abort(404)
        # Fire-and-forget hit counter. Not in the critical path — uses a
        # separate execute + commit so redirect latency isn't affected much.
        conn.execute(
            "UPDATE urls SET hits = hits + 1 WHERE short_code = ?", (code,)
        )
        conn.commit()
    finally:
        conn.close()

    return redirect(row["long_url"], code=301)


@app.route("/api/stats/<code>", methods=["GET"])
def stats(code):
    conn = get_db()
    try:
        row = conn.execute(
            "SELECT long_url, hits, created_at FROM urls WHERE short_code = ?",
            (code,),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return jsonify({"error": "Not found"}), 404
    return jsonify({
        "short_code": code,
        "long_url": row["long_url"],
        "hits": row["hits"],
        "created_at": row["created_at"],
    })


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


# --- Entry point ---

if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=5000, debug=False)