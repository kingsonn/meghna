import { useState } from 'react';
import { fetchDashboard, formatCompactPaise, formatPaise } from '../api';
import type { Copy, Language } from '../i18n';
import { useResource } from '../lib/useResource';

type Props = { copy: Copy; language: Language; refreshKey: number };

export function DayPanel({ copy, language, refreshKey }: Props) {
  const [range, setRange] = useState<'day' | 'week'>('day');
  const { state, data, reload } = useResource(() => fetchDashboard(range), [range, refreshKey]);

  return (
    <div className="panel">
      <div className="panel-head">
        <div>
          <h2 className="panel-title">{copy.dayTitle}</h2>
          <p className="panel-sub">{copy.daySub}</p>
        </div>
        <div className="mast-actions">
          <div className="lang-switch" role="group" aria-label={copy.dayTitle}>
            <button
              type="button"
              className="lang-btn"
              aria-pressed={range === 'day'}
              onClick={() => setRange('day')}
            >
              {copy.tabs.aaj}
            </button>
            <button
              type="button"
              className="lang-btn"
              aria-pressed={range === 'week'}
              onClick={() => setRange('week')}
            >
              7
            </button>
          </div>
          <button type="button" className="btn btn-ghost btn-sm" onClick={reload}>
            {copy.refresh}
          </button>
        </div>
      </div>

      {state === 'error' || (state === 'ready' && !data) ? (
        <div className="banner" role="alert">
          <span>{copy.startFailed}</span>
          <button type="button" className="btn btn-sm btn-ghost" onClick={reload}>
            {copy.retry}
          </button>
        </div>
      ) : null}

      {!data ? (
        <div className="skeleton" aria-label={copy.loading}>
          <span />
          <span />
          <span />
        </div>
      ) : (
        <>
          <div className="stat-grid">
            <div className="stat">
              <p className="stat-label">{copy.sales}</p>
              <p className="stat-value price">{formatPaise(data.sales_total_paise, language)}</p>
              <p className="stat-note">{data.sales_count} {copy.ledgerTodayCount}</p>
            </div>
            <div className="stat">
              <p className="stat-label">{copy.purchases}</p>
              <p className="stat-value price">{formatCompactPaise(data.purchases_total_paise, language)}</p>
            </div>
            <div className="stat">
              <p className="stat-label">{copy.credit}</p>
              <p className="stat-value price">{formatCompactPaise(data.credit_total_paise, language)}</p>
            </div>
            <div className="stat">
              <p className="stat-label">{copy.stockValue}</p>
              <p className="stat-value price">{formatCompactPaise(data.stock_value_paise, language)}</p>
            </div>
          </div>

          <div className="split">
            <section className="card">
              <h3 className="card-title">{copy.topTitle}</h3>
              {data.top_products.length === 0 ? (
                <p className="empty">{copy.noneYet}</p>
              ) : (
                <ul className="rows">
                  {data.top_products.map((product) => (
                    <li className="row" key={product.product_name}>
                      <div className="row-main">
                        <p className="row-title">{product.product_name}</p>
                        <p className="row-meta">{product.quantity}</p>
                      </div>
                      <div className="row-side">{formatPaise(product.total_paise, language)}</div>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section className="card">
              <h3 className="card-title">{copy.lowTitle}</h3>
              {data.low_stock.length === 0 ? (
                <p className="empty">{copy.noneYet}</p>
              ) : (
                <ul className="rows">
                  {data.low_stock.map((product) => (
                    <li className="row" key={product.product_name}>
                      <div className="row-main">
                        <p className="row-title">{product.product_name}</p>
                      </div>
                      <div className="row-side">
                        <span className="badge" data-status="placed">
                          {product.stock_qty} {product.unit}
                        </span>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>

          <div className="split">
            <section className="card">
              <h3 className="card-title">{copy.expiryTitle}</h3>
              {data.expiring.length === 0 ? (
                <p className="empty">{copy.noneYet}</p>
              ) : (
                <ul className="rows">
                  {data.expiring.map((item) => (
                    <li className="row" key={item.product}>
                      <div className="row-main">
                        <p className="row-title">{item.product}</p>
                        <p className="row-meta">
                          {item.days_left <= 0 ? '0' : item.days_left} · {item.stock_qty} {item.unit}
                        </p>
                      </div>
                      <div className="row-side">
                        <span className="badge" data-status="placed">
                          {copy.expiryTitle}
                        </span>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section className="card">
              <h3 className="card-title">{copy.reorderTitle}</h3>
              {data.reorder.length === 0 ? (
                <p className="empty">{copy.noneYet}</p>
              ) : (
                <ul className="rows">
                  {data.reorder.map((item) => (
                    <li className="row" key={item.product}>
                      <div className="row-main">
                        <p className="row-title">{item.product}</p>
                        <p className="row-meta">
                          {item.stock_qty} {item.unit}
                        </p>
                      </div>
                      <div className="row-side">
                        +{item.suggest_qty} {item.unit}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </div>

          <section className="card card-flat">
            <h3 className="card-title">{copy.ordersTitle}</h3>
            {data.orders_open.length === 0 ? (
              <p className="empty">{copy.ordersEmpty}</p>
            ) : (
              <ul className="rows">
                {data.orders_open.map((order) => (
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
        </>
      )}
    </div>
  );
}
