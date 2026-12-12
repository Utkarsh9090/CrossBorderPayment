export type UserRole = "maker" | "checker" | "admin" | "auditor";

export interface User {
  id: string;
  org_id: string;
  email: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
}

export interface Organization {
  id: string;
  name: string;
  base_currency: string;
}

export interface TokenResponse {
  access_token: string;
  refresh_token: string;
  token_type: string;
  user: User;
  organization: Organization;
}

export interface VendorBankAccount {
  id: string;
  masked_account: string;
  account_last4: string;
  swift_bic: string;
  bank_name: string;
  currency: string;
  verified_at: string | null;
  is_active: boolean;
}

export interface Vendor {
  id: string;
  org_id: string;
  name: string;
  country: string;
  tax_id: string | null;
  default_currency: string;
  status: string;
  created_at: string;
  bank_accounts: VendorBankAccount[];
}

export interface ValidationResult {
  id: string;
  check_type: string;
  result: "pass" | "warn" | "fail";
  reason: string;
  acknowledged_by: string | null;
  acknowledged_at: string | null;
  checked_at: string;
}

export interface Invoice {
  id: string;
  org_id: string;
  vendor_id: string | null;
  vendor_name: string | null;
  invoice_number: string | null;
  issue_date: string | null;
  due_date: string | null;
  amount_minor: number | null;
  currency: string | null;
  status: string;
  file_name: string;
  content_type: string;
  file_sha256: string;
  extracted_vendor_name: string | null;
  extracted_bank_masked: {
    iban_or_account_masked: string | null;
    swift_bic: string | null;
    bank_name: string | null;
  } | null;
  extraction_json: Record<string, unknown> | null;
  confidence_json: Record<string, number> | null;
  selected_quote_id: string | null;
  version: number;
  created_at: string;
  updated_at: string;
  validation_results: ValidationResult[];
}

export interface FXQuote {
  id: string;
  invoice_id: string;
  provider: string;
  provider_quote_id: string | null;
  source_amount_minor: number;
  source_currency: string;
  target_amount_minor: number;
  target_currency: string;
  rate: string;
  mid_rate: string;
  spread_bps: number;
  fee_minor: number;
  total_cost_minor: number;
  baseline_bank_cost_minor: number;
  savings_vs_bank_minor: number;
  estimated_arrival_hours: number;
  estimated_arrival: string;
  expires_at: string;
  recommended: boolean;
  recommendation_reason: string;
}

export interface ApprovalDetail {
  id: string;
  org_id: string;
  invoice_id: string;
  invoice_number: string | null;
  invoice_status: string;
  vendor_name: string | null;
  vendor_country: string | null;
  masked_bank_account: string | null;
  swift_bic: string | null;
  bank_name: string | null;
  requested_by: string;
  decided_by: string | null;
  decision: string;
  reason: string | null;
  decided_at: string | null;
  expires_at: string;
  created_at: string;
  quote: {
    id: string;
    provider: string;
    source_amount_minor: number;
    source_currency: string;
    target_amount_minor: number;
    target_currency: string;
    rate: string;
    mid_rate: string;
    spread_bps: number;
    fee_minor: number;
    total_cost_minor: number;
    estimated_arrival: string;
    expires_at: string;
  };
  validation_results: ValidationResult[];
}

export interface Payment {
  id: string;
  org_id: string;
  invoice_id: string;
  quote_id: string;
  provider: string;
  provider_payment_id: string | null;
  status: string;
  idempotency_key: string;
  amount_minor: number;
  currency: string;
  target_amount_minor: number;
  target_currency: string;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface PaymentEvent {
  id: string;
  payment_id: string;
  event_type: string;
  provider_event_id: string;
  payload: Record<string, unknown>;
  occurred_at: string;
}

export interface LedgerEntry {
  id: string;
  account_id: string;
  account_code: string;
  account_name: string;
  direction: "debit" | "credit";
  amount_minor: number;
  currency: string;
}

export interface LedgerTransaction {
  id: string;
  reference_type: string;
  reference_id: string;
  description: string;
  posted_at: string;
  entries: LedgerEntry[];
}

export interface TrialBalanceRow {
  account_code: string;
  account_name: string;
  account_type: string;
  currency: string;
  debit_minor: number;
  credit_minor: number;
  net_minor: number;
}

export interface ReconciliationItem {
  invoice_id: string;
  invoice_number: string | null;
  invoice_status: string;
  invoice_amount_minor: number | null;
  invoice_currency: string | null;
  payment_id: string | null;
  payment_status: string | null;
  provider: string | null;
  status: string;
  difference_minor: number;
  note: string | null;
  updated_at: string;
}

export interface ReconciliationSummary {
  matched: ReconciliationItem[];
  unmatched: ReconciliationItem[];
  exceptions: ReconciliationItem[];
}

export interface DashboardSummary {
  base_currency: string;
  pending_approvals_count: number;
  in_flight_payments_count: number;
  failed_payments_count: number;
  delivered_payments_count: number;
  needs_review_invoices_count: number;
  total_settled_base_minor: number;
  total_fees_base_minor: number;
  total_fx_spread_base_minor: number;
  recent_activity: {
    id: string;
    action: string;
    entity_type: string;
    entity_id: string;
    actor_id: string | null;
    created_at: string;
  }[];
}

export interface AuditLogEntry {
  id: string;
  org_id: string;
  actor_id: string | null;
  action: string;
  entity_type: string;
  entity_id: string;
  before_json: Record<string, unknown> | null;
  after_json: Record<string, unknown> | null;
  ip: string | null;
  prev_hash: string | null;
  hash: string | null;
  created_at: string;
}
