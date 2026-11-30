"""
Tests for PostgreSQL adapter query translation and row access
"""
import unittest
from app.pg_adapter import translate_query, PostgresRow

class TestPostgresAdapter(unittest.TestCase):
    def test_translate_query_placeholders(self):
        sql = "SELECT * FROM jobs WHERE user_id = ? AND status = ?"
        translated, is_pragma = translate_query(sql)
        self.assertFalse(is_pragma)
        self.assertEqual(translated, "SELECT * FROM jobs WHERE user_id = %s AND status = %s")

    def test_translate_query_ignores_question_mark_in_string(self):
        sql = "SELECT * FROM jobs WHERE history = 'O que e isso?' AND id = ?"
        translated, is_pragma = translate_query(sql)
        self.assertFalse(is_pragma)
        self.assertEqual(translated, "SELECT * FROM jobs WHERE history = 'O que e isso?' AND id = %s")

    def test_translate_query_pragma(self):
        sql = "PRAGMA foreign_keys = ON"
        translated, is_pragma = translate_query(sql)
        self.assertTrue(is_pragma)

    def test_translate_insert_or_replace(self):
        sql = "INSERT OR REPLACE INTO opening_compositions VALUES (?,?)"
        translated, is_pragma = translate_query(sql)
        self.assertFalse(is_pragma)
        self.assertIn("ON CONFLICT (job_id) DO UPDATE", translated)
        self.assertIn("%s, %s", translated)

    def test_postgres_row_dict_and_index_access(self):
        row_dict = {"id": "job_123", "filename": "razao.xlsx", "amount": 1500.50}
        row_tuple = ("job_123", "razao.xlsx", 1500.50)
        row = PostgresRow(row_dict, row_tuple)

        # Key access
        self.assertEqual(row["id"], "job_123")
        self.assertEqual(row["filename"], "razao.xlsx")
        self.assertEqual(row["amount"], 1500.50)

        # Case-insensitive key access
        self.assertEqual(row["ID"], "job_123")
        self.assertEqual(row["FileName"], "razao.xlsx")

        # Index access (tuple-like)
        self.assertEqual(row[0], "job_123")
        self.assertEqual(row[1], "razao.xlsx")
        self.assertEqual(row[2], 1500.50)

        # Dict methods
        self.assertEqual(row.get("id"), "job_123")
        self.assertEqual(row.get("nonexistent", "default"), "default")
        self.assertEqual(list(row.keys()), ["id", "filename", "amount"])

if __name__ == "__main__":
    unittest.main()
