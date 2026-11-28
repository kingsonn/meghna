import { formatPaise, formatTime, type Ledger, type Meta } from '../api';
import type { Copy, Language } from '../i18n';

type Props = {
  copy: Copy;
  language: Language;
  ledger: Ledger | null;
  meta: Meta | null;
  state: 'loading' | 'ready' | 'error';
  onRefresh: () => void;
};

function Skeleton() {
  return (
    <div aria-hidden="true">
      <div className="ledger__stats">
        <div>
          <div className="skeleton" style={{ width: '70%' }} />
          <div className="skeleton" style={{ width: '50%', height: 26, marginTop: 10 }} />
        </div>
        <div>
          <div className="skeleton" style={{ width: '60%' }} />
          <div className="skeleton" style={{ width: '40%', height: 26, marginTop: 10 }} />
        </div>
      </div>
      <div className="skeleton-row">
        <div className="skeleton" />
        <div className="skeleton" />
      </div>
      <div className="skeleton-row">
        <div className="skeleton" />
        <div className="skeleton" />
      </div>
    </div>
  );
}

export function LedgerPanel({ copy, language, ledger, meta, state, onRefresh }: Props) {
  let body: React.ReactNode;

  if (state === 'error') {
    body = (
      <div className="error-box">
        <p>{copy.startFailed}</p>
        <button type="button" className="icon-button" onClick={onRefresh}>
          {copy.retry}
        </button>
      </div>
    );
  } else if (!ledger) {
    body = <Skeleton />;
  } else {
    body = (
      <>
        <div className="ledger__stats">
          <div>
            <p className="stat__label">{copy.ledgerTodayTotal}</p>
            <p className="stat__value stat__value--accent">{formatPaise(ledger.today.total_paise, language)}</p>
          </div>
          <div>
            <p className="stat__label">{copy.ledgerTodayCount}</p>
            <p className="stat__value">{ledger.today.count}</p>
          </div>
        </div>

        {meta ? (
          <dl className="ledger__meta">
            <div>
              <dt>{copy.statsProducts}</dt>
              <dd>{meta.shop_info.product_count}</dd>
            </div>
            <div>
              <dt>{copy.statsLowStock}</dt>
              <dd>{meta.shop_info.low_stock_count}</dd>
            </div>
            <div>
              <dt>{copy.statsCredit}</dt>
              <dd>{formatPaise(meta.shop_info.customer_credit_paise, language)}</dd>
            </div>
          </dl>
        ) : null}

        {ledger.recent.length === 0 ? (
          <p className="empty-state">{copy.ledgerEmpty}</p>
        ) : (
          <ul className="sales" aria-label={copy.ledgerRecent}>
            <li className="sales__heading">{copy.ledgerRecent}</li>
            {ledger.recent.map((sale) => (
              <li className="sale" key={sale.id}>
                <span className="sale__name">{sale.product_name}</span>
                <span className="sale__amount">{formatPaise(sale.total_paise, language)}</span>
                <span className="sale__qty">
                  {sale.quantity} {sale.unit} × {formatPaise(sale.unit_price_paise, language)}
                  {sale.customer_name ? ` · ${sale.customer_name}` : ''}
                </span>
                <span className="sale__meta">
                  <span className={sale.payment_mode === 'credit' ? 'badge badge--credit' : 'badge'}>
                    {copy.payment[sale.payment_mode]}
                  </span>{' '}
                  {formatTime(sale.created_at, language)}
                </span>
              </li>
            ))}
          </ul>
        )}
      </>
    );
  }

  return (
    <aside className="ledger" aria-labelledby="ledger-title">
      <div className="ledger__head">
        <h2 id="ledger-title">{copy.ledgerTitle}</h2>
        <button type="button" className="icon-button" onClick={onRefresh} aria-label={copy.ledgerRefresh}>
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path
              d="M20 12a8 8 0 1 1-2.34-5.66M20 4v4h-4"
              stroke="currentColor"
              strokeWidth="1.8"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
          {copy.ledgerRefresh}
        </button>
      </div>
      {body}
    </aside>
  );
}
