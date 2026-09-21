'use strict';
const $ = id => document.getElementById(id);
const text = (tag, value, cls) => {
  const e = document.createElement(tag);
  e.textContent = value == null ? '—' : String(value);
  if (cls) e.className = cls;
  return e;
};
function clear(node) {
  if (node) node.replaceChildren();
}
function row(label, value) {
  const e = text('div', '', 'row');
  e.append(text('span', label), text('b', value));
  return e;
}
function drawChart(curve) {
  const section = text('section', '', 'panel');
  section.append(text('h2', curve.title || '双曲线 (R / C)'), text('div', curve.unit || 'micro-units', 'note'));
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.classList.add('chart');
  svg.setAttribute('viewBox', '0 0 520 180');
  const values = Array.isArray(curve.values) ? curve.values : [];
  const h = Array.isArray(curve.horizons) ? curve.horizons : [];
  const finite = values.filter(v => typeof v === 'number' && Number.isFinite(v));
  const lo = finite.length > 0 ? Math.min(0, ...finite) : 0;
  const hi = finite.length > 0 ? Math.max(0.1, ...finite) : 0.1;
  const spread = Math.max(hi - lo, 0.1);
  const maxH = h.length > 0 ? Math.max(1000, ...h.map(Number)) : 1000;
  const x = i => 38 + (Number(h[i]) || 0) / maxH * 440;
  const y = v => 135 - (v - lo) / spread * 108;
  const axis = document.createElementNS(ns, 'line');
  axis.setAttribute('x1', '35');
  axis.setAttribute('x2', '483');
  axis.setAttribute('y1', String(y(0)));
  axis.setAttribute('y2', String(y(0)));
  axis.classList.add('axis');
  svg.append(axis);
  let segment = [];
  const flush = () => {
    if (segment.length > 1) {
      const p = document.createElementNS(ns, 'polyline');
      p.setAttribute('points', segment.join(' '));
      p.classList.add('curve');
      svg.append(p);
    }
    segment = [];
  };
  h.forEach((ms, i) => {
    const label = document.createElementNS(ns, 'text');
    label.setAttribute('x', String(x(i)));
    label.setAttribute('y', i === 1 ? '178' : '164');
    label.setAttribute('text-anchor', 'middle');
    label.textContent = ms + 'ms';
    svg.append(label);
    const v = values[i];
    if (typeof v !== 'number' || !Number.isFinite(v)) {
      flush();
      return;
    }
    segment.push(x(i) + ',' + y(v));
    const p = document.createElementNS(ns, 'circle');
    p.setAttribute('cx', String(x(i)));
    p.setAttribute('cy', String(y(v)));
    p.setAttribute('r', '3');
    p.classList.add('point');
    svg.append(p);
  });
  flush();
  section.append(svg);
  const reasons = h.map((ms, i) => (values[i] == null ? ms + 'ms: ' + ((curve.reasons || [])[i] || 'UNKNOWN') : null)).filter(Boolean);
  section.append(text('div', reasons.join(' · ') || (h.length === 0 ? '无数据点' : '本图无缺失点'), 'nulls'));
  return section;
}

function groupCurvePoints(flatPoints) {
  if (!Array.isArray(flatPoints) || flatPoints.length === 0) {
    return [];
  }

  const episodeOrder = [];
  const groupMap = new Map();

  for (const pt of flatPoints) {
    if (!pt || typeof pt !== 'object') continue;
    const epId = pt.episode_id != null ? String(pt.episode_id) : '';
    const view = pt.view != null ? String(pt.view) : '';
    if (!view) continue;

    if (!episodeOrder.includes(epId)) {
      episodeOrder.push(epId);
    }

    const key = `${epId}::${view}`;
    if (!groupMap.has(key)) {
      groupMap.set(key, { episode_id: epId, view: view, points: [] });
    }
    groupMap.get(key).points.push(pt);
  }

  const charts = [];
  for (const epId of episodeOrder) {
    const epViews = ['R', 'C'];
    for (const key of groupMap.keys()) {
      if (key.startsWith(`${epId}::`)) {
        const v = key.slice(epId.length + 2);
        if (!epViews.includes(v)) {
          epViews.push(v);
        }
      }
    }

    for (const v of epViews) {
      const key = `${epId}::${v}`;
      const group = groupMap.get(key);
      if (!group || group.points.length === 0) continue;

      group.points.sort((a, b) => Number(a.horizon_ms) - Number(b.horizon_ms));

      const horizons = [];
      const values = [];
      const reasons = [];

      for (const pt of group.points) {
        horizons.push(Number(pt.horizon_ms));

        if (pt.status === 'OK') {
          if (pt.profit_lower_raw != null && pt.profit_lower_raw !== '') {
            const num = Number(pt.profit_lower_raw);
            values.push(Number.isFinite(num) ? num : null);
            reasons.push(pt.reason || '');
          } else {
            values.push(null);
            reasons.push(pt.reason || 'VALUE_MISSING');
          }
        } else {
          values.push(null);
          reasons.push(pt.reason || pt.status || 'UNKNOWN');
        }
      }

      const viewLabel = group.view === 'R'
        ? 'R · 事后状态曲线'
        : group.view === 'C'
          ? 'C · 当时可用信息曲线'
          : `${group.view} 曲线`;
      const title = group.episode_id
        ? `${viewLabel} (${group.episode_id})`
        : viewLabel;

      charts.push({
        episode_id: group.episode_id,
        view: group.view,
        title: title,
        horizons: horizons,
        values: values,
        reasons: reasons,
        unit: 'profit_lower_raw (conservative lower-bound)'
      });
    }
  }

  return charts;
}

function formatEpisodeRow(ep) {
  const baseAsset = ep.base_token_address || ep.base_token || '—';
  return [
    ep.episode_id || '—',
    (ep.route_hash || '').length > 10 ? (ep.route_hash.slice(0, 10) + '...') : (ep.route_hash || '—'),
    baseAsset.length > 12 ? (baseAsset.slice(0, 10) + '...') : baseAsset,
    ep.amount_in_raw || '—',
    ep.amount_out_raw || '—',
    ep.evidence_grade || '—'
  ];
}

function render(data, providersList, quotasList, coverageList, episodesList, capitalData, curvesList) {
  const demo = data.data_kind === 'DEMO_SYNTHETIC';
  $('banner').textContent = (demo ? 'DEMO_SYNTHETIC · 合成演示，非真实链上数据。' : '只读观测 · ') + (data.message || data.status || 'UNKNOWN');

  clear($('summary'));
  [
    ['数据性质', demo ? 'DEMO_SYNTHETIC' : 'REAL_OBSERVATION', demo ? '合成模拟/非正式市场' : '只读快照'],
    ['研究状态', demo ? '演示' : data.status, '不是七日研究验收'],
    ['真实市场观测', data.observed_seconds == null ? '—' : data.observed_seconds + ' 秒', '目标 168 小时，尚未运行'],
    ['实盘收益', '—', 'NOT_APPLICABLE / live_pnl=null'],
    ['完整经济模型', data.market_ready ? '已核验' : '未就绪', '未知模型不产生可执行机会']
  ].forEach(([a, b, c]) => {
    const e = text('div', '', 'metric');
    e.append(text('span', a), text('strong', b), text('em', c));
    $('summary').append(e);
  });

  const providers = (Array.isArray(providersList) && providersList.length > 0) ? providersList : (data.providers || []);
  clear($('providers'));
  providers.forEach(p => {
    const tr = document.createElement('tr');
    const id = p.id || p.provider_id || '—';
    const role = p.role || (p.is_active ? 'ACTIVE' : 'STANDBY');
    const acct = p.account || p.quota_id || '—';
    const state = p.state || p.capability_status || 'UNKNOWN';
    const latency = p.last_latency_ms == null ? '未知' : p.last_latency_ms + 'ms';
    const domain = p.failure_domain || '—';
    [id, role, acct, state, latency, domain].forEach(v => tr.append(text('td', v)));
    $('providers').append(tr);
  });

  const quotas = (Array.isArray(quotasList) && quotasList.length > 0) ? quotasList : (data.quotas || []);
  clear($('quotas'));
  quotas.forEach(q => {
    const box = text('div', '', 'quota');
    const acct = q.account || q.quota_id || '—';
    const unit = q.unit || q.unit_label || 'CU';
    box.append(text('b', acct), text('small', unit));
    const bar = text('div', '', 'bar');
    const fill = text('div', '', 'fill');
    const frac = q.fraction != null ? q.fraction : (q.hard_cap_micro_units > 0 ? (q.spent_micro_units / q.hard_cap_micro_units) : 0);
    fill.style.width = (Math.max(0, Math.min(1, frac)) * 100) + '%';
    bar.append(fill);
    const usedText = q.used != null ? (q.used + ' 已用 + ' + (q.reserved || 0) + ' 预留 / ' + q.cap) : (q.spent_micro_units != null ? (q.spent_micro_units + ' / ' + q.hard_cap_micro_units) : '用量 / 额度均未知');
    const st = q.status || q.evidence_status || 'UNKNOWN';
    box.append(bar, text('small', usedText), text('small', st));
    $('quotas').append(box);
  });

  clear($('curves'));
  const charts = (Array.isArray(curvesList) && curvesList.length > 0)
    ? curvesList
    : (Array.isArray(data.curves) && data.curves.length > 0 && Array.isArray(data.curves[0].values)
        ? data.curves
        : []);
  charts.forEach(c => $('curves').append(drawChart(c)));

  const coverage = (Array.isArray(coverageList) && coverageList.length > 0) ? coverageList : (data.coverage || []);
  clear($('coverage'));
  if (Array.isArray(coverage) && coverage.length > 0) {
    coverage.forEach(c => $('coverage').append(row(c.venue, c.status + (c.eligible ? ' (ELIGIBLE)' : ' (INELIGIBLE)'))));
  } else {
    $('coverage').append(row('覆盖分母', 'UNKNOWN / NOT_RUN'));
  }

  const cap = resolveCapitalData(data.capital, capitalData);
  clear($('capital'));
  $('capital').append(
    row('工作资产', cap.base_token || '未核实'),
    row('示例本金（非当前资金）', cap.example_capital || cap.capital_amount || '—'),
    row('累计周转倍数', cap.turnover_total != null ? cap.turnover_total : '—'),
    row('日均周转倍数', cap.turnover_per_day != null ? cap.turnover_per_day : '—'),
    row('资金时间利用率', cap.capital_utilization_amount_time != null ? cap.capital_utilization_amount_time : (cap.capital_utilization != null ? cap.capital_utilization : '—')),
    row('完全空仓闲置时间', cap.time_idle_no_position_ms != null ? cap.time_idle_no_position_ms + 'ms' : (cap.idle_fraction != null ? cap.idle_fraction : '—')),
    row('未结/截尾笔数', cap.unfinished_count != null ? String(cap.unfinished_count) : '0'),
    row('资本调度状态', cap.status || 'OFFLINE_DEMO')
  );

  const scenarios = (Array.isArray(cap.scenarios) && cap.scenarios.length > 0)
    ? cap.scenarios
    : (Array.isArray(capitalData && capitalData.scenarios) ? capitalData.scenarios : []);
  if (scenarios.length > 0) {
    const table = document.createElement('table');
    table.className = 'scenarios-table';
    const thead = document.createElement('thead');
    const headTr = document.createElement('tr');
    ['场景', '本金', '累计周转', '日均周转', '资金利用率', '未结笔数'].forEach(h => headTr.append(text('th', h)));
    thead.append(headTr);
    table.append(thead);
    const tbody = document.createElement('tbody');
    scenarios.forEach(s => {
      const tr = document.createElement('tr');
      let initCapStr = '—';
      if (s.initial_capital_raw) {
        try {
          initCapStr = (BigInt(s.initial_capital_raw) / 1000000n).toString() + ' U';
        } catch (_) {
          initCapStr = s.initial_capital_raw;
        }
      }
      [
        s.scenario_id || '—',
        initCapStr,
        s.turnover_total != null ? String(s.turnover_total) : '—',
        s.turnover_per_day != null ? String(s.turnover_per_day) : '—',
        s.capital_utilization_amount_time != null ? String(s.capital_utilization_amount_time) : '—',
        String(s.unfinished_count || 0)
      ].forEach(val => tr.append(text('td', val)));
      tbody.append(tr);
    });
    table.append(tbody);
    $('capital').append(table);
  }

  if ($('episodes') && Array.isArray(episodesList)) {
    clear($('episodes'));
    episodesList.forEach(ep => {
      const tr = document.createElement('tr');
      formatEpisodeRow(ep).forEach(v => tr.append(text('td', v)));
      $('episodes').append(tr);
    });
  }

  clear($('blockers'));
  (data.blockers || [
    '正式市场采集管道未启动 (NOT_RUN)',
    'Arbitrum Nitro 真实多源 Feed 未接入',
    '四品牌 AMM 链上合约地址未核验',
    '168 小时连续观测尚未运行'
  ]).forEach(v => $('blockers').append(text('div', v, 'blocked')));

  $('footer').textContent = 'run: ' + (data.run_id || 'NOT_RUN') + ' · chain: ' + (data.chain_id || 4663) + ' · 数据仅来自本地快照；页面刷新不调用外部RPC。';
}

function resolveCapitalData(overviewCapital, apiCapital) {
  const isApiValid = apiCapital && apiCapital.status && apiCapital.status !== 'UNKNOWN';
  if (isApiValid) {
    return apiCapital;
  }
  const isOverviewValid = overviewCapital && overviewCapital.status && overviewCapital.status !== 'UNKNOWN';
  if (isOverviewValid) {
    return overviewCapital;
  }
  return apiCapital || overviewCapital || {};
}

function buildCapitalApiUrl(overview) {
  if (!overview) return '/api/capital';
  const params = [];
  if (overview.run_id) {
    params.push(`run_id=${encodeURIComponent(overview.run_id)}`);
  }
  const cap = overview.capital || {};
  const baseToken = cap.base_token || overview.base_token;
  if (baseToken && baseToken !== '未核实' && typeof baseToken === 'string' && baseToken.trim().length > 0) {
    params.push(`base_token=${encodeURIComponent(baseToken.trim())}`);
  }
  return '/api/capital' + (params.length > 0 ? '?' + params.join('&') : '');
}

async function fetchSafe(url) {
  try {
    const r = await fetch(url, { cache: 'no-store' });
    if (r.ok) return await r.json();
  } catch (_) {}
  return null;
}

const MAX_CURVE_EPISODES = 2;

async function refresh() {
  try {
    const overview = await fetchSafe('/api/overview');
    if (!overview) {
      $('banner').textContent = '本地 API 未连接：没有数据可展示。不会回退为演示数据。';
      return;
    }
    const runId = overview.run_id ? encodeURIComponent(overview.run_id) : '';
    const runParam = runId ? `&run_id=${runId}` : '';
    const capitalUrl = buildCapitalApiUrl(overview);
    const [providers, quotas, coverage, episodes, capital] = await Promise.all([
      fetchSafe('/api/providers'),
      fetchSafe('/api/quotas'),
      fetchSafe('/api/coverage'),
      fetchSafe(`/api/episodes?limit=10${runParam}`),
      fetchSafe(capitalUrl)
    ]);

    let curvesList = [];
    const boundedEpisodes = Array.isArray(episodes) ? episodes.slice(0, MAX_CURVE_EPISODES) : [];
    if (boundedEpisodes.length > 0) {
      const curveResults = await Promise.all(
        boundedEpisodes.map(ep => fetchSafe(`/api/curves?episode_id=${encodeURIComponent(ep.episode_id)}${runParam}`))
      );
      const flatPoints = [];
      for (const cr of curveResults) {
        if (Array.isArray(cr)) {
          flatPoints.push(...cr);
        }
      }
      curvesList = groupCurvePoints(flatPoints);
    }

    render(overview, providers, quotas, coverage, episodes, capital, curvesList);
  } catch (_) {
    $('banner').textContent = '本地 API 未连接：没有数据可展示。不会回退为演示数据。';
  }
}

if (typeof module !== 'undefined' && module.exports) {
  module.exports = { groupCurvePoints, formatEpisodeRow, buildCapitalApiUrl, resolveCapitalData };
}

if (typeof window !== 'undefined') {
  if (window.ATS_DEMO_DATA) {
    render(window.ATS_DEMO_DATA);
  } else {
    refresh();
    setInterval(refresh, 5000);
  }
}
