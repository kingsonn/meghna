import { useRef, useState } from 'react';
import type { Turn } from '../api';
import type { Copy, TurnStatus } from '../i18n';
import { useRecorder } from '../lib/useRecorder';
import { InvoiceCapture } from './InvoiceCapture';

type Props = {
  copy: Copy;
  status: TurnStatus;
  turn: Turn | null;
  busy: boolean;
  scanning: boolean;
  speechProvider: string;
  onSubmitText: (text: string) => void;
  onSubmitAudio: (audio: Blob) => void;
  onScanInvoice: (file: File) => void;
};

const MIC_ICON = (
  <svg className="mic__icon" viewBox="0 0 24 24" fill="none" aria-hidden="true">
    <rect x="9" y="2.5" width="6" height="11" rx="3" stroke="currentColor" strokeWidth="1.8" />
    <path
      d="M5.5 11a6.5 6.5 0 0 0 13 0M12 17.5V21M8.5 21h7"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
    />
  </svg>
);

/**
 * The one dominant action. Hold to talk with a pointer, hold Enter/Space with a keyboard,
 * or type below — the typed path is the primary one for screen-reader and low-vision workers.
 */
export function VoiceStage({
  copy,
  status,
  turn,
  busy,
  scanning,
  speechProvider,
  onSubmitText,
  onSubmitAudio,
  onScanInvoice,
}: Props) {
  const recorder = useRecorder();
  const [draft, setDraft] = useState('');
  const [notice, setNotice] = useState<string | null>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const pointerUsed = useRef(false);
  const mockSpeech = speechProvider === 'mock';
  const recording = recorder.state === 'recording';

  const focusTyped = () => inputRef.current?.focus();

  const handleAudio = (blob: Blob) => {
    if (mockSpeech) {
      setNotice(copy.modeMockHint);
      focusTyped();
      return;
    }
    onSubmitAudio(blob);
  };

  const startRecording = async () => {
    if (busy) return;
    if (!recorder.supported) {
      setNotice(copy.micUnsupported);
      focusTyped();
      return;
    }
    if (mockSpeech) {
      setNotice(copy.modeMockHint);
      focusTyped();
      return;
    }
    setNotice(null);
    await recorder.start(handleAudio);
  };

  const stopRecording = () => {
    if (recorder.state === 'recording') recorder.stop();
  };

  const onPointerDown = (event: React.PointerEvent<HTMLButtonElement>) => {
    if (event.button !== 0) return;
    pointerUsed.current = true;
    void startRecording();
  };

  const onPointerUp = () => {
    if (!pointerUsed.current) return;
    stopRecording();
    window.setTimeout(() => {
      pointerUsed.current = false;
    }, 0);
  };

  const onClick = () => {
    if (pointerUsed.current) return;
    if (recording) {
      stopRecording();
      return;
    }
    void startRecording();
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault();
    if (event.repeat) return;
    void startRecording();
  };

  const onKeyUp = (event: React.KeyboardEvent<HTMLButtonElement>) => {
    if (event.key !== 'Enter' && event.key !== ' ') return;
    event.preventDefault();
    stopRecording();
  };

  const sendTyped = () => {
    const text = draft.trim();
    if (!text || busy) return;
    setDraft('');
    setNotice(null);
    onSubmitText(text);
  };

  const liveStatus: TurnStatus = recording ? 'listening' : status;
  const reply = recording ? copy.micRecording : (turn?.reply ?? copy.idleReply);
  const transcript = turn?.transcript ?? '';

  return (
    <section className="stage" aria-labelledby="stage-title">
      <p className="eyebrow">{copy.eyebrow}</p>
      <h1 id="stage-title">{copy.headline}</h1>
      <p className="lede">{copy.body}</p>

      <div className="mic-wrap" data-recording={recording}>
        <span className="mic-ring" aria-hidden="true" />
        <span className="mic-ring" aria-hidden="true" />
        <span className="mic-ring" aria-hidden="true" />
        <button
          type="button"
          className="mic"
          data-recording={recording}
          aria-label={recording ? copy.micRecording : copy.micIdle}
          aria-describedby="mic-help"
          aria-pressed={recording}
          disabled={busy}
          onPointerDown={onPointerDown}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
          onPointerLeave={recording ? onPointerUp : undefined}
          onClick={onClick}
          onKeyDown={onKeyDown}
          onKeyUp={onKeyUp}
        >
          {MIC_ICON}
          <span className="mic__label" aria-hidden="true">
            {recording ? copy.micRecording : copy.micIdle}
          </span>
        </button>
      </div>
      <p className="mic__hint" id="mic-help">
        {mockSpeech ? copy.modeMockHint : copy.micHint}
      </p>

      <form
        className="typed-form"
        onSubmit={(event) => {
          event.preventDefault();
          sendTyped();
        }}
      >
        <label htmlFor="typed-entry">{copy.typedLabel}</label>
        <div className="typed-form__row">
          <textarea
            id="typed-entry"
            ref={inputRef}
            rows={2}
            value={draft}
            placeholder={copy.typedPlaceholder}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey) {
                event.preventDefault();
                sendTyped();
              }
            }}
          />
          <button type="submit" className="primary-button" disabled={busy || !draft.trim()}>
            {copy.send}
          </button>
        </div>
      </form>

      <InvoiceCapture copy={copy} busy={busy} scanning={scanning} onScan={onScanInvoice} />

      <div
        className="status-panel"
        data-status={liveStatus}
        role="status"
        aria-live="polite"
        aria-atomic="true"
      >
        <span className="status-pill">
          <span className="status-pill__dot" aria-hidden="true" />
          {copy.labels[liveStatus]}
        </span>
        <p className={turn || recording ? 'reply' : 'reply reply--empty'}>{reply}</p>
        {turn?.status === 'error' && turn.error_code ? (
          <p className="transcript">
            <span className="badge">{turn.error_code}</span>
          </p>
        ) : null}
        {transcript ? (
          <p className="transcript">
            {copy.transcriptLabel}: <strong>{transcript}</strong>
          </p>
        ) : null}
      </div>

      {notice ? (
        <p className="mode-hint" role="status" aria-live="polite">
          {notice}
        </p>
      ) : null}

      {recorder.error === 'microphone_denied' ? (
        <p className="mode-hint" role="alert">
          {copy.micUnsupported}
        </p>
      ) : null}
    </section>
  );
}
