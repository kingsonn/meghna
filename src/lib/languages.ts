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

/**
 * Each language's name as it is written inside a sentence spoken in another language: English copy
 * says "Marathi", Hindi copy says "मराठी", Marathi copy says "इंग्रजी".
 */
const NAMES: Record<Language, Record<Language, string>> = {
  hi: { hi: 'हिंदी', mr: 'मराठी', en: 'अंग्रेज़ी' },
  mr: { hi: 'हिंदी', mr: 'मराठी', en: 'इंग्रजी' },
  en: { hi: 'Hindi', mr: 'Marathi', en: 'English' },
};

/** One language's name in the language the sentence is spoken in. */
export function languageName(said: Language, named: Language): string {
  return NAMES[said][named];
}

/**
 * The languages still on offer, written into the sentence: "मराठी या अंग्रेज़ी", "Hindi or English".
 * The door drops the first language from its second question, so this is built from what is left
 * rather than from a fixed list of three.
 */
export function languageNames(said: Language, onOffer: readonly Language[]): string {
  const names = onOffer.map((code) => languageName(said, code));
  if (names.length < 2) return names.join('');
  const glue = said === 'en' ? 'or' : said === 'mr' ? 'की' : 'या';
  return `${names.slice(0, -1).join(', ')} ${glue} ${names[names.length - 1]}`;
}

export type LanguageOption = { value: Language; label: string; hint: string };

/** The choice buttons, in the order the owner sees them. */
export const LANGUAGE_OPTIONS: LanguageOption[] = LANGUAGES.map(({ code, label, hint }) => ({
  value: code,
  label,
  hint,
}));

/**
 * How each language is said, in the three languages the door speaks.
 *
 * A closed choice of three: the door asks "Hindi, Marathi or English?" and hears one of those names
 * back, so the names themselves are the whole vocabulary. Speech arrives in Devanagari for Hindi and
 * Marathi and in Latin for English, so both spellings of each name are listed.
 */
const SPOKEN: Record<Language, readonly string[]> = {
  hi: ['हिंदी', 'हिन्दी', 'हिंदी', 'hindi', 'हिंदी भाषा'],
  mr: ['मराठी', 'मराठी', 'marathi', 'मराठी भाषा'],
  en: ['अंग्रेज़ी', 'अंग्रेजी', 'इंग्लिश', 'इंग्रजी', 'english', 'अंग्रेज़ी भाषा'],
};

/** The language named in what the owner said, or null when no name was in it. */
export function matchSpokenLanguage(text: string): Language | null {
  const said = text.toLowerCase();
  let best: { code: Language; at: number } | null = null;
  for (const { code } of LANGUAGES) {
    for (const name of SPOKEN[code]) {
      const at = said.indexOf(name);
      if (at < 0) continue;
      // Two names in one breath ("Hindi, English"): the first one said is the answer.
      if (!best || at < best.at) best = { code, at };
    }
  }
  return best?.code ?? null;
}

/**
 * A digit run as it is read back to the owner. Hindi and Marathi are written in Devanagari numerals
 * so the voice says "नौ आठ सात" instead of spelling out Latin digits.
 */
export function spokenDigits(digits: string, code: Language): string {
  const devanagari = languageEntry(code).digits === 'Devanagari';
  const map = '०१२३४५६७८९';
  return digits
    .split('')
    .map((digit) => (devanagari && /\d/.test(digit) ? map[Number(digit)] : digit))
    .join(' ');
}

