import type { Language, TurnStatus } from './i18n';
import { deviceId } from './lib/device';
import { localeFor as localeForLanguage } from './lib/languages';

/** Every request carries this browser's id: the backend keeps one shop per device, no login. */
function apiFetch(input: string, init?: RequestInit): Promise<Response> {
  const headers: Record<string, string> = { 'X-Device-Id': deviceId() };
  new Headers(init?.headers).forEach((value, key) => {
    headers[key] = value;
  });
  return fetch(input, { ...init, headers, signal: init?.signal ?? AbortSignal.timeout?.(45000) });
}

export type Shop = {
  id: number;
  slug: string;
  name: string;
  owner_name: string;
  address: string;
  currency: string;
  preferred_language: string;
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

export type OrderItem = {
  product_name: string;
  quantity: number;
  unit: string;
  line_total_paise: number;
};

export type Order = {
  id: number;
  customer_name: string;
  status: 'placed' | 'ready' | 'delivered' | 'cancelled';
  total_paise: number;
  created_at: string;
  items: OrderItem[];
};

export type AuditEntry = {
  id: number;
  tool: string;
  status: string;
  summary: string;
  created_at: string;
};

export type RoutingModel = {
  provider: string;
  model: string;
  label: string;
  tasks: string[];
  configured: boolean;
  weight: number;
  calls_used: number;
  call_limit: number;
  tokens_used: number;
  token_limit: number;
  credits_used: number;
  credit_budget: number;
  avg_latency_ms: number;
  failures: number;
  status: 'healthy' | 'key_missing' | 'cooling' | 'exhausted' | 'idle';
};

export type RoutingCall = {
  provider: string;
  model: string;
  task: string;
  tokens_in: number;
  tokens_out: number;
  credits: number;
  latency_ms: number;
  ok: boolean;
  error_code: string | null;
  created_at: string;
};

export type Routing = {
  mode: 'mock' | 'live';
  strategy: string;
  resets_at: string;
  models: RoutingModel[];
  rules: { task: string; label: string; order: string[] }[];
  recent_calls: RoutingCall[];
  calls_today: number;
  credits_today: number;
  credit_budget: number;
  saved_ms_vs_baseline: number;
};

export type Dashboard = {
  range: 'day' | 'week';
  sales_count: number;
  sales_total_paise: number;
  purchases_total_paise: number;
  credit_total_paise: number;
  top_products: { product_name: string; quantity: number; total_paise: number }[];
  low_stock: { product_name: string; stock_qty: number; unit: string }[];
  orders_open: Order[];
  expiring: { product: string; days_left: number; stock_qty: number; unit: string; expires_on: string | null }[];
  reorder: { product: string; stock_qty: number; unit: string; per_day: number; suggest_qty: number; price_paise: number }[];
  stock_value_paise: number;
};

export type NextAction = 'followup' | 'command' | 'sleep';

export type Turn = {
  session_id: string;
  status: Exclude<TurnStatus, 'idle' | 'listening' | 'thinking' | 'speaking'>;
  reply: string;
  transcript: string;
  language: Language;
  tool: string | null;
  data: Record<string, unknown> | null;
  error_code: string | null;
  /** The question to speak after the reply, e.g. "Anything else?". */
  followup: string | null;
  /** What the app does once it has spoken: wait for an answer, wait for a command, or sleep. */
  next: NextAction;
  /** Set when the reply asks for a photo: capture a frame and POST it to /camera. */
  camera: CameraPurpose | null;
  /** Milliseconds per stage of the turn: speech, vision, total. */
  timings: Record<string, number> | null;
  /** What the agent did this turn: model, task, tool, memory and timings, shown in the trace panel. */
  trace: TraceInfo | null;
};

export type TraceInfo = {
  model: string | null;
  provider: string | null;
  task: string | null;
  latency_ms: number | null;
  fallbacks: string[];
  tool: string;
  status: string;
  memory: string;
  history: number;
  pending: string | null;
  /** The skill books the selector loaded for this turn, e.g. ["sale"]. */
  skills: string[];
  /** How many steps of a multi-intent turn are still waiting behind a confirmation. */
  queued: number;
  speech: string;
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
  return readJson<Meta>(await apiFetch('/api/meta'));
}

export async function fetchLedger(limit = 10): Promise<Ledger> {
  return readJson<Ledger>(await apiFetch(`/api/ledger?limit=${limit}`));
}

export async function fetchDashboard(range: 'day' | 'week' = 'day'): Promise<Dashboard> {
  return readJson<Dashboard>(await apiFetch(`/api/dashboard?range=${range}`));
}

export async function fetchOrders(): Promise<Order[]> {
  return readJson<Order[]>(await apiFetch('/api/orders'));
}

export async function fetchAudit(limit = 6): Promise<AuditEntry[]> {
  return readJson<AuditEntry[]>(await apiFetch(`/api/audit?limit=${limit}`));
}

export async function fetchRouting(): Promise<Routing> {
  return readJson<Routing>(await apiFetch('/api/routing'));
}

export async function sendCameraFrame(input: {
  sessionId: string;
  image: Blob;
  purpose: CameraPurpose;
  language: Language;
}): Promise<Turn> {
  const form = new FormData();
  form.set('purpose', input.purpose);
  form.set('language', input.language);
  form.set('image', input.image, 'frame.jpg');
  return readJson<Turn>(await apiFetch(`/api/sessions/${input.sessionId}/camera`, { method: 'POST', body: form }));
}

/**
 * What a photo is for: a shelf (catalogue), the notes (payment), or a supplier's card.
 * The server names the purpose in the reply; the app only sends the frame back.
 */
export type CameraPurpose = 'catalog' | 'cash' | 'supplier_card';

/** One thing the back office is waiting on: a supplier order, a khata reminder, the morning brief. */
export type InboxItem = {
  id: string;
  action: string;
  prompt: string;
  arguments: Record<string, unknown>;
  workflow_thread_id: string | null;
  created_at: string;
  expires_at: string;
};

export async function fetchInbox(): Promise<InboxItem[]> {
  // On hosts without a background worker the inbox poll itself drives the back
  // office; failures are non-fatal.
  try {
    await apiFetch('/api/backoffice/tick', { method: 'POST' });
  } catch {
    /* ignore */
  }
  return readJson<InboxItem[]>(await apiFetch('/api/backoffice/inbox'));
}

export async function answerInbox(id: string, approve: boolean): Promise<{ status: string; proposal_id: string }> {
  return readJson<{ status: string; proposal_id: string }>(
    await apiFetch(`/api/backoffice/inbox/${encodeURIComponent(id)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ approve, note: '' }),
    }),
  );
}

export async function startSession(language?: Language): Promise<Session> {
  const query = language ? `?language=${language}` : '';
  return readJson<Session>(await apiFetch(`/api/sessions${query}`, { method: 'POST' }));
}

/**
 * Resume after a reload. The session id lives in the browser, the setup progress lives on the
 * server (Postgres + Redis), so reopening the app continues the same conversation instead of
 * asking a half-stocked shop to start over.
 */
export async function resumeSession(sessionId: string): Promise<Session | null> {
  try {
    const response = await apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}`);
    return await readJson<Session>(response);
  } catch {
    // A stored id can point at a session the server has since dropped, or the server can be
    // unreachable for a moment. A fresh session is always safe, so never block the app on it.
    return null;
  }
}

export async function sendTurn(input: {
  sessionId: string;
  text?: string;
  audio?: Blob;
  language: Language;
  /** The camera frame that was showing: the flash vision model reads it before reasoning. */
  frame?: Blob;
  /** Labels MediaPipe already found on the phone, comma separated, as a hint for the vision model. */
  labels?: string[];
}): Promise<Turn> {
  const form = new FormData();
  form.set('language', input.language);
  if (input.text) form.set('text', input.text);
  if (input.audio) form.set('audio', input.audio, 'turn.webm');
  if (input.frame) form.set('image', input.frame, 'frame.jpg');
  if (input.labels?.length) form.set('labels', input.labels.slice(0, 8).join(', '));
  return readJson<Turn>(
    await apiFetch(`/api/sessions/${input.sessionId}/turn`, { method: 'POST', body: form }),
  );
}

export function localeFor(language: Language): string {
  return localeForLanguage(language);
}

export function formatPaise(paise: number, language: Language = 'en'): string {
  return new Intl.NumberFormat(localeFor(language), {
    style: 'currency',
    currency: 'INR',
    maximumFractionDigits: paise % 100 === 0 ? 0 : 2,
    minimumFractionDigits: 0,
  }).format(paise / 100);
}

export function formatCompactPaise(paise: number, language: Language = 'en'): string {
  const value = paise / 100;
  if (value >= 1000) {
    return new Intl.NumberFormat(localeFor(language), {
      style: 'currency',
      currency: 'INR',
      notation: 'compact',
      maximumFractionDigits: 1,
    }).format(value);
  }
  return formatPaise(paise, language);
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

/* ---------------------------------------------------------------------------------------------
   Login. One phone, one owner, one long session.
   ------------------------------------------------------------------------------------------- */

export type AuthDevice = {
  device_id: string;
  label: string;
  platform: string;
  created_at: string;
  last_seen_at: string;
  revoked_at: string | null;
};

/** What the server says about this phone before the app draws the counter. */
export type DeviceStatus = {
  known: boolean;
  revoked: boolean;
  has_owner: boolean;
  needs_choice: boolean;
  needs_registration: boolean;
  needs_login: boolean;
  shop_name?: string;
  owner_name?: string;
  language?: Language;
  secondary_language?: Language | null;
};

export type AuthStatus = {
  ok: boolean;
  device: DeviceStatus;
  signed_in: boolean;
  owner: { id: number; name: string; phone: string; role: string } | null;
  shop: { id: number; slug: string; name: string; owner_name: string; language: Language } | null;
  language: Language | null;
  secondary_language: Language | null;
  expires_at: string | null;
  devices: AuthDevice[];
};

/** A refusal with a code the screen can act on (`weak_pin`, `invalid_credentials`, `locked`…). */
export class AuthError extends Error {
  code: string;

  constructor(code: string, message: string) {
    super(message);
    this.code = code;
  }
}

async function authJson<T>(response: Response): Promise<T> {
  const body = await response.json().catch(() => ({}));
  const error = response.ok ? null : body?.error ?? body?.detail?.error ?? null;
  if (error || !response.ok) {
    throw new AuthError(error?.code ?? 'error', error?.message ?? 'Something went wrong.');
  }
  if (body?.ok === false) {
    throw new AuthError(body?.error?.code ?? 'error', body?.error?.message ?? 'Something went wrong.');
  }
  return body as T;
}

function postAuth(path: string, body: unknown = {}): Promise<Response> {
  return apiFetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

export async function fetchAuthStatus(): Promise<AuthStatus> {
  return authJson<AuthStatus>(await apiFetch('/api/auth/status'));
}

export async function startSignUp(): Promise<{ token: string; step: string }> {
  return authJson<{ token: string; step: string }>(await postAuth('/api/auth/register/start'));
}

export async function saveSignUpDetails(input: {
  token: string;
  name?: string;
  phone?: string;
  language?: Language;
  secondary_language?: Language | null;
}): Promise<{ step: string; phone_digits: string[] | null }> {
  return authJson<{ step: string; phone_digits: string[] | null }>(
    await postAuth('/api/auth/register/details', input),
  );
}

export async function finishSignUp(input: {
  token: string;
  pin: string;
  shop_name?: string;
}): Promise<AuthStatus> {
  await authJson<unknown>(await postAuth('/api/auth/register/finish', input));
  return fetchAuthStatus();
}

export async function signIn(phone: string, pin: string): Promise<AuthStatus> {
  await authJson<unknown>(await postAuth('/api/auth/login', { phone, pin }));
  return fetchAuthStatus();
}

/** "Is this number already a shop?" — the door shows the PIN pad only when it is. */
export type PhoneStatus = {
  exists: boolean;
  owner_name?: string | null;
  shop_name?: string | null;
  language?: Language | null;
};

export async function lookupPhone(phone: string): Promise<PhoneStatus> {
  return authJson<PhoneStatus>(await postAuth('/api/auth/phone', { phone }));
}

/** The same question asked by ear: one recording in, the digits the owner said back. */
/** The door's ear for digits: the mobile number and the PIN both arrive as four to ten digits. */
export async function readDigitsByVoice(
  audio: Blob,
  language: Language,
): Promise<{ digits: string; heard: string }> {
  const form = new FormData();
  form.set('language', language);
  form.set('audio', audio, audio.type.includes('wav') ? 'number.wav' : 'number.webm');
  const response = await apiFetch('/api/auth/phone/voice', { method: 'POST', body: form });
  const body = await authJson<{ digits?: string; heard?: string }>(response);
  return { digits: body.digits ?? '', heard: body.heard ?? '' };
}

/** The door's ear for a spoken answer that is words, not digits: the language, the name. */
export async function hearAnswer(audio: Blob, language: Language): Promise<string> {
  const form = new FormData();
  form.set('language', language);
  form.set('audio', audio, audio.type.includes('wav') ? 'answer.wav' : 'answer.webm');
  const response = await apiFetch('/api/auth/hear', { method: 'POST', body: form });
  const body = await authJson<{ text?: string }>(response);
  return (body.text ?? '').trim();
}

export async function signOut(): Promise<void> {
  await postAuth('/api/auth/logout').catch(() => undefined);
}

export async function changePin(currentPin: string, newPin: string): Promise<void> {
  await authJson<unknown>(await postAuth('/api/auth/pin', { current_pin: currentPin, new_pin: newPin }));
}

export async function saveLanguage(
  language: Language,
  secondary: Language | null,
): Promise<void> {
  await authJson<unknown>(
    await postAuth('/api/auth/language', { language, secondary_language: secondary }),
  );
}

export async function revokeDevice(deviceIdToRevoke: string): Promise<void> {
  await authJson<unknown>(await postAuth(`/api/auth/devices/${encodeURIComponent(deviceIdToRevoke)}/revoke`));
}
