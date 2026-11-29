import type { Copy, Language } from '../i18n';

const LANGUAGES: { id: Language; label: string }[] = [
  { id: 'hi', label: 'हिंदी' },
  { id: 'mr', label: 'मराठी' },
  { id: 'en', label: 'English' },
];

type Props = {
  copy: Copy;
  language: Language;
  onLanguage: (language: Language) => void;
  sound: boolean;
  onSound: (on: boolean) => void;
  shopName: string | null;
};

export function Header({ copy, language, onLanguage, sound, onSound, shopName }: Props) {
  return (
    <header className="masthead">
      <div className="brand">
        <span className="brand-mark" aria-hidden="true">
          म
        </span>
        <div>
          <p className="brand-name">Meghna</p>
          <p className="brand-tag">{shopName ?? copy.brandTagline}</p>
        </div>
      </div>
      <div className="mast-actions">
        <div className="lang-switch" role="group" aria-label={copy.languageLabel}>
          {LANGUAGES.map((entry) => (
            <button
              key={entry.id}
              type="button"
              className="lang-btn"
              aria-pressed={language === entry.id}
              onClick={() => onLanguage(entry.id)}
            >
              {entry.label}
            </button>
          ))}
        </div>
        <button
          type="button"
          className="sound-btn"
          aria-pressed={sound}
          onClick={() => onSound(!sound)}
        >
          {sound ? (
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
              <path d="M4 9v6h4l5 4V5L8 9H4z" strokeLinejoin="round" />
              <path d="M16.5 8.5a5 5 0 0 1 0 7M19 6a8.5 8.5 0 0 1 0 12" strokeLinecap="round" />
            </svg>
          ) : (
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
              <path d="M4 9v6h4l5 4V5L8 9H4z" strokeLinejoin="round" />
              <path d="M17 9.5l4 5M21 9.5l-4 5" strokeLinecap="round" />
            </svg>
          )}
          <span>{sound ? copy.soundOn : copy.soundOff}</span>
        </button>
      </div>
    </header>
  );
}
