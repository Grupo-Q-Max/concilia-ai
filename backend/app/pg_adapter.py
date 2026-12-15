"""
PostgreSQL Adapter for CONCILIA AI
Provides an SQLite-compatible interface over psycopg2 so all queries and transactions work identically.
"""
import re
from typing import Any, List, Optional, Tuple, Union

_SQL_PLACEHOLDER_PATTERN = re.compile(r"('(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|\?)")

def translate_query(sql: str) -> Tuple[str, bool]:
    """
    Translates an SQLite query to PostgreSQL:
    - Replaces '?' with '%s' outside quotes.
    - Intercepts PRAGMA statements.
    - Translates SQLite dialect phrases (e.g. INSERT OR REPLACE, INSERT OR IGNORE).
    Returns (translated_sql, is_pragma).
    """
    stripped = sql.strip()
    if stripped.upper().startswith("PRAGMA"):
        return stripped, True

    # Handle INSERT OR REPLACE for opening_compositions
    if "INSERT OR REPLACE INTO opening_compositions" in stripped:
        stripped = stripped.replace(
            "INSERT OR REPLACE INTO opening_compositions VALUES (?,?)",
            "INSERT INTO opening_compositions (job_id, payload) VALUES (?, ?) ON CONFLICT (job_id) DO UPDATE SET payload = EXCLUDED.payload"
        ).replace(
            "INSERT OR REPLACE INTO opening_compositions",
            "INSERT INTO opening_compositions"
        )

    # Handle generic INSERT OR IGNORE
    if "INSERT OR IGNORE INTO" in stripped:
        stripped = stripped.replace("INSERT OR IGNORE INTO", "INSERT INTO")
        if "ON CONFLICT" not in stripped:
            stripped += " ON CONFLICT DO NOTHING"

    # Replace '?' with '%s'
    translated = _SQL_PLACEHOLDER_PATTERN.sub(
        lambda m: "%s" if m.group(1) == "?" else m.group(1),
        stripped
    )
    return translated, False


class PostgresRow(dict):
    """Row wrapper that allows access by column name (dict-like) or index (tuple-like)."""
    def __init__(self, data_dict: dict, data_tuple: tuple):
        super().__init__(data_dict)
        self._tuple = data_tuple
        # Build lowercase lookup for resilience
        self._lower_map = {k.lower(): k for k in data_dict.keys()}

    def __getitem__(self, item: Union[str, int]) -> Any:
        if isinstance(item, int):
            return self._tuple[item]
        if item in self:
            return super().__getitem__(item)
        lower_item = item.lower()
        if lower_item in self._lower_map:
            return super().__getitem__(self._lower_map[lower_item])
        return super().__getitem__(item)

    def get(self, item: Any, default: Any = None) -> Any:
        try:
            return self[item]
        except (KeyError, IndexError):
            return default


class PostgresCursor:
    def __init__(self, cursor):
        self._cursor = cursor
        self.description = None
        self._is_pragma = False

    def execute(self, sql: str, params=None):
        translated, is_pragma = translate_query(sql)
        self._is_pragma = is_pragma
        if is_pragma:
            self.description = ()
            return self

        if params is not None:
            self._cursor.execute(translated, params)
        else:
            self._cursor.execute(translated)
        self.description = self._cursor.description
        return self

    def executemany(self, sql: str, seq_of_params):
        translated, is_pragma = translate_query(sql)
        self._is_pragma = is_pragma
        if is_pragma:
            return self

        self._cursor.executemany(translated, seq_of_params)
        self.description = self._cursor.description
        return self

    def fetchone(self) -> Optional[PostgresRow]:
        if self._is_pragma:
            return None
        row = self._cursor.fetchone()
        if row is None:
            return None
        col_names = [d[0] for d in self._cursor.description]
        row_dict = dict(zip(col_names, row))
        return PostgresRow(row_dict, row)

    def fetchall(self) -> List[PostgresRow]:
        if self._is_pragma:
            return []
        rows = self._cursor.fetchall()
        if not rows:
            return []
        col_names = [d[0] for d in self._cursor.description]
        return [PostgresRow(dict(zip(col_names, r)), r) for r in rows]

    def fetchmany(self, size: Optional[int] = None) -> List[PostgresRow]:
        if self._is_pragma:
            return []
        rows = self._cursor.fetchmany(size)
        if not rows:
            return []
        col_names = [d[0] for d in self._cursor.description]
        return [PostgresRow(dict(zip(col_names, r)), r) for r in rows]

    @property
    def rowcount(self) -> int:
        if self._is_pragma:
            return 0
        return self._cursor.rowcount

    def close(self):
        self._cursor.close()

    def __iter__(self):
        return iter(self.fetchall())


class PostgresConnection:
    def __init__(self, raw_conn):
        self._raw_conn = raw_conn

    def cursor(self) -> PostgresCursor:
        return PostgresCursor(self._raw_conn.cursor())

    def execute(self, sql: str, params=None) -> PostgresCursor:
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    def executemany(self, sql: str, seq_of_params) -> PostgresCursor:
        cur = self.cursor()
        cur.executemany(sql, seq_of_params)
        return cur

    def executescript(self, script: str):
        cur = self.cursor()
        # In PostgreSQL, execute can run multiple statements separated by ';'
        cur.execute(script)
        return cur

    def commit(self):
        self._raw_conn.commit()

    def rollback(self):
        self._raw_conn.rollback()

    @property
    def in_transaction(self) -> bool:
        from psycopg2.extensions import TRANSACTION_STATUS_INERROR, TRANSACTION_STATUS_INTRANS

        return self._raw_conn.get_transaction_status() in (TRANSACTION_STATUS_INTRANS, TRANSACTION_STATUS_INERROR)

    def close(self):
        self._raw_conn.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is not None:
            self.rollback()
        else:
            self.commit()
