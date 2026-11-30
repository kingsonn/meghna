/**
 * This browser's shop key. No login in the prototype: the id is minted once per device and kept
 * in localStorage, and the backend creates a brand-new shop for an id it has not seen. Everything
 * after that — stock, sales, khata, ledger — is written to Postgres under that shop.
 */

const KEY = 'meghna.device';

export function deviceId(): string {
  try {
    const stored = window.localStorage.getItem(KEY);
    if (stored) return stored;
    const minted =
      typeof crypto !== 'undefined' && 'randomUUID' in crypto
        ? crypto.randomUUID()
        : `dev-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
    window.localStorage.setItem(KEY, minted);
    return minted;
  } catch {
    return 'device-storage-blocked';
  }
}
