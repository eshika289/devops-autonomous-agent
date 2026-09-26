PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS policies (
    policy_id INTEGER PRIMARY KEY,
    policy_name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS tools (
    tool_id INTEGER PRIMARY KEY,
    tool_name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS folders (
    folder_id TEXT PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS tokens (
    token_id TEXT PRIMARY KEY,
    policy_id INTEGER NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at TEXT,
    revoked_at TEXT,
    FOREIGN KEY (policy_id) REFERENCES policies (policy_id)
);

CREATE INDEX IF NOT EXISTS idx_tokens_policy_id ON tokens (policy_id);

CREATE TABLE IF NOT EXISTS policy_tool_assignments (
    policy_id INTEGER NOT NULL,
    tool_id INTEGER NOT NULL,
    PRIMARY KEY (policy_id, tool_id),
    FOREIGN KEY (policy_id) REFERENCES policies (policy_id) ON DELETE CASCADE,
    FOREIGN KEY (tool_id) REFERENCES tools (tool_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS policy_folder_assignments (
    policy_id INTEGER NOT NULL,
    folder_id TEXT NOT NULL,
    PRIMARY KEY (policy_id, folder_id),
    FOREIGN KEY (policy_id) REFERENCES policies (policy_id) ON DELETE CASCADE,
    FOREIGN KEY (folder_id) REFERENCES folders (folder_id) ON DELETE CASCADE
);