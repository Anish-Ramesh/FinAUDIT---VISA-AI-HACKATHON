export const STANDARDS = ['General Transaction', 'GDPR', 'Visa CEDP', 'AML / FATF', 'PCI DSS', 'Basel II / III'];

export const STANDARD_INFO = {
  'General Transaction': 'Data-quality baseline across 8 dimensions (30 rules)',
  GDPR: 'EU personal-data principles: purpose, minimisation, retention',
  'Visa CEDP': 'Card data handling and transaction-data completeness',
  'AML / FATF': 'KYC, source of funds, traceability (FATF R.10/11/16)',
  'PCI DSS': 'Prohibited storage of CVV, PAN and track data',
  'Basel II / III': 'BCBS 239 risk-data accuracy, integrity and timeliness',
};

export const fmt = (v, d = 1) => (v === null || v === undefined || Number.isNaN(v) ? '—' : Number(v).toFixed(d).replace(/\.0+$/, ''));

export const ruleLabel = (key) => key.replace(/^(completeness|validity|accuracy|uniqueness|consistency|timeliness|integrity|security|gdpr|visa|aml|pci|basel)_/, '').replace(/_/g, ' ');

export const cap = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);

export function scoreTone(score) {
  if (score === null || score === undefined) return 'na';
  if (score >= 90) return 'pass';
  if (score >= 70) return 'warn';
  return 'fail';
}

export const toneVar = (tone) => ({ pass: 'var(--pass)', warn: 'var(--warn)', fail: 'var(--fail)', na: 'var(--na)' }[tone]);

export function ruleStatus(r) {
  if (r.assessable === false) return 'na';
  return r.passed ? 'pass' : 'fail';
}

export const STATUS_LABEL = { pass: 'Pass', fail: 'Fail', na: 'Not assessable' };

export const EVIDENCE_LABEL = {
  name: 'Column name',
  value: 'Value detector',
  'name+value': 'Name + value',
  mapping: 'Analyst mapping',
  'mapping+value': 'Mapping + value',
  none: 'No evidence',
};

export const CONCEPT_LABEL = {
  identifier: 'Identifier', amount: 'Amount', temporal: 'Event time', currency: 'Currency', country: 'Country',
  address: 'Address', kyc_strict: 'KYC id', pii: 'Personal data', pan: 'Card number', cvv: 'CVV', track: 'Track data',
  masked: 'Masked/token', consent: 'Lawful basis', retention: 'Retention', audit: 'Audit trail',
  source_of_funds: 'Source of funds', account_link: 'Account link', trace: 'Trace id', fraud: 'Fraud signal',
  ledger: 'Ledger', status: 'Status', lei: 'LEI', free_text: 'Free text', txn_type: 'Txn type',
  transaction_id: 'Transaction id',
};

export const MAPPABLE = ['identifier', 'transaction_id', 'amount', 'temporal', 'currency', 'country', 'address',
  'kyc_strict', 'pii', 'source_of_funds', 'account_link', 'audit', 'consent', 'retention', 'status', 'lei',
  'free_text', 'txn_type', 'ledger', 'trace', 'fraud', 'pan', 'cvv'];

export const FLAG_LABEL = {
  raw_pan: 'Raw PAN', cvv: 'CVV', track_data: 'Track data', special_category: 'Special category', credential: 'Credential',
  pii_in_text: 'PII in text',
};

export function timeAgo(iso) {
  const d = new Date(iso);
  const s = (Date.now() - d.getTime()) / 1000;
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return d.toLocaleDateString();
}

export function downloadJSON(obj, filename) {
  const blob = new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
