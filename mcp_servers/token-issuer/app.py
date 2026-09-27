import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path

from flask import Flask, jsonify, request


SCHEMA_PATH = Path(__file__).with_name("schema.sql")
DEFAULT_DB_PATH = Path(__file__).with_name("data") / "authorization.db"
JENKINS_TOOLS = (
    "getCurrentUser",
    "getJobsInFolder",
    "getFolders",
    "getLastBuildMetadata",
    "getConsoleText",
    "getJobConfig",
)
FOLDER_PATTERN = re.compile(r"APP-\d{2,}")

app = Flask(__name__)
app.config["DATABASE"] = os.environ.get("AUTH_DB_PATH", str(DEFAULT_DB_PATH))
app.config["TOKEN_ISSUER_ADMIN_TOKEN"] = os.environ.get(
    "TOKEN_ISSUER_ADMIN_TOKEN", ""
)


def get_db():
    connection = sqlite3.connect(app.config["DATABASE"])
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database():
    Path(app.config["DATABASE"]).parent.mkdir(parents=True, exist_ok=True)
    with get_db() as connection:
        connection.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        connection.executemany(
            "INSERT OR IGNORE INTO tools (tool_name) VALUES (?)",
            ((tool_name,) for tool_name in JENKINS_TOOLS),
        )


def admin_required(handler):
    @wraps(handler)
    def wrapped(*args, **kwargs):
        configured_token = app.config["TOKEN_ISSUER_ADMIN_TOKEN"]
        supplied_token = request.headers.get("Authorization", "")
        if supplied_token.startswith("Bearer "):
            supplied_token = supplied_token[7:]
        else:
            supplied_token = ""

        if not configured_token:
            return jsonify(error="Token issuer administration is not configured"), 503
        if not hmac.compare_digest(supplied_token, configured_token):
            return jsonify(error="Unauthorized"), 401
        return handler(*args, **kwargs)

    return wrapped


def _string_list(payload, key):
    value = payload.get(key)
    if not isinstance(value, list) or not value:
        raise ValueError(f"{key} must be a non-empty array")
    if any(not isinstance(item, str) or not item.strip() for item in value):
        raise ValueError(f"{key} must contain non-empty strings")
    if len(set(value)) != len(value):
        raise ValueError(f"{key} must not contain duplicates")
    return value


def create_policy(folders, tools, policy_name=None):
    if not folders or not tools:
        raise ValueError("folders and tools must both be non-empty")
    if any(FOLDER_PATTERN.fullmatch(folder) is None for folder in folders):
        raise ValueError("folder IDs must use the APP-NN format, such as APP-01")
    if policy_name is not None and (
        not isinstance(policy_name, str) or not policy_name.strip()
    ):
        raise ValueError("policy_name must be a non-empty string")

    policy_name = (policy_name or f"jenkins-policy-{uuid.uuid4().hex[:12]}").strip()
    with get_db() as connection:
        available_tools = {
            row[0]
            for row in connection.execute(
                "SELECT tool_name FROM tools WHERE tool_name IN ({})".format(
                    ",".join("?" for _ in tools)
                ),
                tools,
            )
        }
        unknown_tools = sorted(set(tools) - available_tools)
        if unknown_tools:
            raise ValueError(f"unknown tools: {', '.join(unknown_tools)}")

        cursor = connection.execute(
            "INSERT INTO policies (policy_name) VALUES (?)", (policy_name,)
        )
        policy_id = cursor.lastrowid
        connection.executemany(
            "INSERT OR IGNORE INTO folders (folder_id) VALUES (?)",
            ((folder,) for folder in folders),
        )
        connection.executemany(
            "INSERT INTO policy_tool_assignments (policy_id, tool_id) "
            "SELECT ?, tool_id FROM tools WHERE tool_name = ?",
            ((policy_id, tool) for tool in tools),
        )
        connection.executemany(
            "INSERT INTO policy_folder_assignments (policy_id, folder_id) "
            "VALUES (?, ?)",
            ((policy_id, folder) for folder in folders),
        )
    return {"policy_id": policy_id, "policy_name": policy_name}


def create_token(policy_id, expires_in_days=None):
    if not isinstance(policy_id, int) or isinstance(policy_id, bool):
        raise ValueError("policy_id must be an integer")
    if expires_in_days is not None and (
        not isinstance(expires_in_days, int)
        or isinstance(expires_in_days, bool)
        or expires_in_days < 1
        or expires_in_days > 365
    ):
        raise ValueError("expires_in_days must be an integer from 1 to 365")

    raw_token = secrets.token_urlsafe(32)
    token_id = uuid.uuid4().hex
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    expires_at = None
    if expires_in_days is not None:
        expires_at = (
            datetime.now(timezone.utc) + timedelta(days=expires_in_days)
        ).isoformat(timespec="seconds")

    with get_db() as connection:
        policy = connection.execute(
            "SELECT policy_id FROM policies WHERE policy_id = ?", (policy_id,)
        ).fetchone()
        if policy is None:
            raise LookupError("policy not found")
        connection.execute(
            "INSERT INTO tokens (token_id, policy_id, token_hash, expires_at) "
            "VALUES (?, ?, ?, ?)",
            (token_id, policy_id, token_hash, expires_at),
        )
    return {
        "token_id": token_id,
        "token": raw_token,
        "policy_id": policy_id,
        "expires_at": expires_at,
    }


def get_policy(raw_token):
    if not raw_token:
        return None
    token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with get_db() as connection:
        token = connection.execute(
            "SELECT t.token_id, t.policy_id, t.expires_at, p.policy_name "
            "FROM tokens t JOIN policies p ON p.policy_id = t.policy_id "
            "WHERE t.token_hash = ? AND t.revoked_at IS NULL "
            "AND (t.expires_at IS NULL OR t.expires_at > ?)",
            (token_hash, now),
        ).fetchone()
        if token is None:
            return None

        tools = [
            row[0]
            for row in connection.execute(
                "SELECT t.tool_name FROM tools t "
                "JOIN policy_tool_assignments a ON a.tool_id = t.tool_id "
                "WHERE a.policy_id = ? ORDER BY t.tool_name",
                (token["policy_id"],),
            )
        ]
        folders = [
            row[0]
            for row in connection.execute(
                "SELECT folder_id FROM policy_folder_assignments "
                "WHERE policy_id = ? ORDER BY folder_id",
                (token["policy_id"],),
            )
        ]

    return {
        "token_id": token["token_id"],
        "policy_id": token["policy_id"],
        "policy_name": token["policy_name"],
        "folders": folders,
        "tools": tools,
        "expires_at": token["expires_at"],
    }


@app.get("/healthz")
def health_check():
    return jsonify(status="ok")


@app.post("/v1/policies")
@admin_required
def create_policy_endpoint():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="JSON object required"), 400
    try:
        folders = _string_list(payload, "folders")
        tools = _string_list(payload, "tools")
        policy = create_policy(folders, tools, payload.get("policy_name"))
    except ValueError as error:
        return jsonify(error=str(error)), 400
    except sqlite3.IntegrityError:
        return jsonify(error="policy_name already exists"), 409
    return jsonify(policy), 201


@app.post("/v1/tokens")
@admin_required
def create_token_endpoint():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="JSON object required"), 400
    try:
        token = create_token(payload.get("policy_id"), payload.get("expires_in_days"))
    except ValueError as error:
        return jsonify(error=str(error)), 400
    except LookupError as error:
        return jsonify(error=str(error)), 404
    return jsonify(token), 201


@app.get("/v1/policy")
def get_policy_endpoint():
    authorization = request.headers.get("Authorization", "")
    if not authorization.startswith("Bearer "):
        return jsonify(error="Bearer token required"), 401
    policy = get_policy(authorization[7:])
    if policy is None:
        return jsonify(error="Invalid, expired, or revoked token"), 401
    return jsonify(policy)


initialize_database()