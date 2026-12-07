import { authFetch } from "@/lib/api";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "/api";

export type PayrollAssignment = Record<string, string>;
export type PayrollAccounts = Record<string, { debit?: string; credit?: string }>;

export type PayrollSummaryRow = {
  id: string;
  kind: "Provento" | "Desconto" | "Informativo";
  event_code: string;
  event: string;
  department: string;
  amount: string;
};

type PayrollTotals = { earnings: string; deductions: string; informational: string; net: string };

export type PayrollReport = {
  employee_count: number;
  movement_count: number;
  pending: { id: string; name: string; registration: string; movements: number; reason: string }[];
  departments: string[];
  summary: PayrollSummaryRow[];
  informational: PayrollSummaryRow[];
  department_totals: (PayrollTotals & { department: string })[];
  totals: PayrollTotals;
};

export async function payrollRequest(
  action: "preview" | "export",
  movements: File,
  roster: File,
  assignments: PayrollAssignment,
  accounts?: PayrollAccounts,
) {
  const form = new FormData();
  form.append("movements", movements);
  form.append("roster", roster);
  form.append("assignments", JSON.stringify(assignments));
  if (accounts) form.append("accounts", JSON.stringify(accounts));
  const response = await authFetch(`${API_BASE}/payroll/${action}`, { method: "POST", body: form });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : "Não foi possível processar a folha.");
  }
  return response;
}
