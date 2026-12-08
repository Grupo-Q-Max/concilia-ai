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

export type PayrollReportType = "movements" | "vacation" | "thirteenth" | "employer_charges";

type DepartmentReview = {
  employee_count: number;
  pending: { id: string; name: string; registration: string; movements: number; reason: string }[];
  departments: string[];
};

export type PayrollMovementReport = DepartmentReview & {
  movement_count: number;
  summary: PayrollSummaryRow[];
  informational: PayrollSummaryRow[];
  department_totals: (PayrollTotals & { department: string })[];
  totals: PayrollTotals;
};

type DepartmentLine = { item: string; amounts: string[] };

export type PayrollDepartmentReport = DepartmentReview & {
  columns: string[];
  has_items: boolean;
  department_rows: { department: string; rows: DepartmentLine[] }[];
  total_rows: DepartmentLine[];
};

export type PayrollReport = PayrollMovementReport | PayrollDepartmentReport;

export async function payrollRequest(
  reportType: PayrollReportType,
  action: "preview" | "export",
  movements: File,
  roster: File,
  assignments: PayrollAssignment,
  { accounts, signal }: { accounts?: PayrollAccounts; signal?: AbortSignal } = {},
) {
  const form = new FormData();
  form.append("movements", movements);
  form.append("roster", roster);
  form.append("assignments", JSON.stringify(assignments));
  form.append("report_type", reportType);
  if (accounts) form.append("accounts", JSON.stringify(accounts));
  const response = await authFetch(`${API_BASE}/payroll/${action}`, { method: "POST", body: form, signal });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : "Não foi possível processar a folha.");
  }
  return response;
}
