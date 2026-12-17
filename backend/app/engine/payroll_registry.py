"""Company and competence scope for confirmed payroll departments and reviews."""

import re
from datetime import date

from app.database import database_engine, get_connection
from app.retention import format_expiration, utc_now


def company_cnpj(value):
    if not re.fullmatch(r"[0-9./\s-]+", value or ""):
        return None
    digits = re.sub(r"[^0-9]", "", value)
    return digits if len(digits) == 14 and len(set(digits)) > 1 else None


def valid_competence(value):
    if not re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", value or ""):
        return False
    try:
        date.fromisoformat(f"{value}-01")
    except ValueError:
        return False
    return True


def saved_departments(user_id, cnpj, competence):
    conn = get_connection()
    try:
        rows = conn.execute("""
            SELECT employee_key, department FROM payroll_department_assignments
            WHERE user_id = ? AND cnpj = ? AND competence <= ?
            ORDER BY competence DESC
        """, (user_id, cnpj, competence))
        departments = {}
        for row in rows:
            departments.setdefault(row["employee_key"], row["department"])
        return departments
    finally:
        conn.close()


def save_departments(user_id, cnpj, competence, assignments):
    query = """
        INSERT INTO payroll_department_assignments (user_id, cnpj, employee_key, competence, department)
        VALUES (?, ?, ?, ?, ?)
    """
    if database_engine() == "mysql":
        query += " ON DUPLICATE KEY UPDATE department = VALUES(department)"
    else:
        query += " ON CONFLICT (user_id, cnpj, employee_key, competence) DO UPDATE SET department = excluded.department"
    conn = get_connection()
    try:
        conn.execute("BEGIN")
        conn.executemany(query, [(user_id, cnpj, key, competence, department) for key, department in assignments.items()])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def record_payroll_review(user_id, cnpj, competence, report_type, report):
    query = """
        INSERT INTO payroll_closing_reviews
        (user_id, cnpj, competence, report_type, employee_count, pending_count, reviewed_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """
    if database_engine() == "mysql":
        query += """
            ON DUPLICATE KEY UPDATE employee_count = VALUES(employee_count),
            pending_count = VALUES(pending_count), reviewed_at = VALUES(reviewed_at)
        """
    else:
        query += """
            ON CONFLICT (user_id, cnpj, competence, report_type) DO UPDATE SET
            employee_count = excluded.employee_count, pending_count = excluded.pending_count,
            reviewed_at = excluded.reviewed_at
        """
    conn = get_connection()
    try:
        conn.execute(query, (user_id, cnpj, competence, report_type, report["employee_count"],
                             len(report["pending"]), format_expiration(utc_now())))
        conn.commit()
    finally:
        conn.close()
