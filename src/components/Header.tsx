import { htmlLang, type Copy, type Language } from '../i18n';
import type { Meta } from '../api';

type Props = {
  copy: Copy;
  meta: Meta | null;
  language: Language;
  onLanguageChange: (language: Language) => void;
  speechEnabled: boolean;
  speechSupported: boolean;
  onToggleSpeech: () => void;
};

const OPTIONS: { value: Language; label: string }[] = [
  { value: 'hi', label: 'हिंदी' },
  { value: 'mr', label: 'मराठी' },
  { value: 'en', label: 'English' },
];

export function Header({ copy, meta, language, onLanguageChange, speechEnabled, speechSupported, onToggleSpeech }: Props) {
  return (
    <header className="site-header">
      <div className="shell site-header__inner">
        <div className="brand">
          <span className="brand__mark" aria-hidden="true">
            म
          </span>
          <div>
            <div className="brand__name">Meghna</div>
            <div className="brand__tagline">{copy.brandTagline}</div>
          </div>
        </div>

        <div className="header-controls">
          <span className="mode-chip" data-mode={meta?.mode ?? 'mock'}>
            <span className="mode-chip__dot" aria-hidden="true" />
            {meta ? (meta.mode === 'live' ? copy.modeLive : copy.modeMock) : '—'}
            {meta && meta.mode === 'live' ? ` · ${meta.reasoning_provider}` : null}
          </span>

          <div className="lang-switch" role="group" aria-label={copy.languageLabel}>
            {OPTIONS.map((option) => (
              <button
                key={option.value}
                type="button"
                lang={htmlLang[option.value]}
                aria-pressed={language === option.value}
                onClick={() => onLanguageChange(option.value)}
              >
                {option.label}
              </button>
            ))}
          </div>

          <button
            type="button"
            className="ghost-button"
            aria-pressed={speechEnabled}
            onClick={onToggleSpeech}
            disabled={!speechSupported}
            title={speechSupported ? undefined : copy.micUnsupported}
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path
                d="M11 5 6 9H3v6h3l5 4V5Z"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinejoin="round"
              />
              {speechEnabled ? (
                <path d="M15.5 8.5a5 5 0 0 1 0 7M18.5 6a9 9 0 0 1 0 12" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
              ) : (
                <path d="m16 9 5 6M21 9l-5 6" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
              )}
            </svg>
            {speechEnabled ? copy.speakingOn : copy.speakingOff}
          </button>
        </div>
      </div>
    </header>
  );
}
