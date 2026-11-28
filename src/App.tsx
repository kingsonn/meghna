import { useCallback, useEffect, useRef, useState } from 'react';
import {
  ApiError,
  fetchDashboard,
  fetchLedger,
  fetchMeta,
  scanInvoice,
  sendTurn,
  startSession,
  type Dashboard,
  type Ledger,
  type Meta,
  type Turn,
} from './api';
import { DashboardPanel } from './components/DashboardPanel';
import { Header } from './components/Header';
import { LedgerPanel } from './components/LedgerPanel';
import { VoiceStage } from './components/VoiceStage';
import { copy as strings, htmlLang, type Language, type TurnStatus } from './i18n';
import { useSpeech } from './lib/speech';

export default function App() {
  const [language, setLanguage] = useState<Language>('hi');
  const [meta, setMeta] = useState<Meta | null>(null);
  const [metaFailed, setMetaFailed] = useState(false);
  const [ledger, setLedger] = useState<Ledger | null>(null);
  const [ledgerState, setLedgerState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [dashboard, setDashboard] = useState<Dashboard | null>(null);
  const [dashboardState, setDashboardState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [dashboardRange, setDashboardRange] = useState<'day' | 'week'>('day');
  const [scanning, setScanning] = useState(false);
  const [turn, setTurn] = useState<Turn | null>(null);
  const [status, setStatus] = useState<TurnStatus>('idle');
  const [busy, setBusy] = useState(false);
  const sessionRef = useRef<string | null>(null);
  const { speak, stop, enabled, setEnabled, supported } = useSpeech();
  const c = strings[language];

  useEffect(() => {
    document.documentElement.lang = htmlLang[language];
  }, [language]);

  const loadLedger = useCallback(async () => {
    setLedgerState('loading');
    try {
      setLedger(await fetchLedger());
      setLedgerState('ready');
    } catch {
      setLedgerState('error');
    }
  }, []);

  const loadMeta = useCallback(() => {
    fetchMeta()
      .then((value) => {
        setMeta(value);
        setMetaFailed(false);
      })
      .catch(() => setMetaFailed(true));
  }, []);

  const loadDashboard = useCallback(async (range: 'day' | 'week') => {
    setDashboardState('loading');
    try {
      setDashboard(await fetchDashboard(range));
      setDashboardState('ready');
    } catch {
      setDashboardState('error');
    }
  }, []);

  useEffect(() => {
    loadMeta();
    void loadLedger();
  }, [loadMeta, loadLedger]);

  useEffect(() => {
    void loadDashboard(dashboardRange);
  }, [dashboardRange, loadDashboard]);

  const ensureSession = useCallback(async () => {
    if (sessionRef.current) return sessionRef.current;
    const session = await startSession(language);
    sessionRef.current = session.session_id;
    return session.session_id;
  }, [language]);

  const runTurn = useCallback(
    async (input: { text?: string; audio?: Blob }) => {
      if (busy) return;
      setBusy(true);
      stop();
      setStatus(input.audio ? 'listening' : 'thinking');

      const attempt = async () => {
        const sessionId = await ensureSession();
        setStatus('thinking');
        return sendTurn({ sessionId, text: input.text, audio: input.audio, language });
      };

      try {
        let result: Turn;
        try {
          result = await attempt();
        } catch (error) {
          // Any failed turn may mean the server no longer holds this session, so drop the cached
          // id and try once more with a fresh one. A second failure reports the original error.
          sessionRef.current = null;
          try {
            result = await attempt();
          } catch {
            throw error;
          }
        }
        setTurn(result);
        setStatus(result.status);
        speak(result.reply, result.language);
        void loadLedger();
        if (result.status === 'saved') {
          loadMeta();
          void loadDashboard(dashboardRange);
        }
      } catch (error) {
        const message = error instanceof ApiError ? error.message : c.startFailed;
        setTurn({
          session_id: sessionRef.current ?? '',
          status: 'error',
          reply: message,
          transcript: input.text ?? '',
          language,
          tool: null,
          data: null,
          error_code: error instanceof ApiError ? 'request_failed' : 'network_error',
        });
        setStatus('error');
        speak(message, language);
      } finally {
        setBusy(false);
      }
    },
    [busy, c.startFailed, dashboardRange, ensureSession, language, loadDashboard, loadLedger, loadMeta, speak, stop],
  );

  const runInvoiceScan = useCallback(
    async (file: File) => {
      if (busy) return;
      setBusy(true);
      setScanning(true);
      stop();
      setStatus('thinking');

      const attempt = async () => {
        const sessionId = await ensureSession();
        return scanInvoice({ sessionId, image: file, language });
      };

      try {
        let result: Turn;
        try {
          result = await attempt();
        } catch (error) {
          sessionRef.current = null;
          try {
            result = await attempt();
          } catch {
            throw error;
          }
        }
        setTurn(result);
        setStatus(result.status);
        speak(result.reply, result.language);
        if (result.status === 'saved') {
          void loadLedger();
          loadMeta();
          void loadDashboard(dashboardRange);
        }
      } catch (error) {
        const message = error instanceof ApiError ? error.message : c.invoiceFailed;
        setTurn({
          session_id: sessionRef.current ?? '',
          status: 'error',
          reply: message,
          transcript: '',
          language,
          tool: null,
          data: null,
          error_code: error instanceof ApiError ? 'request_failed' : 'network_error',
        });
        setStatus('error');
        speak(message, language);
      } finally {
        setScanning(false);
        setBusy(false);
      }
    },
    [busy, c.invoiceFailed, dashboardRange, ensureSession, language, loadDashboard, loadLedger, loadMeta, speak, stop],
  );

  const changeLanguage = (next: Language) => {
    setLanguage(next);
    stop();
  };

  return (
    <>
      <a className="skip-link" href="#main">
        {c.skipToContent}
      </a>
      <Header
        copy={c}
        meta={meta}
        language={language}
        onLanguageChange={changeLanguage}
        speechEnabled={enabled}
        speechSupported={supported}
        onToggleSpeech={() => setEnabled(!enabled)}
      />
      <main id="main" className="shell">
        <div className="layout">
          <VoiceStage
            copy={c}
            status={status}
            turn={turn}
            busy={busy}
            scanning={scanning}
            speechProvider={meta?.speech_provider ?? 'mock'}
            onSubmitText={(text) => void runTurn({ text })}
            onSubmitAudio={(audio) => void runTurn({ audio })}
            onScanInvoice={(file) => void runInvoiceScan(file)}
          />
          <LedgerPanel
            copy={c}
            language={language}
            ledger={ledger}
            meta={meta}
            state={ledgerState}
            onRefresh={() => void loadLedger()}
          />
        </div>
        <DashboardPanel
          copy={c}
          language={language}
          dashboard={dashboard}
          state={dashboardState}
          range={dashboardRange}
          onRange={setDashboardRange}
        />
      </main>
      <footer className="site-footer shell">
        <span>{c.footerNote}</span>
        {metaFailed ? <span>{c.startFailed}</span> : <span>{meta?.shop.address ?? ''}</span>}
      </footer>
    </>
  );
}
