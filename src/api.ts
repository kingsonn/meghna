import type { Language, TurnStatus } from './i18n';

export type Shop = {
  id: number;
  slug: string;
  name: string;
  owner_name: string;
  address: string;
  currency: string;
};

export type ShopInfo = {
  name: string;
  owner_name: string;
  address: string;
  product_count: number;
  customer_count: number;
  today_sales_count: number;
  today_total_paise: number;
  low_stock_count: number;
  customer_credit_paise: number;
};

export type Meta = {
  mode: 'mock' | 'live';
  reasoning_provider: string;
  speech_provider: string;
  inference_provider: string;
  languages: Language[];
  shop: Shop;
  shop_info: ShopInfo;
};

export type Sale = {
  id: number;
  product_name: string;
  quantity: number;
  unit: string;
  unit_price_paise: number;
  total_paise: number;
  payment_mode: 'cash' | 'upi' | 'credit';
  customer_name: string | null;
  created_at: string;
};

export type Ledger = {
  shop: Shop;
  today: { count: number; total_paise: number };
  recent: Sale[];
};

export type Dashboard = {
  range: 'day' | 'week';
  sales_count: number;
  sales_total_paise: number;
  purchases_total_paise: number;
  credit_total_paise: number;
  top_products: { product_name: string; quantity: number; total_paise: number }[];
  low_stock: { product_name: string; stock_qty: number; unit: string }[];
};

export type Turn = {
  session_id: string;
  status: Exclude<TurnStatus, 'idle' | 'listening' | 'thinking'>;
  reply: string;
  transcript: string;
  language: Language;
  tool: string | null;
  data: Record<string, unknown> | null;
  error_code: string | null;
};

export type Session = { session_id: string; shop: Shop; language: Language };

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

async function readJson<T>(response: Response): Promise<T> {
  const text = await response.text();
  const body = text ? (JSON.parse(text) as unknown) : null;
  if (!response.ok) {
    const detail =
      body && typeof body === 'object' && 'detail' in body && typeof body.detail === 'string'
        ? body.detail
        : `Request failed (${response.status})`;
    throw new ApiError(detail, response.status);
  }
  return body as T;
}

export async function fetchMeta(): Promise<Meta> {
  return readJson<Meta>(await fetch('/api/meta'));
}

export async function fetchLedger(limit = 8): Promise<Ledger> {
  return readJson<Ledger>(await fetch(`/api/ledger?limit=${limit}`));
}

export async function fetchDashboard(range: 'day' | 'week' = 'day'): Promise<Dashboard> {
  return readJson<Dashboard>(await fetch(`/api/dashboard?range=${range}`));
}

export async function scanInvoice(input: {
  sessionId: string;
  image: File;
  language: Language;
}): Promise<Turn> {
  const form = new FormData();
  form.set('language', input.language);
  form.set('image', input.image, input.image.name || 'invoice.jpg');
  return readJson<Turn>(
    await fetch(`/api/sessions/${input.sessionId}/invoice`, { method: 'POST', body: form }),
  );
}

export async function startSession(language: Language): Promise<Session> {
  return readJson<Session>(await fetch(`/api/sessions?language=${language}`, { method: 'POST' }));
}

export async function sendTurn(input: {
  sessionId: string;
  text?: string;
  audio?: Blob;
  language: Language;
}): Promise<Turn> {
  const form = new FormData();
  form.set('language', input.language);
  if (input.text) form.set('text', input.text);
  if (input.audio) form.set('audio', input.audio, 'turn.webm');
  return readJson<Turn>(
    await fetch(`/api/sessions/${input.sessionId}/turn`, { method: 'POST', body: form }),
  );
}

const LOCALES: Record<Language, string> = { hi: 'hi-IN', mr: 'mr-IN', en: 'en-IN' };

export function localeFor(language: Language): string {
  return LOCALES[language];
}

export function formatPaise(paise: number, language: Language = 'en'): string {
  return new Intl.NumberFormat(localeFor(language), {
    style: 'currency',
    currency: 'INR',
    maximumFractionDigits: paise % 100 === 0 ? 0 : 2,
    minimumFractionDigits: 0,
  }).format(paise / 100);
}

export function formatTime(iso: string, language: Language): string {
  const date = new Date(iso);
  const tag = localeFor(language);
  const time = new Intl.DateTimeFormat(tag, { hour: '2-digit', minute: '2-digit' }).format(date);
  const today = new Date();
  const sameDay =
    date.getFullYear() === today.getFullYear() &&
    date.getDate() === today.getDate() &&
    date.getMonth() === today.getMonth();
  if (sameDay) return time;
  const day = new Intl.DateTimeFormat(tag, { day: 'numeric', month: 'short' }).format(date);
  return `${day} · ${time}`;
}
