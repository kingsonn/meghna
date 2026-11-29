import { fetchRouting, formatTime } from '../api';
import type { Copy, Language } from '../i18n';
import { useResource } from '../lib/useResource';

type Props = { copy: Copy; language: Language; refreshKey: number };

const TASK_LABEL: Record<Language, Record<string, string>> = {
  hi: {
    'New instruction (needs a tool)': 'नई बात समझना',
    'Short yes / no / confirm': 'हाँ या नहीं',
    'Invoice and label photos': 'बिल की फ़ोटो',
    'Speech to text': 'बोली से लिखना',
  },
  mr: {
    'New instruction (needs a tool)': 'नवीन गोष्ट समजून घेणे',
    'Short yes / no / confirm': 'हो किंवा नाही',
    'Invoice and label photos': 'बिलाचा फोटो',
    'Speech to text': 'बोलण्यावरून लिहिणे',
  },
  en: {},
};

function taskLabel(language: Language, label: string): string {
  return TASK_LABEL[language][label] ?? label;
}

function percent(used: number, limit: number): number {
  if (!limit) return 0;
  return Math.min(100, Math.round((used / limit) * 100));
}

export function RoutingPanel({ copy, language, refreshKey }: Props) {
  const { state, data, reload } = useResource(fetchRouting, [refreshKey]);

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

  const remaining = Math.max(0, data.credit_budget - data.credits_today);
  const models = data.models.filter((model) => model.provider !== 'mock');
  const mock = data.models.find((model) => model.provider === 'mock');

  return (
    <div className="panel">
      <div className="panel-head">
        <div>
          <h2 className="panel-title">{copy.modelsTitle}</h2>
          <p className="panel-sub">{copy.modelsSub}</p>
        </div>
        <button type="button" className="btn btn-ghost btn-sm" onClick={reload}>
          {copy.refresh}
        </button>
      </div>

      <div className="budget-strip">
        <div className="budget-main">
          <strong>
            {remaining} / {data.credit_budget}
          </strong>
          <span>{copy.creditsLeft}</span>
          <span className="badge" data-status={data.mode === 'live' ? 'healthy' : 'idle'}>
            {data.mode === 'live' ? copy.modeLive : copy.modeMock}
          </span>
        </div>
        <div className="budget-meta">
          <span>
            {copy.callsToday}: <b>{data.calls_today}</b>
          </span>
          <span>
            {copy.creditsUsed}: <b>{data.credits_today}</b>
          </span>
          <span>{copy.resetsIn}</span>
        </div>
        <div className="meter" style={{ flexBasis: '100%' }}>
          <span
            className="meter-fill"
            data-status={remaining > 0 ? 'healthy' : 'exhausted'}
            style={{ width: `${percent(data.credits_today, data.credit_budget)}%` }}
          />
        </div>
      </div>

      <div className="models-grid">
        {models.map((model) => (
          <article className="model-card" key={model.model}>
            <div className="model-head">
              <p className="model-provider">{model.provider}</p>
              <h3 className="model-name">{model.label}</h3>
            </div>
            <p className="model-state">
              <span className="badge" data-status={model.status}>
                {copy.modelStatus[model.status]}
              </span>
            </p>
            <div className="meter" aria-hidden="true">
              <span
                className="meter-fill"
                data-status={model.status}
                style={{ width: `${percent(model.calls_used, model.call_limit)}%` }}
              />
            </div>
            <dl className="model-stats">
              <div>
                <dt>{copy.callsLabel}</dt>
                <dd>
                  {model.calls_used}/{model.call_limit}
                </dd>
              </div>
              <div>
                <dt>{copy.creditsUsed}</dt>
                <dd>
                  {model.credits_used}/{model.credit_budget}
                </dd>
              </div>
              <div>
                <dt>{copy.latencyLabel}</dt>
                <dd>{model.avg_latency_ms}ms</dd>
              </div>
            </dl>
            <p className="model-tasks">{model.tasks.map((task) => taskLabel(language, task)).join(' · ')}</p>
          </article>
        ))}
      </div>

      {mock ? (
        <p className="panel-sub">
          {copy.modeMock}: {mock.label} · {mock.calls_used} {copy.callsLabel.toLowerCase()}
        </p>
      ) : null}

      <div className="split">
        <section className="card">
          <h3 className="card-title">
            {copy.rulesTitle}
            <small>{copy.rulesSub}</small>
          </h3>
          <ul className="rules">
            {data.rules.map((rule) => (
              <li className="rule" key={rule.task}>
                <span className="rule-task">{taskLabel(language, rule.label)}</span>
                <span className="rule-order">{rule.order.join(' → ')}</span>
              </li>
            ))}
          </ul>
        </section>

        <section className="card">
          <h3 className="card-title">{copy.recentCalls}</h3>
          {data.recent_calls.length === 0 ? (
            <p className="empty">{copy.noneYet}</p>
          ) : (
            <div className="table-scroll">
              <table className="calls">
                <thead>
                  <tr>
                    <th scope="col">Model</th>
                    <th scope="col">{copy.tokensLabel}</th>
                    <th scope="col">{copy.latencyLabel}</th>
                    <th scope="col">{copy.status.answer}</th>
                  </tr>
                </thead>
                <tbody>
                  {data.recent_calls.map((call, index) => (
                    <tr key={`${call.created_at}-${index}`}>
                      <td>
                        {call.provider} · {call.task}
                      </td>
                      <td className="num">{call.tokens_in + call.tokens_out}</td>
                      <td className="num">{call.latency_ms}ms</td>
                      <td className={call.ok ? 'call-ok' : 'call-fail'}>
                        {call.ok ? 'ok' : call.error_code ?? 'error'} · {formatTime(call.created_at, language)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
