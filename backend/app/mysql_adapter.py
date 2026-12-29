"""
MySQL Adapter for CONCILIA AI
Provides an SQLite-compatible interface over PyMySQL so all queries and transactions work identically.
"""
import re
from typing import Any, List, Optional, Tuple, Union

_SQL_PLACEHOLDER_PATTERN = re.compile(r"('(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|\?)")

def translate_query_mysql(sql: str) -> Tuple[str, bool]:
    """
    Translates an SQLite query to MySQL:
    - Replaces '?' with '%s' outside quotes.
    - Intercepts PRAGMA statements.
    - Translates SQLite dialect phrases (INSERT OR REPLACE -> REPLACE INTO, INSERT OR IGNORE -> INSERT IGNORE).
    Returns (translated_sql, is_pragma).
    """
    stripped = sql.strip()
    if stripped.upper().startswith("PRAGMA"):
        return stripped, True

    # Handle SQLite BEGIN IMMEDIATE -> MySQL START TRANSACTION
    if stripped.upper() in ("BEGIN IMMEDIATE", "BEGIN EXCLUSIVE", "BEGIN DEFERRED"):
        return "START TRANSACTION", False

    # Handle SQLite CAST(... AS REAL) -> MySQL CAST(... AS DECIMAL(18,2))
    if "REAL" in stripped.upper():
        stripped = re.sub(r"\bAS\s+REAL\b", "AS DECIMAL(18,2)", stripped, flags=re.IGNORECASE)

    # Handle INSERT OR REPLACE
    if "INSERT OR REPLACE INTO" in stripped:
        stripped = stripped.replace("INSERT OR REPLACE INTO", "REPLACE INTO")

    # Handle INSERT OR IGNORE
    if "INSERT OR IGNORE INTO" in stripped:
        stripped = stripped.replace("INSERT OR IGNORE INTO", "INSERT IGNORE INTO")

    # Replace '?' with '%s'
    translated = _SQL_PLACEHOLDER_PATTERN.sub(
        lambda m: "%s" if m.group(1) == "?" else m.group(1),
        stripped
    )
    return translated, False


class MySQLRow(dict):
    """Row wrapper that allows access by column name (dict-like) or index (tuple-like)."""
    def __init__(self, data_dict: dict, data_tuple: tuple):
        super().__init__(data_dict)
        self._tuple = data_tuple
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


class MySQLCursor:
    def __init__(self, cursor):
        self._cursor = cursor
        self.description = None
        self._is_pragma = False

    def execute(self, sql: str, params=None):
        translated, is_pragma = translate_query_mysql(sql)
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
        translated, is_pragma = translate_query_mysql(sql)
        self._is_pragma = is_pragma
        if is_pragma:
            return self

        self._cursor.executemany(translated, seq_of_params)
        self.description = self._cursor.description
        return self

    def fetchone(self) -> Optional[MySQLRow]:
        if self._is_pragma:
            return None
        row = self._cursor.fetchone()
        if row is None:
            return None
        col_names = [d[0] for d in self._cursor.description]
        row_dict = dict(zip(col_names, row))
        return MySQLRow(row_dict, row)

    def fetchall(self) -> List[MySQLRow]:
        if self._is_pragma:
            return []
        rows = self._cursor.fetchall()
        if not rows:
            return []
        col_names = [d[0] for d in self._cursor.description]
        return [MySQLRow(dict(zip(col_names, r)), r) for r in rows]

    def fetchmany(self, size: Optional[int] = None) -> List[MySQLRow]:
        if self._is_pragma:
            return []
        rows = self._cursor.fetchmany(size)
        if not rows:
            return []
        col_names = [d[0] for d in self._cursor.description]
        return [MySQLRow(dict(zip(col_names, r)), r) for r in rows]

    @property
    def rowcount(self) -> int:
        if self._is_pragma:
            return 0
        return self._cursor.rowcount

    def close(self):
        self._cursor.close()

    def __iter__(self):
        return iter(self.fetchall())


import queue
import threading

class MySQLPool:
    """Thread-safe connection pool for MySQL."""
    def __init__(self, connect_fn, max_size: int = 10):
        self._connect_fn = connect_fn
        self._max_size = max_size
        self._pool = queue.Queue(maxsize=max_size)

    def get(self):
        while True:
            try:
                conn = self._pool.get_nowait()
                try:
                    conn.ping(reconnect=False)
                    return conn
                except Exception:
                    try:
                        conn.close()
                    except Exception:
                        pass
            except queue.Empty:
                return self._connect_fn()

    def put(self, conn):
        if not getattr(conn, "open", True):
            return
        try:
            # A read left inside BEGIN keeps its InnoDB snapshot. Without this, the next
            # request on this connection would see balances from before later approvals.
            conn.rollback()
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            return
        try:
            self._pool.put_nowait(conn)
        except queue.Full:
            try:
                conn.close()
            except Exception:
                pass


class MySQLConnection:
    def __init__(self, raw_conn, pool: Optional[MySQLPool] = None):
        self._raw_conn = raw_conn
        self._pool = pool
        self._closed = False

    def cursor(self) -> MySQLCursor:
        return MySQLCursor(self._raw_conn.cursor())

    def execute(self, sql: str, params=None) -> MySQLCursor:
        cur = self.cursor()
        cur.execute(sql, params)
        return cur

    def executemany(self, sql: str, seq_of_params) -> MySQLCursor:
        cur = self.cursor()
        cur.executemany(sql, seq_of_params)
        return cur

    def commit(self):
        self._raw_conn.commit()

    def rollback(self):
        self._raw_conn.rollback()

    @property
    def in_transaction(self) -> bool:
        from pymysql.constants.SERVER_STATUS import SERVER_STATUS_IN_TRANS

        return bool(self._raw_conn.server_status & SERVER_STATUS_IN_TRANS)

    def close(self):
        if self._closed:
            return
        self._closed = True
        if self._pool is not None:
            self._pool.put(self._raw_conn)
        else:
            self._raw_conn.close()

    def __enter__(self):
        if not self.in_transaction:
            self._raw_conn.begin()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if exc_type is not None:
            self.rollback()
        else:
            self.commit()
