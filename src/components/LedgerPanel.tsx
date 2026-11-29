import { fetchAudit, fetchLedger, fetchOrders, formatPaise, formatTime } from '../api';
import type { Copy, Language } from '../i18n';
import { useResource } from '../lib/useResource';

type Props = { copy: Copy; language: Language; refreshKey: number };

async function load() {
  const [ledger, orders, audit] = await Promise.all([fetchLedger(8), fetchOrders(), fetchAudit(6)]);
  return { ledger, orders, audit };
}

export function LedgerPanel({ copy, language, refreshKey }: Props) {
  const { state, data, reload } = useResource(load, [refreshKey]);

  if (state === 'loading' && !data) {
    return (
      <div className="skeleton" aria-label={copy.loading}>
        <span />
        <span />
        <span />
      </div>
    );
  }

  if (state === 'error' || !data) {
    return (
      <div className="banner" role="alert">
        <span>{copy.startFailed}</span>
        <button type="button" className="btn btn-sm btn-ghost" onClick={reload}>
          {copy.retry}
        </button>
      </div>
    );
  }

  const { ledger, orders, audit } = data;

  return (
    <div className="panel">
      <div className="panel-head">
        <div>
          <h2 className="panel-title">{copy.ledgerTitle}</h2>
          <p className="panel-sub">{copy.ledgerSub}</p>
        </div>
        <button type="button" className="btn btn-ghost btn-sm" onClick={reload}>
          {copy.refresh}
        </button>
      </div>

      <div className="stat-grid">
        <div className="stat">
          <p className="stat-label">{copy.ledgerTodayTotal}</p>
          <p className="stat-value price">{formatPaise(ledger.today.total_paise, language)}</p>
        </div>
        <div className="stat">
          <p className="stat-label">{copy.ledgerTodayCount}</p>
          <p className="stat-value">{ledger.today.count}</p>
        </div>
        <div className="stat">
          <p className="stat-label">{copy.ordersTitle}</p>
          <p className="stat-value">{orders.length}</p>
        </div>
      </div>

      <div className="split">
        <section className="card">
          <h3 className="card-title">{copy.ledgerRecent}</h3>
          {ledger.recent.length === 0 ? (
            <p className="empty">{copy.ledgerEmpty}</p>
          ) : (
            <ul className="rows">
              {ledger.recent.map((sale) => (
                <li className="row" key={sale.id}>
                  <div className="row-main">
                    <p className="row-title">{sale.product_name}</p>
                    <p className="row-meta">
                      {sale.quantity} {sale.unit} × {formatPaise(sale.unit_price_paise, language)} ·{' '}
                      {copy.payment[sale.payment_mode]} · {formatTime(sale.created_at, language)}
                    </p>
                  </div>
                  <div className="row-side">
                    {formatPaise(sale.total_paise, language)}
                    <small>{sale.customer_name ?? ''}</small>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="card">
          <h3 className="card-title">{copy.ordersTitle}</h3>
          {orders.length === 0 ? (
            <p className="empty">{copy.ordersEmpty}</p>
          ) : (
            <ul className="rows">
              {orders.map((order) => (
                <li className="row" key={order.id}>
                  <div className="row-main">
                    <p className="row-title">{order.customer_name}</p>
                    <p className="row-meta">
                      {order.items.map((item) => `${item.quantity} ${item.unit} ${item.product_name}`).join(', ')}
                    </p>
                  </div>
                  <div className="row-side">
                    {formatPaise(order.total_paise, language)}
                    <small>
                      <span className="badge" data-status={order.status}>
                        {copy.ordersStatus[order.status]}
                      </span>
                    </small>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>

      <section className="card card-flat">
        <h3 className="card-title">
          {copy.auditTitle}
          <small>{copy.status.saved} · {ledger.shop.name}</small>
        </h3>
        {audit.length === 0 ? (
          <p className="empty">{copy.auditEmpty}</p>
        ) : (
          <ul className="rows">
            {audit.map((entry) => (
              <li className="row" key={entry.id}>
                <div className="row-main">
                  <p className="row-title">{entry.summary}</p>
                  <p className="row-meta">{formatTime(entry.created_at, language)}</p>
                </div>
                <div className="row-side">
                  <span className="badge" data-status="healthy">
                    {entry.tool}
                  </span>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
