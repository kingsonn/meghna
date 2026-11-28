import { useRef, useState } from 'react';
import type { Copy } from '../i18n';

type Props = {
  copy: Copy;
  busy: boolean;
  scanning: boolean;
  onScan: (file: File) => void;
};

export function InvoiceCapture({ copy, busy, scanning, onScan }: Props) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [fileName, setFileName] = useState<string | null>(null);

  return (
    <div className="invoice">
      <input
        ref={inputRef}
        id="invoice-photo"
        className="sr-only"
        type="file"
        accept="image/*,application/json"
        capture="environment"
        aria-label={copy.invoiceLabel}
        aria-describedby="invoice-hint"
        onChange={(event) => {
          const file = event.currentTarget.files?.[0];
          if (file) {
            setFileName(file.name);
            onScan(file);
          }
          event.currentTarget.value = '';
        }}
      />
      <button
        type="button"
        className="ghost-button invoice__button"
        disabled={busy}
        aria-controls="invoice-photo"
        onClick={() => inputRef.current?.click()}
      >
        {scanning ? copy.invoiceReading : copy.invoiceLabel}
      </button>
      <p className="invoice__hint" id="invoice-hint">
        {copy.invoiceHint}
      </p>
      {fileName ? <span className="invoice__file">{fileName}</span> : null}
      <span role="status" className="sr-only">
        {scanning ? copy.invoiceReading : ''}
      </span>
    </div>
  );
}
