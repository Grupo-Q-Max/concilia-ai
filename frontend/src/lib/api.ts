/**
 * CONCILIA AI - Frontend API Service Client
 */

// Uses relative path if in browser, otherwise fallback to localhost
const API_BASE = process.env.NEXT_PUBLIC_API_URL || "/api";

export type ScanCell = { text: string; x0: number; x1: number; confidence?: number | null };
export type ScanPage = { label: string; scanned: boolean; rows: ScanCell[][] };
export type ReviewedDocument = { fingerprint: string; pages: ScanPage[] };
export type ScanBalanceCheck = { reported: string | null; calculated: string; difference: string | null };

export class ScanReviewRequired extends Error {
  constructor(public readonly review: ReviewedDocument, public readonly balanceCheck?: ScanBalanceCheck) {
    super("Confira a leitura das imagens antes de continuar.");
  }
}

async function checkScanReview(response: Response) {
  if (response.status !== 409) return;
  const { detail } = await response.clone().json().catch(() => ({}));
  if (detail?.code === "scan_review_required") {
    throw new ScanReviewRequired(detail.review, detail.balance_check);
  }
}

export class JobReadError extends Error {
  constructor(public readonly status: number, section: string, detail?: string, reference?: string) {
    const message = `Falha ao carregar ${section} (HTTP ${status}).`;
    super([message, detail, reference && `Referência ${reference}.`].filter(Boolean).join(" "));
  }
}

const JOB_SECTION_RETRY_DELAYS_MS = [250, 750, 1500];

async function readJobSection(jobId: string, path: string, section: string, signal?: AbortSignal) {
  const url = `${API_BASE}/reconciliation/${encodeURIComponent(jobId)}/${path}`;
  const request: RequestInit = { cache: "no-store", signal };
  let res = await authFetch(url, request);

  for (const delay of JOB_SECTION_RETRY_DELAYS_MS) {
    if (res.status !== 404 || res.headers.get("X-Concilia-Job-Status") === "expired") break;
    await res.body?.cancel().catch(() => {});
    await new Promise<void>((resolve) => setTimeout(resolve, delay));
    signal?.throwIfAborted();
    res = await authFetch(url, request);
  }

  if (!res.ok) {
    const body = res.status === 404 ? await res.json().catch(() => null) : null;
    const detail = typeof body?.detail === "string" ? body.detail.trim() : undefined;
    throw new JobReadError(res.status, section, detail, res.headers.get("X-Concilia-Request-ID") ?? undefined);
  }
  return res.json();
}

export interface JobData {
  id: string;
  filename: string;
  company_name: string;
  cnpj: string;
  period: string;
  account_code: string;
  initial_balance: string;
  final_reported_balance: string;
  total_credits: string;
  total_debits: string;
  period_net_movement: string;
  status: string;
  account_type?: "RECEIVABLE" | "PAYABLE";
  counterparty_label?: string;
  math_validation_status: string;
  math_explanation?: any;
  summary: any;
  created_at?: string;
  expires_at?: string;
  extensions_count?: number;
  hours_remaining?: number;
  days_remaining?: number;
}

export interface Transaction {
  id: string;
  job_id: string;
  row_index: number;
  trans_date: string;
  history: string;
  trans_type: "CREDIT" | "DEBIT";
  amount: string;
  reported_balance?: string;
  extracted_nf?: string;
  extracted_supplier?: string;
  cleaned_supplier?: string;
  category?: string;
  status: string;
  matched_amount: string;
  remaining_amount: string;
  is_reversal: number;
  is_duplicate: number;
  opening?: { index: number; hash: string; can_match: boolean };
}

export interface ReconciliationPair {
  id: string;
  job_id: string;
  match_type: string;
  invoice_trans_id?: string;
  payment_trans_id?: string;
  nf?: string;
  supplier?: string;
  invoice_amount?: string;
  payment_amount?: string;
  reconciled_amount: string;
  difference: string;
  confidence_score: number;
  status: string;
  match_notes?: string;
  created_at: string;
}


// CONCILIA_V5_UPLOAD_SAFE_29C

async function readSafeResponseV5(
  response: Response,
  operation: string
): Promise<any> {
  const raw = await response.text();

  let data: any;

  try {
    data = JSON.parse(raw);
  } catch {
    if (response.status === 504 || response.status === 499 || response.status === 502) {
      throw new Error(
        `${operation}: O processamento da planilha excedeu o tempo limite do gateway (HTTP ${response.status}). ` +
        "Por favor, tente novamente. O motor foi otimizado para alta velocidade em arquivos extensos."
      );
    }
    throw new Error(
      `${operation}: resposta invalida do servidor ` +
      `(HTTP ${response.status}).`
    );
  }

  if (!response.ok) {
    let detail = "";

    if (typeof data?.detail === "string") {
      detail = data.detail;
    } else if (Array.isArray(data?.detail)) {
      detail = data.detail
        .map((item: any) => item?.msg || "")
        .filter(Boolean)
        .join("; ");
    }

    throw new Error(
      detail ||
      `${operation} nao concluida (HTTP ${response.status}).`
    );
  }

  if (
    data === null ||
    typeof data !== "object"
  ) {
    throw new Error(
      `${operation}: resposta inesperada do servidor.`
    );
  }

  if (data.success === false) {
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : `${operation} nao concluida.`
    );
  }

  return data;
}

export const api = {
  async getHealth() {
    const res = await fetch(`${API_BASE}/health`);
    return res.json();
  },

  async getJobs(signal?: AbortSignal) {
    const res = await authFetch(`${API_BASE}/jobs`, { cache: "no-store", signal });
    if (!res.ok) {
      throw new Error(`Erro ao carregar documentos (HTTP ${res.status})`);
    }
    return res.json();
  },

  async getSettings() {
    const res = await authFetch(`${API_BASE}/settings`);
    return readSafeResponseV5(res, "Carregar configurações");
  },

  async updateSettings(settings: any) {
    const res = await authFetch(`${API_BASE}/settings`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(settings),
    });
    return readSafeResponseV5(res, "Salvar configuracoes");
  },

  async reprocessJob(jobId: string) {
    const res = await authFetch(`${API_BASE}/reconciliation/${jobId}/reprocess`, {
      method: "POST",
    });
    return readSafeResponseV5(res, "Reprocessamento");
  },



  // CONCILIA_V5_IMPORT_API_29D41

  async previewImportV5(
    file: File,
    headerRow?: number,
    signal?: AbortSignal,
    offerAccounts = false
  ): Promise<ImportPreviewV5 | ImportAccountPreview> {

    if (!file || file.size === 0) {
      throw new Error(
        "Selecione uma planilha nao vazia."
      );
    }

    if (file.size > 50 * 1024 * 1024) {
      throw new Error(
        "A planilha ultrapassa o limite de 50 MB."
      );
    }

    const form = new FormData();

    form.append("file", file);
    if (offerAccounts) form.append("offer_accounts", "true");

    if (headerRow !== undefined) {
      form.append(
        "header_row",
        String(headerRow)
      );
    }

    const res = await authFetch(
      `${API_BASE}/import/preview`,
      {
        method: "POST",
        body: form,
        cache: "no-store",
        signal
      }
    );

    const result = await readSafeResponseV5(
      res,
      "Pre-visualizacao da planilha"
    ) as ImportPreviewV5 | ImportAccountPreview;

    if ("accounts" in result && Array.isArray(result.accounts) && result.file_hash) {
      return result;
    }

    if (
      "accounts" in result ||
      !Array.isArray(result.columns) ||
      !Array.isArray(result.sample) ||
      !result.file_hash ||
      !Number.isInteger(result.header_row)
    ) {
      throw new Error(
        "Resposta de pre-visualizacao invalida."
      );
    }

    return result;
  },

  async importLedgerAccounts(file: File, fileHash: string, accountCodes: string[]) {
    const form = new FormData();
    form.append("file", file);
    form.append("file_hash", fileHash);
    accountCodes.forEach((code) => form.append("account_codes", code));
    const response = await authFetch(`${API_BASE}/import/accounts`, { method: "POST", body: form });
    return readSafeResponseV5(response, "Importação das contas") as Promise<{
      jobs: { id: string; account_code: string }[];
    }>;
  },

  async validateImportV5(
    file: File,
    headerRow: number,
    mapping: ImportMappingV5,
    signal?: AbortSignal
  ): Promise<ImportValidationV5> {

    const required: ImportFieldV5[] = [
      "date",
      "history",
      "debit",
      "credit",
      "balance"
    ];

    if (!file || file.size === 0) {
      throw new Error("Planilha nao selecionada.");
    }

    if (
      !Number.isInteger(headerRow) ||
      headerRow < 0
    ) {
      throw new Error("Cabecalho invalido.");
    }

    if (
      required.some(
        field => !Number.isInteger(mapping[field])
      )
    ) {
      throw new Error(
        "Preencha todas as colunas obrigatorias."
      );
    }

    const indexes = Object.values(mapping);

    if (
      indexes.some(
        index =>
          !Number.isInteger(index) ||
          index < 0
      )
    ) {
      throw new Error("Coluna invalida.");
    }

    if (
      new Set(indexes).size !== indexes.length
    ) {
      throw new Error(
        "Existem colunas repetidas."
      );
    }

    const form = new FormData();

    form.append("file", file);
    form.append(
      "header_row",
      String(headerRow)
    );

    form.append(
      "mapping_json",
      JSON.stringify(mapping)
    );

    const res = await authFetch(
      `${API_BASE}/import/validate`,
      {
        method: "POST",
        body: form,
        cache: "no-store",
        signal
      }
    );

    const result = await readSafeResponseV5(
      res,
      "Validacao contabil"
    ) as ImportValidationV5;

    if (
      typeof result.valid !== "boolean" ||
      result.preview_only !== true ||
      !result.mapping_fingerprint ||
      !result.file_hash
    ) {
      throw new Error(
        "Resposta de validacao invalida."
      );
    }

    return result;
  },

  async confirmImportV5(
    file: File | File[],
    validation: ImportValidationV5,
    continueJobId?: string,
    consolidationMode: "periods" | "branches" = "periods",
  ): Promise<ImportConfirmationV5> {

    const fileList = Array.isArray(file) ? file : [file];
    const primaryFile = fileList[0];

    if (!primaryFile || primaryFile.size === 0) {
      throw new Error("Planilha nao selecionada.");
    }

    if (
      !validation.valid ||
      validation.audit_status !== "VALID" ||
      !validation.mapping_fingerprint ||
      validation.transaction_count <= 0 ||
      Number(validation.difference) !== 0
    ) {
      throw new Error(
        "Valide a planilha antes de confirmar."
      );
    }

    const form = new FormData();

    if (continueJobId) form.append("continue_job_id", continueJobId);
    if (fileList.length > 1) {
      form.append("consolidation_mode", consolidationMode);
      for (const f of fileList) {
        form.append("files", f);
      }
    } else {
      form.append("file", primaryFile);
    }

    form.append(
      "header_row",
      String(validation.header_row)
    );

    form.append(
      "column_mapping",
      JSON.stringify(validation.mapping)
    );

    form.append(
      "mapping_fingerprint",
      validation.mapping_fingerprint
    );

    const res = await authFetch(
      `${API_BASE}/upload`,
      {
        method: "POST",
        body: form,
        cache: "no-store"
      }
    );

    const result = await readSafeResponseV5(
      res,
      "Confirmacao da importacao"
    ) as ImportConfirmationV5;

    if (
      result.success !== true ||
      typeof result.job_id !== "string" ||
      !result.job_id
    ) {
      throw new Error(
        "Confirmacao de importacao invalida."
      );
    }

    return result;
  },


  async uploadLedger(file: File) {
    if (!file || file.size === 0) {
      throw new Error(
        "Selecione uma planilha contabil nao vazia."
      );
    }

    const formData = new FormData();
    formData.append("file", file);

    let res: Response;

    try {
      res = await authFetch(`${API_BASE}/upload`, {
        method: "POST",
        body: formData,
        cache: "no-store",
      });
    } catch {
      throw new Error(
        "Nao foi possivel conectar ao Concilia AI. " +
        "Verifique se o programa esta em execucao."
      );
    }

    return readSafeResponseV5(
      res,
      "Importacao do razao"
    );
  },

  getSummary(jobId: string, signal?: AbortSignal) {
    return readJobSection(jobId, "summary?include_reconciled=true", "o resumo e as baixas", signal);
  },

  getClosingReview(jobId: string, signal?: AbortSignal) {
    return readJobSection(jobId, "closing-review", "o fechamento da competência", signal);
  },

  async getTransactions(jobId: string, params?: { trans_type?: string; status?: string; search?: string }) {
    const q = new URLSearchParams();
    if (params?.trans_type) q.append("trans_type", params.trans_type);
    if (params?.status) q.append("status", params.status);
    if (params?.search) q.append("search", params.search);
    const res = await authFetch(`${API_BASE}/reconciliation/${jobId}/transactions?${q.toString()}`, { cache: "no-store" });
    return res.json();
  },

  getOpen(jobId: string, signal?: AbortSignal) {
    return readJobSection(jobId, "open", "as notas em aberto", signal);
  },

  getDivergences(jobId: string, signal?: AbortSignal) {
    return readJobSection(jobId, "divergences", "as divergências", signal);
  },

  getSupplierSummary(jobId: string, signal?: AbortSignal) {
    return readJobSection(jobId, "supplier-summary", "o resumo por fornecedor ou cliente", signal);
  },

  // CONCILIA_V5_APPROVAL_UI_30A3C2
  async manualMatch(
    jobId: string,
    invoiceTransId: string,
    paymentTransId: string,
    notes?: string,
    approval?: {
      expected_invoice_remaining: string;
      expected_payment_remaining: string;
      approval_source: "MANUAL" | "SUGGESTION" | "BATCH";
      confirm_review?: boolean;
    }
  ) {
    const res = await authFetch(`${API_BASE}/reconciliation/${jobId}/manual-match`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        invoice_trans_id: invoiceTransId,
        payment_trans_id: paymentTransId,
        ...(approval || {}),
        notes: notes || "Conciliação manual aprovada.",
      }),
    });

    // CONCILIA_V5_HTTP_ERRORS
    const raw = await res.text();
    let data: any;

    try {
      data = JSON.parse(raw);
    } catch {
      throw new Error(
        "Resposta invalida do servidor. HTTP " + res.status
      );
    }

    if (!res.ok) {
      throw new Error(
        typeof data.detail === "string"
          ? data.detail
          : "Falha na conciliacao. HTTP " + res.status
      );
    }

    return data;
  },

  getTabExportUrl(jobId: string, tab: string) {
    return `${API_BASE}/reconciliation/${encodeURIComponent(jobId)}/export/tab/${encodeURIComponent(tab)}`;
  },

  getExcelExportUrl(jobId: string) {
    return `${API_BASE}/reconciliation/${encodeURIComponent(jobId)}/export/excel`;
  },

  getPdfExportUrl(jobId: string) {
    return `${API_BASE}/reconciliation/${encodeURIComponent(jobId)}/export/pdf`;
  }
};


export async function deleteHistory(jobId?: string) {
  const url = jobId
    ? `${API_BASE}/history/${encodeURIComponent(jobId)}`
    : `${API_BASE}/history`;
  const response = await authFetch(url, { method: "DELETE" });
  if (!response.ok) {
    let detail = "Não foi possível excluir o documento.";
    try {
      const err = await response.json();
      if (err.detail) detail = err.detail;
    } catch { }
    throw new Error(detail);
  }
  return response.json();
}

export interface OpeningPreviewV5 {
  filename: string;
  sheet_name?: string | null;
  row_count: number;
  column_count: number;
  header_row: number;
  columns: { index: number; letter: string; header: string }[];
  mapping: Record<string, number>;
  sample_rows: string[][];
  job_initial_balance: string;
}

export interface OpeningValidationV5 {
  valid: boolean;
  count: number;
  total_amount: string;
  job_initial_balance: string;
  difference: string;
  open_amount_total?: string;
  settlement_total?: string;
  sample: {
    trans_date: string;
    extracted_nf: string;
    extracted_supplier: string;
    history: string;
    value: string;
  }[];
  header_row: number;
  mapping: Record<string, number>;
}

export async function previewOpeningV5(
  jobId: string,
  file: File,
  headerRow?: number,
  signal?: AbortSignal
): Promise<OpeningPreviewV5> {
  const form = new FormData();
  form.append("file", file);
  if (typeof headerRow === "number") {
    form.append("header_row", String(headerRow));
  }
  const res = await authFetch(
    `${API_BASE}/reconciliation/${encodeURIComponent(jobId)}/opening/preview`,
    {
      method: "POST",
      body: form,
      cache: "no-store",
      signal
    }
  );
  return readSafeResponseV5(res, "Pré-visualização do saldo anterior") as Promise<OpeningPreviewV5>;
}

export async function validateOpeningV5(
  jobId: string,
  file: File,
  headerRow: number,
  mapping: Record<string, number>,
  signal?: AbortSignal
): Promise<OpeningValidationV5> {
  const form = new FormData();
  form.append("file", file);
  form.append("header_row", String(headerRow));
  form.append("mapping_json", JSON.stringify(mapping));
  const res = await authFetch(
    `${API_BASE}/reconciliation/${encodeURIComponent(jobId)}/opening/validate`,
    {
      method: "POST",
      body: form,
      cache: "no-store",
      signal
    }
  );
  return readSafeResponseV5(res, "Validação do saldo anterior") as Promise<OpeningValidationV5>;
}

export async function attachOpening(
  id: string,
  file: File,
  headerRow?: number,
  mapping?: Record<string, number>
) {
  if (!file || file.size === 0) {
    throw new Error(
      "Selecione uma planilha de saldo anterior valida."
    );
  }

  const body = new FormData();
  body.append("file", file);
  if (typeof headerRow === "number") {
    body.append("header_row", String(headerRow));
  }
  if (mapping) {
    body.append("column_mapping", JSON.stringify(mapping));
  }

  const res = await authFetch(
    `${API_BASE}/reconciliation/${encodeURIComponent(id)}/opening`,
    {
      method: "POST",
      body,
      cache: "no-store"
    }
  );

  return readSafeResponseV5(
    res,
    "Importacao do saldo anterior"
  );
}


export async function getSmartSuggestions(
  jobId: string,
  params?: { stage?: number; limit?: number; offset?: number }
) {
  const q = new URLSearchParams();
  if (params?.stage !== undefined) q.append("stage", String(params.stage));
  if (params?.limit !== undefined) q.append("limit", String(params.limit));
  if (params?.offset !== undefined) q.append("offset", String(params.offset));

  const qs = q.toString() ? `?${q.toString()}` : "";
  const res = await authFetch(
    `${API_BASE}/reconciliation/${encodeURIComponent(jobId)}/suggestions${qs}`,
    { cache: "no-store" }
  );

  const raw = await res.text();
  let data: any;

  try {
    data = JSON.parse(raw);
  } catch {
    if (res.status === 504 || res.status === 499 || res.status === 502) {
      throw new Error(
        `Tempo limite excedido no servidor (HTTP ${res.status}). Por favor, clique em Atualizar.`
      );
    }
    if (res.status === 500) {
      throw new Error(
        "Instabilidade temporária no servidor (HTTP 500). Por favor, aguarde alguns segundos e clique em Atualizar."
      );
    }
    throw new Error(
      `Resposta inválida do servidor (HTTP ${res.status}).`
    );
  }

  if (!res.ok) {
    throw new Error(
      data?.detail || `Falha ao carregar sugestões (HTTP ${res.status}).`
    );
  }

  return data;
}



// CONCILIA_V5_OPENING_CLIENT

export interface OpeningSuggestionV5 {
  opening_index: number;
  payment_trans_id: string;
  opening_nf?: string;
  payment_nf?: string;
  opening_hash: string;
  opening_amount: string;
  payment_amount: string;
  opening_after: string;
  payment_after: string;
  category: string;
  reason: string;
  automatic_eligible: boolean;
  ambiguous: boolean;
  current_conflict?: boolean;
}

export interface OpeningDataV5 {
  opening_attached: boolean;
  items: OpeningSuggestionV5[];
  total: number;
  eligible: number;
  ambiguous: number;
  partial: number;
  approved_count: number;
  approved_amount: string;
  opening_rows: any[];
}

async function openingRequestV5(
  url: string,
  options?: RequestInit
) {
  const res = await authFetch(url, {
    ...options,
    cache: "no-store"
  });

  const raw = await res.text();
  let data: any;

  try {
    data = JSON.parse(raw);
  } catch {
    throw new Error(
      `Resposta invalida do servidor (HTTP ${res.status}).`
    );
  }

  if (!res.ok) {
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : `Operacao bloqueada (HTTP ${res.status}).`
    );
  }

  return data;
}

export async function getOpeningSuggestionsV5(
  jobId: string
): Promise<OpeningDataV5> {
  return openingRequestV5(
    `${API_BASE}/reconciliation/${encodeURIComponent(jobId)}/opening-suggestions`
  );
}

export async function approveOpeningV5(
  jobId: string,
  item: Pick<OpeningSuggestionV5, "opening_index" | "payment_trans_id" | "opening_hash" | "opening_amount" | "payment_amount">,
  manual = false,
) {
  return openingRequestV5(
    `${API_BASE}/reconciliation/${encodeURIComponent(jobId)}/opening-approve`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        opening_index: item.opening_index,
        payment_trans_id: item.payment_trans_id,
        opening_hash: item.opening_hash,
        expected_opening: item.opening_amount,
        expected_payment: item.payment_amount,
        manual,
        confirm_review: true
      })
    }
  );
}


// CONCILIA_V5_UNDO_CLIENT

export async function undoReconciliationV5(
  jobId: string,
  matchId: string,
  origin: "CURRENT" | "OPENING",
  reason: string
) {
  const res = await authFetch(
    `${API_BASE}/reconciliation/${encodeURIComponent(jobId)}/undo-match`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      cache: "no-store",
      body: JSON.stringify({
        match_id: matchId,
        origin,
        reason,
        confirm: true
      })
    }
  );

  const raw = await res.text();

  let data: any;

  try {
    data = JSON.parse(raw);
  } catch {
    throw new Error(
      `Resposta invalida do servidor (HTTP ${res.status}). Atualize os dados antes de tentar novamente.`
    );
  }

  if (!res.ok) {
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : `Operacao bloqueada (HTTP ${res.status}).`
    );
  }

  return data;
}

export async function getUndoHistoryV5(jobId: string) {

  const res = await authFetch(
    `${API_BASE}/reconciliation/${encodeURIComponent(jobId)}/undo-history`,
    { cache: "no-store" }
  );

  if (!res.ok) {
    throw new Error(
      `Falha ao consultar historico (HTTP ${res.status}).`
    );
  }

  return res.json();
}


// CONCILIA_V5_IMPORT_TYPES_29D41

export type ImportFieldV5 =
  | "date"
  | "history"
  | "debit"
  | "credit"
  | "balance"
  | "document";

export type ImportMappingV5 =
  Partial<Record<ImportFieldV5, number>>;

export interface ImportColumnV5 {
  index: number;
  letter: string;
  header: string;
}

export interface ImportPreviewV5 {
  filename: string;
  file_hash: string;
  row_count: number;
  column_count: number;
  header_row: number;
  columns: ImportColumnV5[];
  sample: {
    row: number;
    values: string[];
  }[];
  automatic_mapping: {
    header_row: number;
    mapping: ImportMappingV5;
  } | null;
  requires_manual_mapping: boolean;
  warning: string | null;
  repairs?: string[];
}

export interface ImportAccountPreview {
  file_hash: string;
  accounts: (
    | { code: string; error: string }
    | { code: string; error: null; transaction_count: number; initial_balance: string; final_balance: string }
  )[];
}

export interface ImportValidationV5 {
  valid: boolean;
  transaction_count: number;
  initial_balance: string;
  total_debits: string;
  total_credits: string;
  calculated_balance: string;
  reported_balance: string;
  difference: string;
  audit_status: string;
  file_hash: string;
  mapping_fingerprint: string;
  header_row: number;
  mapping: ImportMappingV5;
  sample: unknown[];
  preview_only: boolean;
}

export interface ImportConfirmationV5 {
  success: boolean;
  job_id: string;
  message: string;
  summary: unknown;
  math_audit: unknown;
}

// ==============================================================================
// CONCILIAÇÃO BANCÁRIA & CONVERSÃO DE EXTRATO BANCÁRIO (API CLIENT)
// ==============================================================================

export interface BankSaldoRow {
  bank: string;
  ledger: string;
  difference: string;
  status: string;
}

export interface BankMovementRow {
  date: string;
  movement: string;
  bank_history: string;
  ledger_history: string;
  amount: string;
  signed_amount: string;
  type: "ENTRADA" | "SAIDA";
  result: "OK" | "OK*" | "OK (Interno)" | "PENDENTE";
  notes?: string;
  matched_type?: string;
}

export interface BankDailyMovementRow {
  date: string;
  net_movement: string;
  bank_balance: string;
  ledger_balance: string;
  difference: string;
  status: "OK" | "DIVERGENTE";
}

export interface BankReconciliationReport {
  id: string;
  company_name: string;
  account_code: string;
  period: string;
  bank_name: string;
  saldos: {
    initial: BankSaldoRow;
    final: BankSaldoRow;
    difference_total: string;
    status: string;
  };
  movements_summary: {
    total_items: number;
    conciliated_items: number;
    pending_items: number;
    pending_ledger_items?: number;
    rate_pct: number;
  };
  daily_movements?: BankDailyMovementRow[];
  movements: BankMovementRow[];
  attention_points: string[];
  final_position: {
    date: string;
    bank_final: string;
    ledger_final: string;
    difference: string;
    status: string;
    conclusion: string;
  };
}

export async function convertBankPdfToExcel(file: File): Promise<Blob> {
  const form = new FormData();
  form.append("file", file);
  const res = await authFetch(`${API_BASE}/bank/convert-pdf-to-excel`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao converter extrato (HTTP ${res.status}).`);
  }
  return res.blob();
}

export async function convertBankPdfsBatchToExcel(files: File[]): Promise<Blob> {
  const form = new FormData();
  files.forEach((f) => form.append("files", f));
  const res = await authFetch(`${API_BASE}/bank/convert-pdf-to-excel-batch`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao converter extratos em lote (HTTP ${res.status}).`);
  }
  return res.blob();
}

export async function runBankReconciliation(params: {
  statementFile: File;
  ledgerFile?: File | null;
  jobId?: string;
  accountCode?: string;
  companyName?: string;
  groupLedgerEntries?: boolean;
  scanReview?: ReviewedDocument;
}): Promise<BankReconciliationReport> {
  const form = new FormData();
  form.append("statement_file", params.statementFile);
  form.append("require_scan_review", "true");
  if (params.scanReview) form.append("scan_review", JSON.stringify(params.scanReview));
  if (params.ledgerFile) {
    form.append("ledger_file", params.ledgerFile);
  }
  if (params.jobId) {
    form.append("job_id", params.jobId);
  }
  if (params.accountCode) {
    form.append("account_code", params.accountCode);
  }
  if (params.companyName) {
    form.append("company_name", params.companyName);
  }

  if (params.groupLedgerEntries !== undefined) {
    form.append("group_ledger_entries", String(params.groupLedgerEntries));
  }

  const res = await authFetch(`${API_BASE}/bank/reconcile`, {
    method: "POST",
    body: form,
  });
  await checkScanReview(res);
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro na conciliação bancária (HTTP ${res.status}).`);
  }
  return res.json();
}

export async function listBankReconciliations(): Promise<any[]> {
  const res = await authFetch(`${API_BASE}/bank/reconciliations`);
  if (!res.ok) throw new Error("Erro ao listar conciliações bancárias.");
  return res.json();
}

export async function extendJobRetention(jobId: string, days: number = 3): Promise<any> {
  const res = await authFetch(`${API_BASE}/jobs/${jobId}/extend`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ days }),
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao prorrogar prazo do razão (HTTP ${res.status}).`);
  }
  return res.json();
}

export async function extendBankReconciliationRetention(reconcileId: string, days: number = 3): Promise<any> {
  const res = await authFetch(`${API_BASE}/bank/reconciliations/${reconcileId}/extend`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ days }),
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao prorrogar prazo da conciliação bancária (HTTP ${res.status}).`);
  }
  return res.json();
}

export async function deleteBankReconciliation(reconcileId: string): Promise<{ success: boolean; deleted_id: string }> {
  const res = await authFetch(`${API_BASE}/bank/reconciliations/${reconcileId}`, {
    method: "DELETE",
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao excluir conciliação bancária (HTTP ${res.status}).`);
  }
  return res.json();
}

export async function getBankReconciliation(id: string): Promise<BankReconciliationReport> {
  const res = await authFetch(`${API_BASE}/bank/reconcile/${id}`, { cache: "no-store" });
  if (!res.ok) throw new Error("Erro ao buscar conciliação bancária.");
  return res.json();
}

export async function downloadBankReconciliationExcel(id: string): Promise<Blob> {
  const res = await authFetch(`${API_BASE}/bank/export-excel/${id}`);
  if (!res.ok) throw new Error("Erro ao exportar conciliação bancária.");
  return res.blob();
}

export interface ElyonRelatorioRow {
  date: string;
  date_br: string;
  history: string;
  amount: number;
  origin: "PAGO" | "RECEBIDO";
  owner: string;
  account: string;
  title: string;
  bank?: string;
}

export interface ElyonAvailableBank {
  name: string;
  count_pagos: number;
  count_recebidos: number;
  count_total: number;
  total_pagos: number;
  total_recebidos: number;
  total_net: number;
}

export interface ElyonConferenciaRow {
  date: string;
  date_br: string;
  valor_extrato: number;
  valor_relatorio: number;
  diferenca: number;
  status: "OK" | "DIVERGENTE";
}

export interface ExtratoDayItem {
  date: string;
  date_br: string;
  history: string;
  amount: number;
}

export interface ElyonProcessResult {
  company: string;
  selected_bank?: string | null;
  needs_bank_selection?: boolean;
  available_banks?: ElyonAvailableBank[];
  summary: {
    count_pagos: number;
    count_recebidos: number;
    count_relatorio: number;
    count_extrato: number;
    total_pagos: number;
    total_recebidos: number;
    total_relatorio: number;
    total_extrato: number;
    total_diferenca: number;
    days_total: number;
    days_ok: number;
    days_divergent: number;
  };
  relatorio: ElyonRelatorioRow[];
  conferencia: ElyonConferenciaRow[];
  extrato_items?: ExtratoDayItem[];
}

export async function processElyonBankFiles(params: {
  workbookFile?: File | null;
  pagosFile?: File | null;
  recebidosFile?: File | null;
  extratoFile?: File | null;
  extratoFiles?: File[] | null;
  bankFilter?: string | null;
}): Promise<ElyonProcessResult> {
  const form = new FormData();
  if (params.workbookFile) form.append("workbook_file", params.workbookFile);
  if (params.pagosFile) form.append("pagos_file", params.pagosFile);
  if (params.recebidosFile) form.append("recebidos_file", params.recebidosFile);
  if (params.extratoFile) form.append("extrato_file", params.extratoFile);
  if (params.extratoFiles && params.extratoFiles.length > 0) {
    params.extratoFiles.forEach((ef) => form.append("extrato_files", ef));
  }
  if (params.bankFilter) form.append("bank_filter", params.bankFilter);

  const res = await authFetch(`${API_BASE}/bank/companies/elyon/process`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao processar arquivos ELYON (HTTP ${res.status}).`);
  }
  return res.json();
}

export async function exportElyonExcel(
  result: ElyonProcessResult,
  onlyDivergences = false
): Promise<Blob> {
  const res = await authFetch(`${API_BASE}/bank/companies/elyon/export-excel`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(onlyDivergences ? { ...result, only_divergences: true } : result),
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao exportar planilha ELYON (HTTP ${res.status}).`);
  }
  return res.blob();
}

export interface AssociacoesTransformadoRow {
  date: string;
  date_br: string;
  history: string;
  amount: number;
  origin: "RECEBIMENTO" | "PAGAMENTO" | "NEUTRO";
  source_file?: string;
}

export interface AssociacoesConsolidadoRow {
  history: string;
  date: string;
  date_br: string;
  debit: number;
  credit: number;
  source_file: string;
  source_sheet: string;
}

export interface AssociacoesConferenciaRow {
  date: string;
  date_br: string;
  valor_extrato: number;
  valor_transformado: number;
  diferenca: number;
  status: "OK" | "DIVERGENTE";
}

export interface AssociacoesProcessResult {
  company: string;
  has_extrato?: boolean;
  summary: {
    files_count: number;
    count_total: number;
    count_recebimentos: number;
    count_pagamentos: number;
    total_recebimentos: number;
    total_pagamentos: number;
    total_liquido: number;
    count_extrato?: number;
    total_extrato?: number;
    total_diferenca?: number;
    days_total?: number;
    days_ok?: number;
    days_divergent?: number;
  };
  files: { filename: string; sheets_read: number; rows_extracted: number }[];
  conferencia?: AssociacoesConferenciaRow[];
  extrato_items?: ExtratoDayItem[];
  transformado: AssociacoesTransformadoRow[];
  consolidado: AssociacoesConsolidadoRow[];
}

export async function processAssociacoesBankFiles(
  files: File[],
  extratoFiles?: File[] | File | null
): Promise<AssociacoesProcessResult> {
  const form = new FormData();
  files.forEach((f) => form.append("files", f));
  const extratos = Array.isArray(extratoFiles)
    ? extratoFiles
    : extratoFiles
      ? [extratoFiles]
      : [];
  extratos.forEach((ef) => form.append("extrato_files", ef));

  const res = await authFetch(`${API_BASE}/bank/companies/associacoes/process`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao processar extratos de Associações e Condomínio (HTTP ${res.status}).`);
  }
  return res.json();
}

export async function exportAssociacoesExcel(
  result: AssociacoesProcessResult,
  onlyDivergences = false
): Promise<Blob> {
  const res = await authFetch(`${API_BASE}/bank/companies/associacoes/export-excel`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(onlyDivergences ? { ...result, only_divergences: true } : result),
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao exportar planilha (HTTP ${res.status}).`);
  }
  return res.blob();
}

export interface CondominioEncontradoRow {
  date: string;
  date_br: string;
  extrato_history: string;
  amount: number;
  match_type: string;
  consolidated_date: string;
  consolidated_date_br: string;
  consolidated_history: string;
  consolidated_items_count: number;
  consolidated_items?: CondominioPropostaItem[];
}

export interface CondominioNaoEncontradoRow {
  date: string;
  date_br: string;
  extrato_history: string;
  amount: number;
  reason: string;
  observation: string;
  user_identification?: string;
}

export interface CondominioPropostaItem {
  date_br: string;
  history: string;
  amount: number;
  history_label?: string;
}

export interface CondominioPropostaRow {
  id: string;
  date: string;
  date_br: string;
  extrato_history: string;
  amount: number;
  match_type: string;
  consolidated_date: string;
  consolidated_date_br: string;
  consolidated_history: string;
  consolidated_items_count: number;
  proposed_items?: CondominioPropostaItem[];
}

export interface CondominioRendimentoRow {
  date: string;
  date_br: string;
  extrato_history: string;
  amount: number;
  status: string;
}

export interface CondominioItemResult {
  name: string;
  filename: string;
  summary: {
    total_extrato: number;
    encontrados_count: number;
    propostas_count?: number;
    rendimentos_count?: number;
    nao_encontrados_count: number;
    valor_total_extrato: number;
    valor_encontrados: number;
    valor_propostas?: number;
    valor_rendimentos?: number;
    valor_nao_encontrados: number;
    pct_encontrados: number;
  };
  encontrados: CondominioEncontradoRow[];
  propostas?: CondominioPropostaRow[];
  rendimentos?: CondominioRendimentoRow[];
  nao_encontrados: CondominioNaoEncontradoRow[];
}

export interface CondominioProcessResult {
  consolidated_filename: string;
  consolidated_total_rows: number;
  summary: {
    total_condominios: number;
    total_extrato_rows: number;
    total_encontrados: number;
    total_propostas?: number;
    total_rendimentos?: number;
    total_nao_encontrados: number;
    valor_encontrados: number;
    valor_nao_encontrados: number;
    pct_encontrados: number;
  };
  condominios: CondominioItemResult[];
}

export async function processCondominioReconciliation(
  consolidatedFile: File,
  condoItems: { file: File; name: string }[]
): Promise<CondominioProcessResult> {
  const form = new FormData();
  form.append("consolidated_file", consolidatedFile);
  condoItems.forEach((item) => {
    form.append("extrato_files", item.file);
  });
  form.append("condo_names", JSON.stringify(condoItems.map((item) => item.name.trim())));

  const res = await authFetch(`${API_BASE}/bank/companies/condominio/process`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao processar conciliação de Condomínio (HTTP ${res.status}).`);
  }
  return res.json();
}

export async function exportCondominioExcel(result: CondominioProcessResult): Promise<Blob> {
  const res = await authFetch(`${API_BASE}/bank/companies/condominio/export-excel`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(result),
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao exportar planilha de Condomínio (HTTP ${res.status}).`);
  }
  return res.blob();
}

export interface MariaDoBoloRow {
  date: string;
  date_br: string;
  history: string;
  descricao: string;
  observacao: string;
  origin: "RECEBIMENTO" | "PAGAMENTO";
  amount: number;
  saldo: number | null;
}

export interface MariaDoBoloConferenciaRow {
  date: string;
  date_br: string;
  valor_extrato: number;
  valor_relatorio: number;
  diferenca: number;
  status: "OK" | "DIVERGENTE";
}

export interface MariaDoBoloProcessResult {
  pdf_filename: string;
  conta: string;
  periodo: string;
  loja: string;
  saldo_inicial: number | null;
  saldo_final: number | null;
  rows: MariaDoBoloRow[];
  summary: {
    total_rows: number;
    count_recebimentos: number;
    count_pagamentos: number;
    total_creditos: number;
    total_debitos: number;
    resultado_liquido: number;
    saldo_inicial: number | null;
    saldo_final: number | null;
  };
  has_extrato: boolean;
  conferencia: MariaDoBoloConferenciaRow[];
  extrato_items: ExtratoDayItem[];
  conferencia_summary: {
    has_extrato: boolean;
    extrato_filename: string;
    extrato_rows_count: number;
    days_total: number;
    days_ok: number;
    days_divergent: number;
    total_extrato: number;
    total_relatorio: number;
    total_diferenca: number;
  } | null;
}

export async function processMariaDoBoloPdf(
  pdfFile: File,
  extratoFile?: File | null
): Promise<MariaDoBoloProcessResult> {
  const form = new FormData();
  form.append("pdf_file", pdfFile);
  if (extratoFile) {
    form.append("extrato_file", extratoFile);
  }
  const res = await authFetch(`${API_BASE}/bank/companies/maria-do-bolo/process`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao processar PDF da Maria do Bolo (HTTP ${res.status}).`);
  }
  return res.json();
}

export async function exportMariaDoBoloExcel(result: MariaDoBoloProcessResult): Promise<Blob> {
  const res = await authFetch(`${API_BASE}/bank/companies/maria-do-bolo/export-excel`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(result),
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao exportar planilha da Maria do Bolo (HTTP ${res.status}).`);
  }
  return res.blob();
}

// =============================================================================
// MAPA DE CONCILIAÇÃO CONTÁBIL (BALANCETE Q-MAX)
// =============================================================================

export interface BalanceSheetAccount {
  code: string;
  classification: string;
  description: string;
  initial_balance: number;
  debit: number;
  credit: number;
  final_balance: number;
  indicator: "D" | "C";
  is_analytical: boolean;
  group: number;
}

export interface BalanceSheetMetadata {
  company_name: string;
  cnpj: string;
  period: string;
  reconciliation_date?: string;
  preparer?: string;
  reviewer?: string;
  review_date?: string;
  source_mode?: "STANDARD" | "DYWIDAG";
}

export interface FichaDocument {
  id: string;
  name: string;
  size: number;
  type: string;
  uploaded_at: string;
  base64?: string;
  has_binary?: boolean;
}

export interface FichaItem {
  id: string;
  date: string;
  description: string;
  debit: number;
  credit: number;
}

export interface BalanceSheetFicha {
  code: string;
  classification: string;
  description: string;
  balance_sheet_balance: number; // Saldo do balancete (positivo = D, negativo = C)
  indicator: "D" | "C";
  dispensed?: boolean;
  dispense_reason?: string;
  observations?: string;
  support_doc_note?: string;
  balance_changed?: boolean;
  previous_balance?: number;
  reviewed?: boolean;
  reviewed_at?: string;
  items: FichaItem[];
  documents: FichaDocument[];
}

export interface AuditReportLine {
  description: string;
  balance: number | null;
  source: string;
}

export interface AuditBalanceLine extends AuditReportLine {
  code: string;
  classification: string;
  group: string | null;
  nature: "D" | "C" | null;
  expected_nature: "D" | "C" | null;
  status: "regular" | "divergente" | "zerado" | "indefinido" | "sintetica";
  reason: string | null;
  hierarchy_note?: string;
}

export interface AuditLedgerLine extends AuditReportLine {
  code: string;
  classification: string;
  account: string;
  date: string | null;
  lot: string;
  counterpart: string;
  debit: number | null;
  credit: number | null;
  origin: "manual" | "sistema" | "indefinida";
}

export type AuditSeverity = "critico" | "atencao" | "ok";

export interface AuditValidation {
  severity: AuditSeverity;
  checks: { id: string; rule: string; severity: AuditSeverity; detail: string | null }[];
  findings: {
    rule_id: string;
    rule: string;
    severity: Exclude<AuditSeverity, "ok">;
    account: string;
    source: string;
    amount: number | null;
    detail: string;
    suggestion: string;
  }[];
}

export interface AuditTotal {
  label: string;
  value: number;
}

export type AccountingAuditReport =
  | { kind: "balancete" | "balanco"; title: string; rows: AuditBalanceLine[]; audit: AuditValidation; totals?: AuditTotal[] }
  | { kind: "razao"; title: string; rows: AuditLedgerLine[]; audit: AuditValidation }
  | {
      kind: "dre";
      title: string;
      rows: (AuditReportLine & Pick<AuditBalanceLine, "group" | "nature" | "expected_nature"> & { total: number | null })[];
      audit?: AuditValidation;
      totals?: AuditTotal[];
    };

export interface AuditHistoryEntry {
  id: string;
  filename: string;
  chart_filename: string | null;
  created_at: string;
  expires_at: string;
}

export type SavedAudit = AuditHistoryEntry & { reports: AccountingAuditReport[] };

export interface AuditDocumentResult {
  reports: AccountingAuditReport[];
  saved?: AuditHistoryEntry;
  history_error?: string;
}

async function auditHistoryRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await authFetch(API_BASE + "/audit/history" + path, { cache: "no-store", ...init });
  return readSafeResponseV5(response, "Histórico de auditorias");
}

export function listAuditHistory(signal?: AbortSignal) {
  return auditHistoryRequest<AuditHistoryEntry[]>("", { signal });
}

export function getSavedAudit(id: string) {
  return auditHistoryRequest<SavedAudit>("/" + encodeURIComponent(id));
}

export function extendSavedAudit(id: string) {
  return auditHistoryRequest<AuditHistoryEntry>("/" + encodeURIComponent(id) + "/extend", { method: "POST" });
}

export function deleteSavedAudit(id: string) {
  return auditHistoryRequest<{ success: boolean }>("/" + encodeURIComponent(id), { method: "DELETE" });
}

export async function uploadAuditDocument(file: File, chart: File | null, scanReview?: ReviewedDocument): Promise<AuditDocumentResult> {
  const form = new FormData();
  form.append("file", file);
  form.append("save_history", "true");
  form.append("require_scan_review", "true");
  if (scanReview) form.append("scan_review", JSON.stringify(scanReview));
  if (chart) form.append("chart", chart);
  const response = await authFetch(`${API_BASE}/audit/documents`, { method: "POST", body: form });
  await checkScanReview(response);
  return readSafeResponseV5(response, "Auditoria do documento");
}

export async function downloadAuditPdf(filename: string, title: string, audit: AuditValidation): Promise<Blob> {
  const response = await authFetch(`${API_BASE}/audit/report-pdf`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ filename, title, checks: audit.checks, findings: audit.findings }),
  });
  if (!response.ok) {
    await readSafeResponseV5(response, "Exportação do relatório de auditoria");
  }
  return response.blob();
}

export async function uploadBalanceSheet(file: File): Promise<{
  metadata: BalanceSheetMetadata;
  accounts: BalanceSheetAccount[];
  analytical_accounts: BalanceSheetAccount[];
  summary: {
    total_accounts: number;
    analytical_count: number;
    asset_analytical_count: number;
    liability_analytical_count: number;
    total_asset_final: number;
    total_liability_final: number;
    is_balanced: boolean;
  };
}> {
  const form = new FormData();
  form.append("file", file);

  const res = await authFetch(`${API_BASE}/balance-sheet/upload`, {
    method: "POST",
    body: form,
  });

  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao processar balancete (HTTP ${res.status}).`);
  }
  return res.json();
}

export async function uploadDywidagBalanceSheets(
  completoFile: File,
  analiticoFile: File
): Promise<{
  metadata: BalanceSheetMetadata;
  accounts: BalanceSheetAccount[];
  analytical_accounts: BalanceSheetAccount[];
  summary: {
    total_accounts: number;
    analytical_count: number;
    asset_analytical_count: number;
    liability_analytical_count: number;
    total_asset_final: number;
    total_liability_final: number;
    is_balanced: boolean;
    completo_count?: number;
    analitico_source_count?: number;
  };
}> {
  const form = new FormData();
  form.append("completo_file", completoFile);
  form.append("analitico_file", analiticoFile);

  const res = await authFetch(`${API_BASE}/balance-sheet/upload-dywidag`, {
    method: "POST",
    body: form,
  });

  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao processar arquivos DYWIDAG (HTTP ${res.status}).`);
  }
  return res.json();
}

export interface StagedExportDocument {
  docKey: string;
  filename: string;
  mimeType?: string;
  loadDataUrl: () => Promise<string | null>;
}

const EXPORT_BATCH_MAX_FILES = 12;
const EXPORT_BATCH_MAX_BYTES = 15 * 1024 * 1024; // 15 MB raw binary per request

function dataUrlToBlob(dataUrl: string, fallbackType?: string): Blob {
  let mime = fallbackType || "application/octet-stream";
  let b64 = dataUrl.trim();
  if (b64.includes(",")) {
    const [header, payload] = b64.split(",", 2);
    const match = /^data:([^;]+);base64$/i.exec(header.trim());
    if (match && match[1]) mime = match[1];
    b64 = payload;
  }
  const binaryStr = atob(b64);
  const len = binaryStr.length;
  const bytes = new Uint8Array(len);
  for (let i = 0; i < len; i++) {
    bytes[i] = binaryStr.charCodeAt(i);
  }
  return new Blob([bytes], { type: mime });
}

async function readExportErrorDetail(res: Response, fallback: string): Promise<string> {
  const errText = await res.text().catch(() => "");
  let detail = errText;
  try {
    const parsed = JSON.parse(errText);
    if (parsed?.detail) detail = parsed.detail;
  } catch { }
  return detail || `${fallback} (HTTP ${res.status}).`;
}

export async function exportBalanceSheetViaSession(
  projectData: any,
  documentsToUpload: StagedExportDocument[],
  format: "excel" | "zip",
  onProgress?: (statusText: string) => void
): Promise<{ blob: Blob; uploadedDocsCount: number }> {
  const formatLabel = format === "zip" ? "pacote ZIP" : "planilha Excel";

  onProgress?.("Iniciando exportação...");
  const initRes = await authFetch(`${API_BASE}/balance-sheet/export-session/init`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(projectData),
  });
  if (!initRes.ok) {
    throw new Error(await readExportErrorDetail(initRes, `Erro ao iniciar exportação (${formatLabel})`));
  }
  const initJson = await initRes.json();
  const sessionId: string = initJson.session_id;
  if (!sessionId) {
    throw new Error("Servidor não retornou identificador da sessão de exportação.");
  }

  let uploadedDocsCount = 0;
  let batchEntries: { docKey: string; filename: string; blob: Blob }[] = [];
  let batchBytes = 0;

  const flushBatch = async () => {
    if (batchEntries.length === 0) return;
    const form = new FormData();
    for (const entry of batchEntries) {
      form.append("doc_keys", entry.docKey);
      form.append("files", entry.blob, entry.filename || "documento");
    }
    const uploadRes = await authFetch(
      `${API_BASE}/balance-sheet/export-session/${encodeURIComponent(sessionId)}/documents`,
      {
        method: "POST",
        body: form,
      }
    );
    if (!uploadRes.ok) {
      throw new Error(await readExportErrorDetail(uploadRes, "Erro ao enviar documentos suporte"));
    }
    uploadedDocsCount += batchEntries.length;
    batchEntries = [];
    batchBytes = 0;
  };

  const totalDocs = documentsToUpload.length;
  for (let i = 0; i < totalDocs; i++) {
    const doc = documentsToUpload[i];
    const dataUrl = await doc.loadDataUrl();
    if (!dataUrl) continue;

    const blob = dataUrlToBlob(dataUrl, doc.mimeType);
    if (blob.size === 0) continue;

    if (
      batchEntries.length > 0 &&
      (batchEntries.length >= EXPORT_BATCH_MAX_FILES || batchBytes + blob.size > EXPORT_BATCH_MAX_BYTES)
    ) {
      onProgress?.(`Enviando anexos (${uploadedDocsCount}/${totalDocs})...`);
      await flushBatch();
    }

    batchEntries.push({ docKey: doc.docKey, filename: doc.filename, blob });
    batchBytes += blob.size;
  }

  if (batchEntries.length > 0) {
    onProgress?.(`Enviando anexos (${uploadedDocsCount}/${totalDocs})...`);
    await flushBatch();
  }

  onProgress?.(format === "zip" ? "Montando pacote ZIP..." : "Montando planilha Excel...");
  const finalRes = await authFetch(
    `${API_BASE}/balance-sheet/export-session/${encodeURIComponent(sessionId)}/finalize?format=${format}`,
    {
      method: "POST",
    }
  );
  if (!finalRes.ok) {
    throw new Error(await readExportErrorDetail(finalRes, `Erro ao gerar ${formatLabel}`));
  }

  const blob = await finalRes.blob();
  return { blob, uploadedDocsCount };
}

export async function exportBalanceSheetExcel(projectData: any): Promise<Blob> {
  const res = await authFetch(`${API_BASE}/balance-sheet/export-excel`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(projectData),
  });

  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao exportar planilha Excel (HTTP ${res.status}).`);
  }
  return res.blob();
}

export async function exportBalanceSheetZip(projectData: any): Promise<Blob> {
  const res = await authFetch(`${API_BASE}/balance-sheet/export-zip`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(projectData),
  });

  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao exportar pacote ZIP (HTTP ${res.status}).`);
  }
  return res.blob();
}

export interface SavedBalanceSheetMapSummary {
  id: string;
  company_name: string;
  cnpj: string;
  period: string;
  filename: string;
  source_mode: "STANDARD" | "DYWIDAG" | string;
  accounts_count: number;
  fichas_count: number;
  reconciled_count: number;
  created_at: string;
  updated_at: string;
  expires_at: string;
  extensions_count: number;
  hours_remaining: number;
  days_remaining: number;
}

export interface SavedBalanceSheetMapDetail extends SavedBalanceSheetMapSummary {
  payload: {
    metadata: BalanceSheetMetadata;
    accounts: BalanceSheetAccount[];
    fichas: Record<string, BalanceSheetFicha>;
    selectedAccountCode?: string;
    uploadedFilename?: string;
  };
}

export async function listSavedBalanceSheetMaps(): Promise<SavedBalanceSheetMapSummary[]> {
  const res = await authFetch(`${API_BASE}/balance-sheet/maps`, { cache: "no-store" });
  if (!res.ok) {
    throw new Error(`Erro ao listar mapas salvos (HTTP ${res.status}).`);
  }
  return res.json();
}

export async function getSavedBalanceSheetMap(mapId: string): Promise<SavedBalanceSheetMapDetail> {
  const res = await authFetch(`${API_BASE}/balance-sheet/maps/${encodeURIComponent(mapId)}`, {
    cache: "no-store",
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao carregar mapa salvo (HTTP ${res.status}).`);
  }
  return res.json();
}

export async function saveBalanceSheetMap(payload: {
  id?: string;
  metadata: BalanceSheetMetadata;
  accounts: BalanceSheetAccount[];
  fichas: Record<string, BalanceSheetFicha>;
  selectedAccountCode?: string;
  filename?: string;
}): Promise<SavedBalanceSheetMapSummary> {
  const res = await authFetch(`${API_BASE}/balance-sheet/maps`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao salvar mapa (HTTP ${res.status}).`);
  }
  return res.json();
}

export async function extendBalanceSheetMap(
  mapId: string,
  days: number = 3
): Promise<SavedBalanceSheetMapSummary & { extended_days: number }> {
  const res = await authFetch(`${API_BASE}/balance-sheet/maps/${encodeURIComponent(mapId)}/extend`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ days }),
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao prorrogar prazo do mapa (HTTP ${res.status}).`);
  }
  return res.json();
}

export async function deleteBalanceSheetMap(mapId: string): Promise<{ success: boolean; deleted_id: string }> {
  const res = await authFetch(`${API_BASE}/balance-sheet/maps/${encodeURIComponent(mapId)}`, {
    method: "DELETE",
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao excluir mapa (HTTP ${res.status}).`);
  }
  return res.json();
}

// ==============================================================================
// AUTENTICAÇÃO E GESTÃO DE USUÁRIOS (MULTI-USUÁRIO)
// ==============================================================================

export interface AuthUser {
  id: string;
  name: string;
  email: string;
  role: "ADMIN" | "ANALYST";
}

export interface UserManagementItem {
  id: string;
  name: string;
  email: string;
  role: "ADMIN" | "ANALYST";
  is_active: boolean;
  created_at: string;
}

export function getStoredAuthToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem("concilia_ai_token");
}

export function getStoredAuthUser(): AuthUser | null {
  if (typeof window === "undefined") return null;
  const raw = localStorage.getItem("concilia_ai_user");
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export function setStoredAuth(token: string, user: AuthUser) {
  if (typeof window === "undefined") return;
  localStorage.setItem("concilia_ai_token", token);
  localStorage.setItem("concilia_ai_user", JSON.stringify(user));
}

export function clearStoredAuth() {
  if (typeof window === "undefined") return;
  localStorage.removeItem("concilia_ai_token");
  localStorage.removeItem("concilia_ai_user");
}

export function getAuthHeaders(): Record<string, string> {
  const token = getStoredAuthToken();
  return token ? { "Authorization": `Bearer ${token}` } : {};
}

export async function authFetch(url: string, init?: RequestInit): Promise<Response> {
  const token = getStoredAuthToken();
  const headers = new Headers(init?.headers || {});
  if (token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const res = await fetch(url, { ...init, headers });
  if (res.status === 401 && typeof window !== "undefined") {
    clearStoredAuth();
    window.dispatchEvent(new Event("concilia-auth-expired"));
  }
  return res;
}

export async function loginUser(email: string, password: string): Promise<{ access_token: string; user: AuthUser }> {
  const res = await fetch(`${API_BASE}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });

  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || "Falha no login. Verifique e-mail e senha.");
  }

  const data = await res.json();
  setStoredAuth(data.access_token, data.user);
  return data;
}

export async function getMe(): Promise<AuthUser> {
  const res = await authFetch(`${API_BASE}/auth/me`);
  if (!res.ok) {
    clearStoredAuth();
    throw new Error("Sessão expirada.");
  }
  return res.json();
}

export async function listAllUsers(): Promise<UserManagementItem[]> {
  const res = await authFetch(`${API_BASE}/auth/users`);
  if (!res.ok) {
    const err = await res.text();
    throw new Error(err || "Erro ao listar usuários.");
  }
  return res.json();
}

export async function createNewUser(payload: {
  name: string;
  email: string;
  password: string;
  role: "ADMIN" | "ANALYST";
}): Promise<{ success: boolean; message: string; user: UserManagementItem }> {
  const res = await authFetch(`${API_BASE}/auth/users`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });

  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || "Erro ao cadastrar novo usuário.");
  }
  return res.json();
}

export async function updateUser(
  userId: string,
  payload: Partial<{ name: string; role: string; is_active: boolean; password: string }>
): Promise<{ success: boolean; message: string }> {
  const res = await authFetch(`${API_BASE}/auth/users/${userId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });

  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || "Erro ao atualizar usuário.");
  }
  return res.json();
}

export interface CompanyRoutineRunSummary {
  id: string;
  company_key: string;
  title: string;
  summary_text: string;
  created_at: string;
  updated_at: string;
  expires_at: string;
  extensions_count: number;
  hours_remaining: number;
  days_remaining: number;
}

export interface AccountingMappingRule {
  id: string;
  company_key: string;
  keyword: string;
  debit_account: string;
  credit_account: string;
  standard_history?: string;
  created_at?: string;
}

export async function listCompanyRuns(companyKey?: string): Promise<CompanyRoutineRunSummary[]> {
  const q = companyKey ? `?company_key=${encodeURIComponent(companyKey)}` : "";
  const res = await authFetch(`${API_BASE}/bank/companies/runs${q}`);
  if (!res.ok) return [];
  return res.json();
}

export async function getCompanyRun(runId: string): Promise<CompanyRoutineRunSummary & { payload: any }> {
  const res = await authFetch(`${API_BASE}/bank/companies/runs/${runId}`);
  if (!res.ok) throw new Error("Erro ao abrir sessão salva.");
  return res.json();
}

export async function saveCompanyRun(body: {
  id?: string;
  company_key: string;
  title: string;
  summary_text?: string;
  payload: any;
}): Promise<CompanyRoutineRunSummary> {
  const res = await authFetch(`${API_BASE}/bank/companies/runs`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error("Erro ao salvar sessão.");
  return res.json();
}

export async function extendCompanyRun(runId: string, days: number = 3): Promise<CompanyRoutineRunSummary & { extended_days: number }> {
  const res = await authFetch(`${API_BASE}/bank/companies/runs/${runId}/extend`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ days }),
  });
  if (!res.ok) throw new Error("Erro ao prorrogar prazo da sessão.");
  return res.json();
}

export async function deleteCompanyRun(runId: string): Promise<{ success: boolean }> {
  const res = await authFetch(`${API_BASE}/bank/companies/runs/${runId}`, { method: "DELETE" });
  if (!res.ok) throw new Error("Erro ao excluir sessão salva.");
  return res.json();
}

export async function listMappingRules(companyKey: string): Promise<AccountingMappingRule[]> {
  const res = await authFetch(`${API_BASE}/bank/companies/mapping-rules?company_key=${encodeURIComponent(companyKey)}`);
  if (!res.ok) return [];
  return res.json();
}

export async function createMappingRule(body: {
  company_key: string;
  keyword: string;
  debit_account: string;
  credit_account: string;
  standard_history?: string;
}): Promise<AccountingMappingRule> {
  const res = await authFetch(`${API_BASE}/bank/companies/mapping-rules`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error("Erro ao salvar regra De-Para.");
  return res.json();
}

export async function deleteMappingRule(ruleId: string): Promise<{ success: boolean }> {
  const res = await authFetch(`${API_BASE}/bank/companies/mapping-rules/${ruleId}`, { method: "DELETE" });
  if (!res.ok) throw new Error("Erro ao excluir regra De-Para.");
  return res.json();
}

export interface OnlineUser {
  id: string;
  name: string;
  email: string;
  role: string;
  current_module: string;
  last_seen_iso: string;
  seconds_ago: number;
}

export interface UserActivityLog {
  id: string;
  user_id: string;
  user_name: string;
  user_email: string;
  action: string;
  module: string;
  details: string;
  created_at: string;
}

export interface ActivityLogsResponse {
  online_users: OnlineUser[];
  today_summary: {
    user_id: string;
    user_name: string;
    user_email: string;
    actions_today: number;
    last_action_at: string;
  }[];
  users: { id: string; name: string; email: string; role: string; is_active: number }[];
  logs: UserActivityLog[];
}

export async function sendActivityHeartbeat(moduleName: string): Promise<{ online_count: number; online_users: OnlineUser[] }> {
  const res = await authFetch(`${API_BASE}/activity/heartbeat`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ module: moduleName }),
  });
  if (!res.ok) return { online_count: 1, online_users: [] };
  return res.json();
}

export async function getActivityLogs(params?: {
  userId?: string;
  module?: string;
  limit?: number;
}): Promise<ActivityLogsResponse> {
  const qs = new URLSearchParams();
  if (params?.userId && params.userId !== "ALL") qs.set("user_id", params.userId);
  if (params?.module && params.module !== "ALL") qs.set("module", params.module);
  if (params?.limit) qs.set("limit", String(params.limit));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  const res = await authFetch(`${API_BASE}/activity/logs${suffix}`);
  if (!res.ok) throw new Error("Erro ao carregar log de atividades.");
  return res.json();
}






export interface DocCompareCompetenceSummary {
  competence: string;
  payment_month: string;
  folha_count: number;
  razao_count: number;
  folha_total: number;
  razao_total: number;
  diferenca: number;
  conciliados: number;
  divergentes_valor: number;
  so_folha: number;
  so_razao: number;
  status: "OK" | "DIVERGENTE";
}

export interface DocCompareRow {
  competence: string;
  status: "CONCILIADO" | "DIVERGENCIA_VALOR" | "SO_DOC_A" | "SO_DOC_B";
  employee_folha: string;
  employee_razao: string;
  date_razao: string;
  history_razao: string;
  valor_folha: number;
  valor_razao: number;
  diferenca: number;
  observacao: string;
}

export interface DocCompareResult {
  preset: string;
  preset_label: string;
  doc_a_name: string;
  doc_b_name: string;
  doc_a_label: string;
  doc_b_label: string;
  summary: {
    competences_count: number;
    folha_count: number;
    razao_count: number;
    folha_total: number;
    razao_total: number;
    diferenca_total: number;
    conciliados: number;
    divergentes_valor: number;
    so_doc_a: number;
    so_doc_b: number;
    total_divergencias: number;
  };
  competences: DocCompareCompetenceSummary[];
  rows: DocCompareRow[];
}

export async function compareDocuments(
  fileA: File,
  fileB: File,
  preset = "folha_x_razao_salarios"
): Promise<DocCompareResult> {
  const form = new FormData();
  form.append("file_a", fileA);
  form.append("file_b", fileB);
  form.append("preset", preset);
  const res = await authFetch(`${API_BASE}/reconciliation/compare-documents`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao comparar documentos (HTTP ${res.status}).`);
  }
  return res.json();
}

export async function exportCompareDocumentsExcel(result: DocCompareResult): Promise<Blob> {
  const res = await authFetch(`${API_BASE}/reconciliation/compare-documents/export-excel`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(result),
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao exportar comparativo (HTTP ${res.status}).`);
  }
  return res.blob();
}

export interface ConsolidatedBalanceCompany {
  label: string;
  filename: string;
  rows_count: number;
  totals: Record<string, number>;
}

export interface ConsolidatedBalanceRow {
  code: string;
  classification: string;
  description: string;
  group: string;
  is_synthetic: boolean;
  status: "UNIFICADA" | "EXCLUSIVA";
  companies_count: number;
  companies: string[];
  initial: number;
  debit: number;
  credit: number;
  balance: number;
  nature: "D" | "C" | "-";
  by_company: Record<string, number>;
}

export interface BalanceConsolidationResult {
  companies: ConsolidatedBalanceCompany[];
  company_labels: string[];
  summary: {
    companies_count: number;
    total_accounts: number;
    unified_accounts: number;
    exclusive_accounts: number;
    total_initial: number;
    total_debit: number;
    total_credit: number;
  };
  group_totals: Array<{ label: string; value: number }>;
  groups: string[];
  rows: ConsolidatedBalanceRow[];
}

export async function consolidateBalanceFiles(files: File[]): Promise<BalanceConsolidationResult> {
  const form = new FormData();
  files.forEach((f) => form.append("files", f));
  const res = await authFetch(`${API_BASE}/audit/consolidate-balance`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao consolidar balanços (HTTP ${res.status}).`);
  }
  return res.json();
}

export async function exportBalanceConsolidationExcel(result: BalanceConsolidationResult): Promise<Blob> {
  const res = await authFetch(`${API_BASE}/audit/consolidate-balance/export-excel`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(result),
  });
  if (!res.ok) {
    const errText = await res.text();
    let detail = errText;
    try {
      const parsed = JSON.parse(errText);
      if (parsed.detail) detail = parsed.detail;
    } catch { }
    throw new Error(detail || `Erro ao exportar consolidação de balanço (HTTP ${res.status}).`);
  }
  return res.blob();
}
