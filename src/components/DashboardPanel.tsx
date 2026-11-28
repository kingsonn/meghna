import { formatPaise, type Dashboard } from '../api';
import type { Copy, Language } from '../i18n';

type Props = {
  copy: Copy;
  language: Language;
  dashboard: Dashboard | null;
  state: 'loading' | 'ready' | 'error';
  range: 'day' | 'week';
  onRange: (range: 'day' | 'week') => void;
};

export function DashboardPanel({ copy, language, dashboard, state, range, onRange }: Props) {
  return (
    <section className="dashboard" aria-labelledby="dashboard-title">
      <div className="dashboard__head">
        <h2 id="dashboard-title">{copy.dashboardTitle}</h2>
        <div className="segmented" role="group" aria-label={copy.dashboardTitle}>
          <button type="button" aria-pressed={range === 'day'} onClick={() => onRange('day')}>
            {copy.dashboardDay}
          </button>
          <button type="button" aria-pressed={range === 'week'} onClick={() => onRange('week')}>
            {copy.dashboardWeek}
          </button>
        </div>
      </div>

      {state === 'error' ? (
        <p className="dashboard__empty">{copy.startFailed}</p>
      ) : dashboard === null ? (
        <p className="dashboard__empty">{copy.dashboardEmpty}</p>
      ) : (
        <>
          <dl className="dashboard__stats">
            <div>
              <dt>{copy.dashboardSales}</dt>
              <dd>{formatPaise(dashboard.sales_total_paise, language)}</dd>
              <span className="dashboard__sub">{dashboard.sales_count}</span>
            </div>
            <div>
              <dt>{copy.dashboardPurchases}</dt>
              <dd>{formatPaise(dashboard.purchases_total_paise, language)}</dd>
            </div>
            <div>
              <dt>{copy.dashboardCredit}</dt>
              <dd>{formatPaise(dashboard.credit_total_paise, language)}</dd>
            </div>
          </dl>

          {dashboard.top_products.length === 0 && dashboard.low_stock.length === 0 ? (
            <p className="dashboard__empty">{copy.dashboardEmpty}</p>
          ) : (
            <div className="dashboard__columns">
              <div>
                <h3>{copy.dashboardTop}</h3>
                {dashboard.top_products.length === 0 ? (
                  <p className="dashboard__empty">{copy.dashboardEmpty}</p>
                ) : (
                  <ul className="dashboard__list">
                    {dashboard.top_products.map((item) => (
                      <li key={item.product_name}>
                        <span>{item.product_name}</span>
                        <span>{formatPaise(item.total_paise, language)}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
              <div>
                <h3>{copy.dashboardLow}</h3>
                {dashboard.low_stock.length === 0 ? (
                  <p className="dashboard__empty">{copy.dashboardEmpty}</p>
                ) : (
                  <ul className="dashboard__list">
                    {dashboard.low_stock.map((item) => (
                      <li key={item.product_name}>
                        <span>{item.product_name}</span>
                        <span>
                          {item.stock_qty} {item.unit}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}
