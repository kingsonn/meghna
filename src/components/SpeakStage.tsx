import { useRef, useState } from 'react';
import type { Turn } from '../api';
import type { Copy, Language, TurnStatus } from '../i18n';
import { useRecorder } from '../lib/useRecorder';

const CONFIRM: Record<Language, { yes: string; no: string }> = {
  hi: { yes: 'haan', no: 'nahi' },
  mr: { yes: 'ho', no: 'nahi' },
  en: { yes: 'yes', no: 'no' },
};

type Props = {
  copy: Copy;
  language: Language;
  status: TurnStatus;
  turn: Turn | null;
  busy: boolean;
  mockMode: boolean;
  sessionReady: boolean;
  onSubmitText: (text: string) => Promise<void>;
  onSubmitAudio: (audio: Blob) => Promise<void>;
  onSubmitInvoice: (file: File) => Promise<void>;
  invoiceBusy: boolean;
};

export function SpeakStage({
  copy,
  language,
  status,
  turn,
  busy,
  mockMode,
  sessionReady,
  onSubmitText,
  onSubmitAudio,
  onSubmitInvoice,
  invoiceBusy,
}: Props) {
  const { supported, start, stop } = useRecorder();
  const [recording, setRecording] = useState(false);
  const [typedOpen, setTypedOpen] = useState(false);
  const [draft, setDraft] = useState('');
  const [invoiceError, setInvoiceError] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const live = recording;
  const effective: TurnStatus = live ? 'listening' : busy ? 'thinking' : status;

  const begin = async () => {
    if (busy || recording) return;
    if (!supported) {
      setTypedOpen(true);
      return;
    }
    const started = await start((blob) => {
      setRecording(false);
      void onSubmitAudio(blob);
    });
    setRecording(started);
  };

  const end = () => {
    if (!recording) return;
    setRecording(false);
    stop();
  };

  const sendTyped = async (value: string) => {
    const text = value.trim();
    if (!text || busy) return;
    setDraft('');
    await onSubmitText(text);
  };

  const quick = async (text: string) => {
    if (busy) return;
    await onSubmitText(text);
  };

  const pickInvoice = async (file: File | undefined) => {
    if (!file) return;
    setInvoiceError(false);
    try {
      await onSubmitInvoice(file);
    } catch {
      setInvoiceError(true);
    } finally {
      if (fileRef.current) fileRef.current.value = '';
    }
  };

  const hint = mockMode ? copy.micMock : !supported ? copy.micUnsupported : copy.micHint;

  return (
    <section className="stage" aria-label={copy.micIdle}>
      <div className="answer-head">
        <span className="status-chip" data-status={effective} role="status" aria-live="polite">
          {copy.status[effective]}
        </span>
        <span className="answer-label">{copy.windowsLabel}</span>
      </div>

      <div className="speak-wrap">
        <button
          type="button"
          className={`speak-btn${live ? ' is-live' : ''}`}
          aria-label={live ? copy.micRecording : copy.micIdle}
          aria-pressed={live}
          disabled={busy || !sessionReady}
          onPointerDown={(event) => {
            event.preventDefault();
            void begin();
          }}
          onPointerUp={end}
          onPointerLeave={end}
          onPointerCancel={end}
          onKeyDown={(event) => {
            if (event.key === ' ' || event.key === 'Enter') {
              event.preventDefault();
              void begin();
            }
          }}
          onKeyUp={(event) => {
            if (event.key === ' ' || event.key === 'Enter') end();
          }}
          onContextMenu={(event) => event.preventDefault()}
        >
          <span>
            <svg className="mic" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
              <rect x="9" y="3" width="6" height="11" rx="3" />
              <path d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21M9 21h6" strokeLinecap="round" />
            </svg>
            {live ? copy.micRecording : copy.micIdle}
          </span>
        </button>
        <div className="speak-rings" aria-hidden="true">
          <span />
          <span />
          <span />
        </div>
        <p className="speak-sub">{hint}</p>
      </div>

      <div className="answer-card" aria-live="polite">
        {turn ? (
          <>
            <p className="answer-transcript">
              {copy.yourWords}: “{turn.transcript}”
            </p>
            <p className="answer-reply">{turn.reply}</p>
          </>
        ) : (
          <p className="answer-reply">{copy.idleReply}</p>
        )}
        {turn?.status === 'needs_confirmation' ? (
          <div className="confirm-row">
            <button
              type="button"
              className="btn btn-accent"
              disabled={busy}
              onClick={() => void quick(CONFIRM[language].yes)}
            >
              {copy.confirmYes}
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              disabled={busy}
              onClick={() => void quick(CONFIRM[language].no)}
            >
              {copy.confirmNo}
            </button>
          </div>
        ) : null}
      </div>

      <div className="try-block">
        <p className="try-label">{copy.tryLabel}</p>
        <div className="chips">
          {copy.tries.map((phrase) => (
            <button key={phrase} type="button" className="chip" disabled={busy} onClick={() => void quick(phrase)}>
              {phrase}
            </button>
          ))}
        </div>
      </div>

      <div className="toggle-row">
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          aria-expanded={typedOpen}
          onClick={() => setTypedOpen((open) => !open)}
        >
          {copy.typedToggle}
        </button>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          disabled={invoiceBusy}
          onClick={() => fileRef.current?.click()}
        >
          {invoiceBusy ? copy.invoiceReading : copy.invoiceLabel}
        </button>
        <input
          ref={fileRef}
          className="sr-only"
          type="file"
          accept="image/*"
          aria-label={copy.invoiceLabel}
          onChange={(event) => void pickInvoice(event.target.files?.[0])}
        />
      </div>
      <p className="invoice-note">{copy.invoiceHint}</p>
      {invoiceError ? <p className="banner">{copy.invoiceFailed}</p> : null}

      {typedOpen ? (
        <form
          className="typed-panel"
          onSubmit={(event) => {
            event.preventDefault();
            void sendTyped(draft);
          }}
        >
          <div className="field">
            <label htmlFor="typed-turn">{copy.typedLabel}</label>
            <textarea
              id="typed-turn"
              value={draft}
              placeholder={copy.typedPlaceholder}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.shiftKey) {
                  event.preventDefault();
                  void sendTyped(draft);
                }
              }}
            />
          </div>
          <div className="typed-actions">
            <button type="submit" className="btn" disabled={busy || !draft.trim()}>
              {copy.send}
            </button>
          </div>
        </form>
      ) : null}
    </section>
  );
}
