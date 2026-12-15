"""
Pip's memory: who Pip knows, and the facts each person asked Pip to remember.

Everything is kept in one SQLite file on this computer. Chats are not saved.
"""

import re
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id         INTEGER PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS facts (
    id         INTEGER PRIMARY KEY,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    text       TEXT NOT NULL COLLATE NOCASE,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, text)
);
"""

# Polite words that may come before a command, like "Pip, can you please ..."
POLITE_START = r"^(?:(?:hi|hey|hello|pip|please|(?:can|could|will|would) you)[\s,]+)*"

# Matches "Remember that ...", "Please remember that ...", "Pip, can you remember
# that ...". It must start the message, so "Do you remember that ..." is not a
# match, and neither is "Remember that time we ...".
REMEMBER_PATTERN = re.compile(
    POLITE_START + r"remember that\s+(?!(?:time|day)\b)(.+)$",
    re.IGNORECASE | re.DOTALL,
)

# Matches "Update this information for me", "Change my facts", and also
# "Update my ..." (for example "Update my grandson's name").
UPDATE_PATTERN = re.compile(
    POLITE_START
    + r"(?:(?:i (?:want|need|would like)|i'd like) to\s+)?"
    r"(?:update my\b"
    r"|(?:update|change|correct|fix)\s+(?:(?:this|that|the|my|some|saved)\s+)*"
    r"(?:info|information|facts?|details?)\b)",
    re.IGNORECASE,
)


def fact_to_remember(message: str) -> str | None:
    """Return the fact in a "remember that ..." message, or None if it isn't one."""
    match = REMEMBER_PATTERN.match(message.strip())
    if not match:
        return None
    return match.group(1).strip().rstrip(".!?").strip() or None


def wants_update(message: str) -> bool:
    """True if the message asks to change saved information."""
    return UPDATE_PATTERN.match(message.strip().replace("’", "'")) is not None


class Memory:
    """Reads and writes the people and facts in the database."""

    def __init__(self, path: str):
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    def users(self) -> list[tuple[int, str]]:
        """Everyone Pip knows, as (id, name), in alphabetical order."""
        return self.db.execute("SELECT id, name FROM users ORDER BY name").fetchall()

    def add_user(self, name: str) -> int | None:
        """Save a new person and return their id, or None if the name is taken."""
        try:
            with self.db:
                return self.db.execute(
                    "INSERT INTO users (name) VALUES (?)", (name,)
                ).lastrowid
        except sqlite3.IntegrityError:
            return None

    def facts(self, user_id: int) -> list[str]:
        """The facts saved for one person, oldest first."""
        rows = self.db.execute(
            "SELECT text FROM facts WHERE user_id = ? ORDER BY id", (user_id,)
        )
        return [text for (text,) in rows]

    def add_fact(self, user_id: int, text: str):
        """Save a fact. Saving the same fact twice keeps only one copy."""
        with self.db:
            self.db.execute(
                "INSERT INTO facts (user_id, text) VALUES (?, ?) "
                "ON CONFLICT (user_id, text) DO NOTHING",
                (user_id, text),
            )

    def update_fact(self, user_id: int, old_text: str, new_text: str):
        """Replace one fact. If the new text is already saved, keep one copy."""
        with self.db:
            self.db.execute(
                "UPDATE OR REPLACE facts SET text = ? WHERE user_id = ? AND text = ?",
                (new_text, user_id, old_text),
            )
