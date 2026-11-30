import { useEffect, useState } from 'react';
import { type Language } from '../i18n';
import { copy as COPY } from '../i18n';
import { RoutingPanel } from './RoutingPanel';

const TITLE: Record<Language, { heading: string; hint: string }> = {
  hi: { heading: 'कौन सा मॉडल कितना चला', hint: 'हर 15 सेकंड में ताज़ा होता है' },
  mr: { heading: 'कोणते मॉडेल किती चालले', hint: 'दर १५ सेकंदांनी ताजे होते' },
  en: { heading: 'Which model did what', hint: 'Refreshes every 15 seconds' },
};

/** The model-usage page, kept off the shop screen so the counter stays one button. */
export function ModelUsagePage() {
  const [language, setLanguage] = useState<Language>('hi');
  const [refreshKey, setRefreshKey] = useState(0);

  useEffect(() => {
    const timer = window.setInterval(() => setRefreshKey((value) => value + 1), 15000);
    return () => window.clearInterval(timer);
  }, []);

  const copy = COPY[language];
  const title = TITLE[language];

  return (
    <main className="usage-page">
      <header className="usage-head">
        <div>
          <h1>{title.heading}</h1>
          <p>{title.hint}</p>
        </div>
        <nav className="usage-nav">
          <a href="/">← {copy.orbName}</a>
          <label>
            <span className="visually-hidden">{copy.languageLabel}</span>
            <select value={language} onChange={(event) => setLanguage(event.target.value as Language)}>
              <option value="hi">हिंदी</option>
              <option value="mr">मराठी</option>
              <option value="en">English</option>
            </select>
          </label>
        </nav>
      </header>
      <RoutingPanel copy={copy} language={language} refreshKey={refreshKey} />
    </main>
  );
}
