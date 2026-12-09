/**
 * Every language the door can speak, in one place.
 *
 * Adding one is a single entry here: `Language` is derived from this list, so TypeScript then names
 * each copy map (`i18n.ts`, the door words in `SignIn.tsx`) that still needs the new language. The
 * backend keeps its own list (`app/schemas.py`, `Language`) and a number-word table
 * (`app/voice/numbers.py`) — both are keyed by the same code.
 */

export const LANGUAGES = [
  { code: 'hi', label: 'हिंदी', hint: 'Hindi', locale: 'hi-IN', html: 'hi', digits: 'Devanagari' },
  { code: 'mr', label: 'मराठी', hint: 'Marathi', locale: 'mr-IN', html: 'mr', digits: 'Devanagari' },
  { code: 'en', label: 'English', hint: 'English', locale: 'en-IN', html: 'en', digits: 'Latin' },
] as const;

export type Language = (typeof LANGUAGES)[number]['code'];

export type LanguageEntry = (typeof LANGUAGES)[number];

export function languageEntry(code: Language): LanguageEntry {
  const entry = LANGUAGES.find((option) => option.code === code);
  return entry ?? LANGUAGES[0];
}

/** The BCP-47 tag the phone's own speech engine expects. */
export function localeFor(code: Language): string {
  return languageEntry(code).locale;
}

export function htmlLangFor(code: Language): string {
  return languageEntry(code).html;
}

export type LanguageOption = { value: Language; label: string; hint: string };

/** The choice buttons, in the order the owner sees them. */
export const LANGUAGE_OPTIONS: LanguageOption[] = LANGUAGES.map(({ code, label, hint }) => ({
  value: code,
  label,
  hint,
}));
