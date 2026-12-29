from unittest import TestCase

from app.mysql_adapter import MySQLConnection, MySQLPool


class FakeServer:
    """Only the behavior that matters here: a transaction reads the snapshot it started with."""

    def __init__(self):
        self.status = "EM_ABERTO"


class FakeConnection:
    def __init__(self, server, rollback_error=None):
        self.server = server
        self.rollback_error = rollback_error
        self.snapshot = None
        self.open = True

    def ping(self, reconnect=False):
        pass

    def begin(self):
        self.snapshot = self.server.status

    def read(self):
        return self.snapshot or self.server.status

    def rollback(self):
        if self.rollback_error:
            raise self.rollback_error
        self.snapshot = None

    def close(self):
        self.open = False


class MySQLPoolTests(TestCase):
    def test_reused_connection_does_not_bring_back_a_reconciled_invoice(self):
        server = FakeServer()
        pool = MySQLPool(lambda: FakeConnection(server))
        raw = pool.get()
        reader = MySQLConnection(raw, pool=pool)
        raw.begin()
        self.assertEqual(raw.read(), "EM_ABERTO")
        reader.close()

        server.status = "CONCILIADO"

        reused = pool.get()
        self.assertIs(reused, raw)
        self.assertEqual(reused.read(), "CONCILIADO")

    def test_connection_that_cannot_be_reset_is_discarded(self):
        server = FakeServer()
        pool = MySQLPool(lambda: FakeConnection(server))
        broken = FakeConnection(server, rollback_error=OSError("connection lost"))
        pool.put(broken)
        self.assertFalse(broken.open)
        self.assertIsNot(pool.get(), broken)
