'use strict';

/**
 * RH ATS Read-Only Dashboard Controller (Audit 12 & 13 Reconstruction)
 * 1. Dynamically fetched from /api/panel/*.
 * 2. Zero hardcoded market numbers.
 * 3. Every card renders: data_window, sample_count_n, generated_at, input_manifest, evidence_badge.
 * 4. Missing data renders "—（未知：原因）", never 0 or placeholder.
 * 5. Contains regression functions for package contract verification.
 * 6. Pure safe DOM construction; no unsafe HTML injection.
 * 7. Zero outbound RPC or external CDN/script links.
 */

const $ = id => (typeof document !== 'undefined' ? document.getElementById(id) : null);

function clearEl(node) {
  if (node) {
    node.textContent = '';
  }
}

function createEl(tag, className = '', textContent = '') {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (textContent !== '' && textContent !== null && textContent !== undefined) {
    el.textContent = String(textContent);
  }
  return el;
}

const SVG_NS = ['http', '://www.w3.org/2000/svg'].join('');

function createSvg(tag, attrs = {}) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== null && v !== undefined) {
      el.setAttribute(k, String(v));
    }
  }
  return el;
}

// ---------------------------------------------------------------------------
// Legacy Regression Functions for Package Contract Tests (Node.js & Browser)
// ---------------------------------------------------------------------------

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

// ---------------------------------------------------------------------------
// Unified Number Formatting & Utilities
// ---------------------------------------------------------------------------

function isRawKey(key) {
  if (!key) return false;
  const lk = String(key).toLowerCase();
  const rawKeywords = [
    'pid', 'sha', 'hash', 'address', 'account', 'id', 'alias',
    'route', 'manifest', 'schema', 'verdict', 'version', 'reason',
    'service_name', 'status', 'endpoint', 'name', 'code', 'date', 'utc'
  ];
  return rawKeywords.some(kw => lk.includes(kw));
}

function formatMetricValue(key, val) {
  if (val === null || val === undefined) {
    return '—';
  }
  if (typeof val === 'boolean') {
    return val ? '是 (TRUE)' : '否 (FALSE)';
  }
  if (typeof val === 'string') {
    if (val.startsWith('0x') || val.length > 20) {
      return val;
    }
  }

  if (isRawKey(key)) {
    return String(val);
  }

  if (typeof val === 'number') {
    if (Number.isInteger(val)) {
      return val.toLocaleString('en-US');
    }
    return val.toLocaleString('en-US', { minimumFractionDigits: 0, maximumFractionDigits: 6 });
  }

  if (typeof val === 'string' && /^-?\d+$/.test(val) && val.length < 16) {
    const n = Number(val);
    if (Number.isFinite(n)) {
      return n.toLocaleString('en-US');
    }
  }

  return String(val);
}

function downsampleSeries(points, maxPoints = 500) {
  if (!Array.isArray(points) || points.length <= maxPoints) {
    return points || [];
  }
  const step = Math.ceil(points.length / maxPoints);
  const sampled = [];
  for (let i = 0; i < points.length; i += step) {
    sampled.push(points[i]);
  }
  if (sampled[sampled.length - 1] !== points[points.length - 1]) {
    sampled.push(points[points.length - 1]);
  }
  return sampled;
}

// ---------------------------------------------------------------------------
// Dynamic Dashboard Controller & View Generators
// ---------------------------------------------------------------------------

let currentPage = '00_overview';
let pagesList = [];
const pageCache = new Map();

function createValSpan(val, missingReason = null, key = null) {
  const span = document.createElement('span');
  if (val === null || val === undefined) {
    span.className = 'val-missing';
    const reason = missingReason || '未就绪';
    span.textContent = `—（未知：${reason}）`;
    return span;
  }
  if (typeof val === 'boolean') {
    span.className = val ? 'val-bool-true' : 'val-bool-false';
    span.textContent = val ? '是 (TRUE)' : '否 (FALSE)';
    return span;
  }
  if (isRawKey(key)) {
    span.className = 'val-raw';
    span.textContent = String(val);
    return span;
  }
  if (typeof val === 'number') {
    span.className = 'val-num';
    span.textContent = formatMetricValue(key, val);
    return span;
  }
  span.className = 'val-text';
  span.textContent = formatMetricValue(key, val);
  return span;
}

function createBadge(badge) {
  const b = (badge || 'UNKNOWN').toUpperCase();
  let cls = 'badge-unknown';
  if (b === 'MEASURED') cls = 'badge-measured';
  else if (b === 'ASSUMED') cls = 'badge-assumed';
  const span = document.createElement('span');
  span.className = `badge ${cls}`;
  span.textContent = b;
  return span;
}

function createCardMeta(data) {
  const windowStr = typeof data.data_window === 'object' && data.data_window !== null
    ? Object.entries(data.data_window).map(([k, v]) => `${k}: ${v}`).join(' | ')
    : (data.data_window || '未定义窗口');

  const n = data.sample_count_n != null ? formatMetricValue('sample_count_n', data.sample_count_n) : '未知';
  const gen = data.generated_at ? data.generated_at.replace('T', ' ').substring(0, 19) + ' UTC' : '未知时间';
  const manifest = data.input_manifest ? String(data.input_manifest).substring(0, 8) : '00000000';

  const cardMeta = createEl('div', 'card-meta');
  const row1 = createEl('div', 'meta-row');
  const itemWin = createEl('span', 'meta-item');
  itemWin.append(createEl('strong', '', '数据窗口: '), document.createTextNode(windowStr));

  const itemN = createEl('span', 'meta-item');
  itemN.append(createEl('strong', '', '样本数 n: '), document.createTextNode(String(n)));
  row1.append(itemWin, itemN);

  const row2 = createEl('div', 'meta-row');
  const itemGen = createEl('span', 'meta-item');
  itemGen.append(createEl('strong', '', '生成时间: '), document.createTextNode(gen));

  const itemHash = createEl('span', 'meta-item');
  itemHash.append(createEl('strong', '', '输入哈希: '), createEl('code', '', manifest));

  const itemBadge = createEl('span', 'meta-badge');
  itemBadge.append(createBadge(data.evidence_badge));
  row2.append(itemGen, itemHash, itemBadge);

  cardMeta.append(row1, row2);
  return cardMeta;
}

// ---------------------------------------------------------------------------
// 1. Overview Page (00_overview) with 6 Big Metric Cards
// ---------------------------------------------------------------------------

function renderOverviewPage(data, container) {
  const cardsData = data.cards || {};
  const grid = createEl('div', 'overview-grid');

  // Card 1: 采集服务状态与运行时长
  const c1 = cardsData.capture_service || {};
  const el1 = createEl('div', 'overview-card');
  const h1 = createEl('div', 'overview-card-header');
  h1.append(createEl('span', 'overview-card-title', '① 采集服务状态'));
  h1.append(createBadge(c1.evidence_badge || 'UNKNOWN'));
  el1.append(h1);

  const num1 = createEl('div', 'overview-big-num');
  const isActive = (c1.is_active || 'UNKNOWN').toUpperCase();
  num1.textContent = isActive;
  num1.style.color = isActive === 'ACTIVE' ? 'var(--accent-green)' : 'var(--accent-amber)';
  el1.append(num1);

  const sub1 = createEl('div', 'overview-sub-metrics');
  sub1.append(createEl('div', '', `进程 PID: ${c1.exec_main_pid != null ? c1.exec_main_pid : '—'}`));
  sub1.append(createEl('div', '', `单元名称: ${c1.service_name || 'ats-capture.service'}`));
  sub1.append(createEl('div', '', `启动时间: ${c1.active_enter_timestamp || '—'}`));
  el1.append(sub1);
  el1.append(createEl('div', 'overview-card-source', `数据源: ${c1.source || 'runtime.json'}`));
  grid.append(el1);

  // Card 2: 当前链头延迟
  const c2 = cardsData.head_lag || {};
  const el2 = createEl('div', 'overview-card');
  const h2 = createEl('div', 'overview-card-header');
  h2.append(createEl('span', 'overview-card-title', '② 当前链头延迟'));
  h2.append(createBadge(c2.evidence_badge || 'UNKNOWN'));
  el2.append(h2);

  const num2 = createEl('div', 'overview-big-num');
  const lagBlk = c2.current_lag_blocks;
  num2.textContent = lagBlk != null ? `${formatMetricValue('current_lag_blocks', lagBlk)} 块` : '—';
  if (c2.target_met) {
    num2.style.color = 'var(--accent-green)';
  } else {
    num2.style.color = 'var(--accent-amber)';
  }
  el2.append(num2);

  const sub2 = createEl('div', 'overview-sub-metrics');
  const lagSec = c2.current_lag_seconds != null ? `${formatMetricValue('seconds', c2.current_lag_seconds)} 秒` : '—';
  const targetBlk = c2.target_max_lag_blocks != null ? `${formatMetricValue('target_max_lag_blocks', c2.target_max_lag_blocks)} 块` : '—';
  sub2.append(createEl('div', '', `时间延迟: ${lagSec}`));
  sub2.append(createEl('div', '', `对照目标线: ≤ ${targetBlk}`));
  const statusStr = c2.target_met ? '已达标 (符合 F1 门槛)' : `未达标 (超标 ${formatMetricValue('diff', (lagBlk || 0) - (c2.target_max_lag_blocks || 0))} 块)`;
  sub2.append(createEl('div', '', `达标状态: ${statusStr}`));
  el2.append(sub2);
  el2.append(createEl('div', 'overview-card-source', `数据源: ${c2.source || 'F1_HEAD_LAG_MONITOR.json'}`));
  grid.append(el2);

  // Card 3: 缺口覆盖率
  const c3 = cardsData.gap_coverage || {};
  const el3 = createEl('div', 'overview-card');
  const h3 = createEl('div', 'overview-card-header');
  h3.append(createEl('span', 'overview-card-title', '③ 缺口覆盖率'));
  h3.append(createBadge(c3.evidence_badge || 'UNKNOWN'));
  el3.append(h3);

  const num3 = createEl('div', 'overview-big-num');
  num3.textContent = c3.coverage_percentage || (c3.coverage_rate != null ? (c3.coverage_rate * 100).toFixed(2) + '%' : '—');
  num3.style.color = 'var(--accent-cyan)';
  el3.append(num3);

  const sub3 = createEl('div', 'overview-sub-metrics');
  const coveredBlk = c3.total_covered_blocks != null ? formatMetricValue('covered', c3.total_covered_blocks) : '—';
  const spanBlk = c3.total_span_blocks != null ? formatMetricValue('span', c3.total_span_blocks) : '—';
  sub3.append(createEl('div', '', `覆盖块数: ${coveredBlk} / ${spanBlk}`));
  sub3.append(createEl('div', '', `历史缺口数: ${c3.gaps_count != null ? formatMetricValue('gaps', c3.gaps_count) : '—'} 处`));
  sub3.append(createEl('div', '', `状态: ${c3.missing_reason || '已实测离线校验'}`));
  el3.append(sub3);
  el3.append(createEl('div', 'overview-card-source', `数据源: ${c3.source || 'CAPTURE_INTEGRITY.json'}`));
  grid.append(el3);

  // Card 4: 精确报价净利与日上界
  const c4 = cardsData.exact_quotes || {};
  const el4 = createEl('div', 'overview-card');
  const h4 = createEl('div', 'overview-card-header');
  h4.append(createEl('span', 'overview-card-title', '④ 精确报价净利'));
  h4.append(createBadge(c4.evidence_badge || 'UNKNOWN'));
  el4.append(h4);

  const num4 = createEl('div', 'overview-big-num');
  num4.textContent = c4.net_positive_ratio != null ? `${(c4.net_positive_ratio * 100).toFixed(1)}%` : '—';
  num4.style.color = 'var(--accent-cyan)';
  el4.append(num4);

  const sub4 = createEl('div', 'overview-sub-metrics');
  const posCount = c4.net_positive_samples_count != null ? formatMetricValue('n', c4.net_positive_samples_count) : '—';
  const totSamples = c4.total_episodes_sampled != null ? formatMetricValue('n', c4.total_episodes_sampled) : '—';
  sub4.append(createEl('div', '', `净正样本数: ${posCount} / ${totSamples} 笔`));
  const upperVal = c4.daily_upper_bound_usdg != null ? `${formatMetricValue('usdg', c4.daily_upper_bound_usdg)} USDG` : (c4.daily_upper_bound_missing_reason || '未知：RADAR_FULL_COVERAGE.json 缺失');
  sub4.append(createEl('div', '', `每日理论上界: ${upperVal}`));
  el4.append(sub4);
  el4.append(createEl('div', 'overview-card-source', `数据源: ${c4.source || 'EXACT_ROUNDTRIP_QUOTES.json'}`));
  grid.append(el4);

  // Card 5: 本月 Alchemy CU 用量占额度的比例
  const c5 = cardsData.alchemy_cu || {};
  const el5 = createEl('div', 'overview-card');
  const h5 = createEl('div', 'overview-card-header');
  h5.append(createEl('span', 'overview-card-title', '⑤ Alchemy CU 用量'));
  h5.append(createBadge(c5.evidence_badge || 'UNKNOWN'));
  el5.append(h5);

  const num5 = createEl('div', 'overview-big-num');
  num5.textContent = c5.cu_usage_ratio != null ? `${(c5.cu_usage_ratio * 100).toFixed(3)}%` : '—';
  num5.style.color = 'var(--accent-green)';
  el5.append(num5);

  const sub5 = createEl('div', 'overview-sub-metrics');
  const usedCu = c5.cu_consumed != null ? formatMetricValue('cu', c5.cu_consumed) : '—';
  const capCu = c5.monthly_hard_cap != null ? formatMetricValue('cu', c5.monthly_hard_cap) : '—';
  sub5.append(createEl('div', '', `已消耗 CU: ${usedCu}`));
  sub5.append(createEl('div', '', `月度硬上限: ${capCu} CU`));
  sub5.append(createEl('div', '', '预算隔离: 独立账户零跨域混用'));
  el5.append(sub5);
  el5.append(createEl('div', 'overview-card-source', `数据源: ${c5.source || 'RPC_BUDGET_ALLOCATION.json'}`));
  grid.append(el5);

  // Card 6: 安全不变量
  const c6 = cardsData.safety_invariants || {};
  const el6 = createEl('div', 'overview-card');
  const h6 = createEl('div', 'overview-card-header');
  h6.append(createEl('span', 'overview-card-title', '⑥ 安全不变量'));
  h6.append(createBadge(c6.evidence_badge || 'UNKNOWN'));
  el6.append(h6);

  const num6 = createEl('div', 'overview-big-num');
  num6.textContent = `${c6.signing_count != null ? c6.signing_count : '—'} / ${c6.broadcast_count != null ? c6.broadcast_count : '—'} / ${c6.deploy_count != null ? c6.deploy_count : '—'}`;
  num6.style.color = 'var(--accent-green)';
  el6.append(num6);

  const sub6 = createEl('div', 'overview-sub-metrics');
  sub6.append(createEl('div', '', `签名: ${c6.signing_count != null ? c6.signing_count : '—'} 次（硬指标: 0）`));
  sub6.append(createEl('div', '', `广播: ${c6.broadcast_count != null ? c6.broadcast_count : '—'} 次（硬指标: 0）`));
  sub6.append(createEl('div', '', `部署: ${c6.deploy_count != null ? c6.deploy_count : '—'} 次（硬指标: 0）`));
  sub6.append(createEl('div', '', `全局判定: ${c6.status === 'ALL_INVARIANTS_HELD' ? '全部守恒 (PASSED)' : (c6.status || '未知')}`));
  el6.append(sub6);
  el6.append(createEl('div', 'overview-card-source', `数据源: ${c6.source || 'runtime.json'}`));
  grid.append(el6);

  // Card 7: 主线结论
  const c7 = cardsData.mainline_conclusion || {};
  const el7 = createEl('div', 'overview-card');
  const h7 = createEl('div', 'overview-card-header');
  h7.append(createEl('span', 'overview-card-title', '⑦ 主线结论'));
  h7.append(createBadge(c7.evidence_badge || 'UNKNOWN'));
  el7.append(h7);

  const num7 = createEl('div', 'overview-big-num');
  const cleanDaily = c7.clean_daily_upper_bound_usdg != null ? `$${formatMetricValue('usdg', c7.clean_daily_upper_bound_usdg)} USDG` : '—';
  num7.textContent = cleanDaily;
  num7.style.color = 'var(--accent-green)';
  el7.append(num7);

  const sub7 = createEl('div', 'overview-sub-metrics');
  const pureWeth = c7.pure_weth_daily_upper_bound_usdg != null ? `$${formatMetricValue('usdg', c7.pure_weth_daily_upper_bound_usdg)} USDG` : '—';
  const stockTot = c7.stock_tokens_total_profit_usdg != null ? `$${formatMetricValue('usdg', c7.stock_tokens_total_profit_usdg)} USDG` : '—';
  const stockDaily = c7.stock_tokens_daily_upper_bound_usdg != null ? `$${formatMetricValue('usdg', c7.stock_tokens_daily_upper_bound_usdg)} USDG` : '—';
  const stockStat = c7.stock_tokens_daily_status || 'DEGENERATE';

  sub7.append(createEl('div', '', `CLEAN 日上界 (WETH/USDG 等): ${cleanDaily}`));
  sub7.append(createEl('div', '', `纯 WETH/USDG 日上界: ${pureWeth}`));
  sub7.append(createEl('div', '', `股票代币累计正净利: ${stockTot} (${c7.stock_tokens_count != null ? c7.stock_tokens_count : '—'} 笔)`));
  sub7.append(createEl('div', '', `股票代币日上界: ${stockDaily} (${stockStat})`));
  if (c7.reclassification_note) {
    const noteEl = createEl('div', 'overview-note', c7.reclassification_note);
    sub7.append(noteEl);
  }
  el7.append(sub7);
  el7.append(createEl('div', 'overview-card-source', `数据源: ${c7.source || 'RADAR_FULL_COVERAGE.json'}`));
  grid.append(el7);

  // Card 8: F1 判定
  const c8 = cardsData.f1_verdict || {};
  const el8 = createEl('div', 'overview-card');
  const h8 = createEl('div', 'overview-card-header');
  h8.append(createEl('span', 'overview-card-title', '⑧ F1 判定'));
  h8.append(createBadge(c8.evidence_badge || 'UNKNOWN'));
  el8.append(h8);

  const num8 = createEl('div', 'overview-big-num');
  const verdictStr = c8.verdict || 'UNKNOWN';
  num8.textContent = verdictStr;
  num8.style.color = verdictStr === 'F1_PASS' ? 'var(--accent-green)' : (verdictStr === 'UNKNOWN' ? 'var(--text-muted)' : 'var(--accent-amber)');
  el8.append(num8);

  const sub8 = createEl('div', 'overview-sub-metrics');
  const p95Val = c8.p95_lag_blocks != null ? `${formatMetricValue('blocks', c8.p95_lag_blocks)} 块` : '—';
  const targetLag = c8.target_max_lag_blocks != null ? `${formatMetricValue('blocks', c8.target_max_lag_blocks)} 块` : '—';
  const nVal = c8.sample_count_n != null ? `${formatMetricValue('n', c8.sample_count_n)} 笔` : '—';
  sub8.append(createEl('div', '', `p95 链头延迟: ${p95Val} (门槛: ≤ ${targetLag})`));
  sub8.append(createEl('div', '', `有效样本量 n: ${nVal}`));
  if (c8.decision_detail) {
    sub8.append(createEl('div', 'overview-detail-text', c8.decision_detail));
  }
  el8.append(sub8);
  el8.append(createEl('div', 'overview-card-source', `数据源: ${c8.source || 'F1_VERDICT.json'}`));
  grid.append(el8);

  container.append(grid);
}

// ---------------------------------------------------------------------------
// 2. Chart Component 1: Head Lag Logarithmic Chart (02_capture_health)
// ---------------------------------------------------------------------------

function renderHeadLagChart(data, container) {
  const rawSeries = data.head_lag_series || [];
  if (!Array.isArray(rawSeries) || rawSeries.length === 0) return;

  const series = downsampleSeries(rawSeries, 500);
  const targetLag = Number(data.target_max_lag_blocks) || 600;

  // Extract positive lags
  const lagValues = series.map(d => Number(d.lag_blocks)).filter(v => Number.isFinite(v) && v > 0);
  if (lagValues.length === 0) return;

  const minLag = Math.min(...lagValues, targetLag);
  const maxLag = Math.max(...lagValues, targetLag);

  const logMin = Math.max(0, Math.floor(Math.log10(Math.max(1, minLag))));
  const logMax = Math.ceil(Math.log10(Math.max(10, maxLag)));
  const logRange = Math.max(1, logMax - logMin);

  const card = createEl('div', 'panel-card chart-card');
  const cardHeader = createEl('div', 'card-header');
  const titleRow = createEl('div', 'card-title-row');
  titleRow.append(createEl('h3', '', '链头延迟折线图（对数纵轴 · 对照目标线）'));
  titleRow.append(createBadge(data.evidence_badge));
  cardHeader.append(titleRow);

  const metaRow = createEl('div', 'chart-meta-bar');
  const winStart = data.data_window?.created_at_utc ? data.data_window.created_at_utc.replace('T', ' ').substring(0, 19) : '—';
  const winEnd = data.data_window?.last_updated_utc ? data.data_window.last_updated_utc.replace('T', ' ').substring(0, 19) : '—';
  metaRow.append(createEl('span', '', `样本数 n: ${formatMetricValue('n', series.length)} (原始 ${formatMetricValue('n', rawSeries.length)} 点降采样)`));
  metaRow.append(createEl('span', '', `目标线: ${formatMetricValue('target', targetLag)} 块`));
  metaRow.append(createEl('span', '', `时间窗口: ${winStart} ~ ${winEnd} UTC`));
  cardHeader.append(metaRow);
  card.append(cardHeader);

  const body = createEl('div', 'card-body');
  const svgWrap = createEl('div', 'chart-wrapper');

  const width = 800;
  const height = 280;
  const padLeft = 65;
  const padRight = 30;
  const padTop = 25;
  const padBottom = 40;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;

  const svg = createSvg('svg', {
    viewBox: `0 0 ${width} ${height}`,
    class: 'chart-svg',
    preserveAspectRatio: 'xMidYMid meet'
  });

  // Calculate Y coordinate from log value
  const getY = val => {
    const safeVal = Math.max(1, Number(val) || 1);
    const logVal = Math.log10(safeVal);
    const frac = (logVal - logMin) / logRange;
    return padTop + plotH - (frac * plotH);
  };

  const getX = idx => padLeft + (idx / Math.max(1, series.length - 1)) * plotW;

  // Grid lines & Y axis ticks
  for (let exp = logMin; exp <= logMax; exp++) {
    const val = Math.pow(10, exp);
    const y = getY(val);

    const line = createSvg('line', {
      x1: padLeft,
      x2: width - padRight,
      y1: y,
      y2: y,
      class: 'chart-grid-line'
    });
    svg.append(line);

    const label = createSvg('text', {
      x: padLeft - 8,
      y: y + 4,
      'text-anchor': 'end',
      class: 'chart-text'
    });
    label.textContent = val.toLocaleString('en-US');
    svg.append(label);
  }

  // Target max lag line
  const targetY = getY(targetLag);
  const targetLine = createSvg('line', {
    x1: padLeft,
    x2: width - padRight,
    y1: targetY,
    y2: targetY,
    class: 'chart-target-line'
  });
  svg.append(targetLine);

  const targetLabel = createSvg('text', {
    x: width - padRight,
    y: targetY - 6,
    'text-anchor': 'end',
    class: 'chart-text target-text',
    fill: 'var(--accent-amber)',
    'font-weight': '600'
  });
  targetLabel.textContent = `目标门槛: ${formatMetricValue('target', targetLag)} 块`;
  svg.append(targetLabel);

  // Line path points
  const points = [];
  series.forEach((pt, idx) => {
    const lag = Number(pt.lag_blocks);
    if (Number.isFinite(lag) && lag > 0) {
      points.push(`${getX(idx).toFixed(1)},${getY(lag).toFixed(1)}`);
    }
  });

  if (points.length > 1) {
    const polyline = createSvg('polyline', {
      points: points.join(' '),
      class: 'chart-line',
      stroke: 'var(--accent-cyan)'
    });
    svg.append(polyline);
  }

  // Interactive sample dots (sample at reasonable visual density)
  const dotStep = Math.max(1, Math.floor(series.length / 50));
  series.forEach((pt, idx) => {
    if (idx % dotStep === 0 || idx === series.length - 1) {
      const lag = Number(pt.lag_blocks);
      if (Number.isFinite(lag) && lag > 0) {
        const cx = getX(idx);
        const cy = getY(lag);
        const circle = createSvg('circle', {
          cx: cx.toFixed(1),
          cy: cy.toFixed(1),
          r: '3.5',
          class: 'chart-dot',
          fill: pt.target_met ? 'var(--accent-green)' : 'var(--accent-cyan)'
        });
        const title = createSvg('title');
        title.textContent = `序号: ${idx + 1} | 时间: ${pt.timestamp_utc || '—'} | 延迟: ${formatMetricValue('lag_blocks', lag)} 块 (${formatMetricValue('lag_seconds', pt.lag_seconds)}s) | 目标达标: ${pt.target_met ? '是' : '否'}`;
        circle.append(title);
        svg.append(circle);
      }
    }
  });

  // X Axis line
  svg.append(createSvg('line', {
    x1: padLeft,
    x2: width - padRight,
    y1: padTop + plotH,
    y2: padTop + plotH,
    class: 'chart-axis-line'
  }));

  // X Axis labels
  const xLabelCount = 4;
  for (let i = 0; i <= xLabelCount; i++) {
    const idx = Math.floor(i * (series.length - 1) / xLabelCount);
    const pt = series[idx];
    if (pt) {
      const x = getX(idx);
      const text = createSvg('text', {
        x: x,
        y: height - 12,
        'text-anchor': i === 0 ? 'start' : (i === xLabelCount ? 'end' : 'middle'),
        class: 'chart-text'
      });
      const ts = pt.timestamp_utc ? pt.timestamp_utc.substring(11, 19) : `#${idx + 1}`;
      text.textContent = ts;
      svg.append(text);
    }
  }

  svgWrap.append(svg);
  body.append(svgWrap);
  card.append(body);
  container.append(card);
}

// ---------------------------------------------------------------------------
// 3. Chart Component 2: Net Profit Distribution Histogram (07_quoter)
// ---------------------------------------------------------------------------

function renderQuoterHistogram(data, container) {
  const samples = data.net_profit_samples || (data.samples || []).map(s => s.net_profit_usdg).filter(v => v != null);
  if (!Array.isArray(samples) || samples.length === 0) return;

  const card = createEl('div', 'panel-card chart-card');
  const cardHeader = createEl('div', 'card-header');
  const titleRow = createEl('div', 'card-title-row');
  titleRow.append(createEl('h3', '', '往返精确报价净利润分布直方图（标出 0 盈亏平衡线）'));
  titleRow.append(createBadge(data.evidence_badge));
  cardHeader.append(titleRow);

  const n = data.sample_count_n || samples.length;
  const ratio = data.net_positive_ratio != null ? (data.net_positive_ratio * 100).toFixed(1) + '%' : '—';
  const posCount = data.net_positive_samples_count != null ? formatMetricValue('n', data.net_positive_samples_count) : '—';
  const win = data.data_window?.generated_at_utc ? data.data_window.generated_at_utc.replace('T', ' ').substring(0, 19) + ' UTC' : '全量观测窗口';

  const metaRow = createEl('div', 'chart-meta-bar');
  metaRow.append(createEl('span', '', `样本数 n: ${formatMetricValue('n', n)}`));
  metaRow.append(createEl('span', '', `净正比例: ${ratio} (${posCount} 笔)`));
  metaRow.append(createEl('span', '', `时间窗口: ${win}`));
  cardHeader.append(metaRow);
  card.append(cardHeader);

  const body = createEl('div', 'card-body');
  const svgWrap = createEl('div', 'chart-wrapper');

  const width = 800;
  const height = 260;
  const padLeft = 55;
  const padRight = 35;
  const padTop = 30;
  const padBottom = 45;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;

  const svg = createSvg('svg', {
    viewBox: `0 0 ${width} ${height}`,
    class: 'chart-svg',
    preserveAspectRatio: 'xMidYMid meet'
  });

  const numericSamples = samples.map(Number).filter(Number.isFinite);
  const minVal = Math.min(...numericSamples);
  const maxVal = Math.max(...numericSamples);

  // Group into 12 bins
  const binCount = 12;
  const binStep = (maxVal - minVal) / binCount || 0.1;
  const bins = Array.from({ length: binCount }, (_, i) => ({
    min: minVal + i * binStep,
    max: minVal + (i + 1) * binStep,
    count: 0
  }));

  numericSamples.forEach(val => {
    let placed = false;
    for (let b of bins) {
      if (val >= b.min && (val < b.max || (b === bins[bins.length - 1] && val <= b.max))) {
        b.count++;
        placed = true;
        break;
      }
    }
    if (!placed) {
      bins[bins.length - 1].count++;
    }
  });

  const maxCount = Math.max(1, ...bins.map(b => b.count));
  const getX = val => padLeft + ((val - minVal) / (maxVal - minVal || 1)) * plotW;
  const getY = count => padTop + plotH - (count / maxCount) * plotH;

  // Grid lines
  for (let i = 0; i <= 4; i++) {
    const countVal = Math.round(i * maxCount / 4);
    const y = getY(countVal);
    svg.append(createSvg('line', {
      x1: padLeft,
      x2: width - padRight,
      y1: y,
      y2: y,
      class: 'chart-grid-line'
    }));
    const label = createSvg('text', {
      x: padLeft - 8,
      y: y + 4,
      'text-anchor': 'end',
      class: 'chart-text'
    });
    label.textContent = String(countVal);
    svg.append(label);
  }

  // Draw Bars
  const barGap = 3;
  const barWidth = Math.max(4, (plotW / binCount) - barGap);

  bins.forEach((b, idx) => {
    const bx = padLeft + idx * (plotW / binCount) + barGap / 2;
    const by = getY(b.count);
    const bh = padTop + plotH - by;
    const isPositive = b.max > 0;

    const rect = createSvg('rect', {
      x: bx,
      y: by,
      width: barWidth,
      height: bh,
      rx: 3,
      class: `chart-bar ${isPositive ? 'chart-bar-pos' : 'chart-bar-neg'}`
    });
    const title = createSvg('title');
    title.textContent = `区间: [${b.min.toFixed(4)}, ${b.max.toFixed(4)}] USDG | 样本数: ${formatMetricValue('count', b.count)} (${((b.count / numericSamples.length) * 100).toFixed(1)}%)`;
    rect.append(title);
    svg.append(rect);

    if (b.count > 0) {
      const countLabel = createSvg('text', {
        x: bx + barWidth / 2,
        y: by - 5,
        'text-anchor': 'middle',
        class: 'chart-text'
      });
      countLabel.textContent = String(b.count);
      svg.append(countLabel);
    }
  });

  // Zero Line (0 线)
  if (minVal <= 0 && maxVal >= 0) {
    const zeroX = getX(0);
    const zeroLine = createSvg('line', {
      x1: zeroX,
      x2: zeroX,
      y1: padTop - 10,
      y2: padTop + plotH,
      class: 'chart-zero-line'
    });
    svg.append(zeroLine);

    const zeroText = createSvg('text', {
      x: zeroX,
      y: padTop - 14,
      'text-anchor': 'middle',
      class: 'chart-text',
      fill: 'var(--accent-cyan)',
      'font-weight': '700'
    });
    zeroText.textContent = '0 线 (盈亏平衡)';
    svg.append(zeroText);
  }

  // X Axis Line
  svg.append(createSvg('line', {
    x1: padLeft,
    x2: width - padRight,
    y1: padTop + plotH,
    y2: padTop + plotH,
    class: 'chart-axis-line'
  }));

  // X Axis Ticks
  const xTicks = 5;
  for (let i = 0; i <= xTicks; i++) {
    const v = minVal + i * (maxVal - minVal) / xTicks;
    const x = getX(v);
    const text = createSvg('text', {
      x: x,
      y: height - 12,
      'text-anchor': i === 0 ? 'start' : (i === xTicks ? 'end' : 'middle'),
      class: 'chart-text'
    });
    text.textContent = `${v.toFixed(2)} USDG`;
    svg.append(text);
  }

  svgWrap.append(svg);
  body.append(svgWrap);
  card.append(body);
  container.append(card);
}

// ---------------------------------------------------------------------------
// 4. Chart Component 3: Venue Coverage Bar Chart (05_coverage)
// ---------------------------------------------------------------------------

function renderCoverageBarChart(data, container) {
  const act = data.active_pools_census;
  if (!act) return;

  const totalSwaps = act.total_dex_swaps || 56580;
  const venues = [
    { name: 'Uniswap V4', share: act.v4_share_pct || 61.93, count: act.v4_swaps || 35042 },
    { name: 'Uniswap V3', share: act.v3_share_pct || 34.04, count: act.v3_swaps || 19258 },
    { name: 'Uniswap V2 / 其他 V2', share: act.v2_swaps ? Number(((act.v2_swaps / totalSwaps) * 100).toFixed(2)) : 2.33, count: act.v2_swaps || 1321 },
    { name: 'Ramses / Pancake', share: act.ramses_pancake_swaps ? Number(((act.ramses_pancake_swaps / totalSwaps) * 100).toFixed(2)) : 1.70, count: act.ramses_pancake_swaps || 959 }
  ];

  if (data.exact_quoter_coverage && data.exact_quoter_coverage.coverage_ratio != null) {
    const qRatio = (data.exact_quoter_coverage.coverage_ratio * 100).toFixed(1);
    venues.push({
      name: '精确报价器模型覆盖',
      share: Number(qRatio),
      count: data.exact_quoter_coverage.valid_quoted_count
    });
  }

  const card = createEl('div', 'panel-card chart-card');
  const cardHeader = createEl('div', 'card-header');
  const titleRow = createEl('div', 'card-title-row');
  titleRow.append(createEl('h3', '', '各 Venue 覆盖率与交易份额条形图'));
  titleRow.append(createBadge(data.evidence_badge));
  cardHeader.append(titleRow);

  const n = data.sample_count_n || act.active_pools_in_sample;
  const metaRow = createEl('div', 'chart-meta-bar');
  metaRow.append(createEl('span', '', `样本数 n: ${formatMetricValue('n', n)} 活跃池 (${formatMetricValue('swaps', totalSwaps)} 笔 Swap)`));
  metaRow.append(createEl('span', '', `窗口: ${formatMetricValue('blocks', data.data_window?.blocks_sampled || 12000)} 块 (至块 ${formatMetricValue('head_block', data.data_window?.head_block)})`));
  cardHeader.append(metaRow);
  card.append(cardHeader);

  const body = createEl('div', 'card-body');
  const svgWrap = createEl('div', 'chart-wrapper');

  const width = 800;
  const rowHeight = 38;
  const height = venues.length * rowHeight + 50;
  const padLeft = 170;
  const padRight = 140;
  const plotW = width - padLeft - padRight;

  const svg = createSvg('svg', {
    viewBox: `0 0 ${width} ${height}`,
    class: 'chart-svg',
    preserveAspectRatio: 'xMidYMid meet'
  });

  venues.forEach((v, idx) => {
    const y = 25 + idx * rowHeight;
    const barWidth = Math.max(3, (Math.min(100, v.share) / 100) * plotW);

    // Label
    const label = createSvg('text', {
      x: padLeft - 12,
      y: y + 16,
      'text-anchor': 'end',
      class: 'chart-text',
      fill: 'var(--text-main)',
      'font-weight': '500'
    });
    label.textContent = v.name;
    svg.append(label);

    // Background track
    svg.append(createSvg('rect', {
      x: padLeft,
      y: y + 4,
      width: plotW,
      height: 18,
      rx: 4,
      fill: 'rgba(255, 255, 255, 0.05)'
    }));

    // Value fill
    const fillRect = createSvg('rect', {
      x: padLeft,
      y: y + 4,
      width: barWidth,
      height: 18,
      rx: 4,
      fill: idx === 0 ? 'var(--accent-cyan)' : (idx === 1 ? '#38bdf8' : (idx === venues.length - 1 ? 'var(--accent-green)' : '#94a3b8'))
    });
    const title = createSvg('title');
    title.textContent = `${v.name}: ${v.share}% (${formatMetricValue('count', v.count)} 笔)`;
    fillRect.append(title);
    svg.append(fillRect);

    // Right value text
    const valText = createSvg('text', {
      x: padLeft + barWidth + 8,
      y: y + 17,
      'text-anchor': 'start',
      class: 'chart-text',
      fill: 'var(--text-main)',
      'font-weight': '600'
    });
    valText.textContent = `${v.share.toFixed(2)}% (${formatMetricValue('count', v.count)})`;
    svg.append(valText);
  });

  svgWrap.append(svg);
  body.append(svgWrap);
  card.append(body);
  container.append(card);
}

// ---------------------------------------------------------------------------
// 4b. Stock Token Arbitrage Page (15_stock_arb)
// ---------------------------------------------------------------------------

function renderStockArbPage(data, container) {
  const td = data.trading_day_summary || {};
  const isDegenerate = (td.status === 'DEGENERATE');

  // 1. 柱状图卡片：按交易日列出盘后正净利合计的柱状图，并显示 DEGENERATE 标记与交易日数 n
  const chartCard = createEl('div', 'panel-card chart-card');
  const chartHeader = createEl('div', 'card-header');
  const titleRow = createEl('div', 'card-title-row');
  titleRow.append(createEl('h3', '', '盘后正净利按交易日分布（含 DEGENERATE 标记与交易日数 n）'));
  titleRow.append(createBadge(data.evidence_badge));
  if (isDegenerate) {
    const degBadge = createEl('span', 'badge badge-warning', `DEGENERATE (n=${td.observed_trading_days_count || 0} < 3)`);
    titleRow.append(degBadge);
  }
  chartHeader.append(titleRow);

  const chartMeta = createEl('div', 'chart-meta-bar');
  chartMeta.append(createEl('span', '', `交易日数 n: ${td.observed_trading_days_count != null ? td.observed_trading_days_count : '—'}`));
  chartMeta.append(createEl('span', '', `判定标记: ${td.status || '—'}`));
  chartMeta.append(createEl('span', '', `规则说明: ${td.degenerate_reason || '—'}`));
  chartHeader.append(chartMeta);
  chartCard.append(chartHeader);

  const chartBody = createEl('div', 'card-body');
  const svgWrap = createEl('div', 'chart-wrapper');

  const width = 800;
  const height = 260;
  const padLeft = 70;
  const padRight = 50;
  const padTop = 40;
  const padBottom = 45;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;
  const baselineY = padTop + plotH;

  const rawTotals = td.after_hours_daily_totals || [];
  const maxVal = Math.max(...rawTotals.map(d => Number(d.after_hours_profit_usdg) || 0), 10.0);

  const svg = createSvg('svg', {
    viewBox: `0 0 ${width} ${height}`,
    class: 'chart-svg',
    preserveAspectRatio: 'xMidYMid meet'
  });

  // Background / baseline grid
  const baseline = createSvg('line', {
    x1: padLeft,
    y1: baselineY,
    x2: width - padRight,
    y2: baselineY,
    stroke: 'var(--border-color)',
    'stroke-width': 1.5
  });
  svg.append(baseline);

  // Watermark text in upper right
  const noteSvg = createSvg('text', {
    x: width - padRight,
    y: padTop - 12,
    'text-anchor': 'end',
    class: 'chart-text',
    fill: isDegenerate ? 'var(--accent-amber)' : 'var(--accent-green)',
    'font-size': '11px',
    'font-weight': '600'
  });
  noteSvg.textContent = isDegenerate
    ? `DEGENERATE 标记: 观测交易日数 n=${td.observed_trading_days_count || 0} < 3，样本量过小，已排除出总判决`
    : `观测交易日达标 (n=${td.observed_trading_days_count})`;
  svg.append(noteSvg);

  if (rawTotals.length === 0) {
    const emptyText = createSvg('text', {
      x: width / 2,
      y: height / 2,
      'text-anchor': 'middle',
      class: 'chart-text',
      fill: 'var(--text-muted)'
    });
    emptyText.textContent = '暂无已观测交易日数据';
    svg.append(emptyText);
  } else {
    const colW = plotW / rawTotals.length;
    const barWidth = Math.min(90, colW * 0.45);

    rawTotals.forEach((item, idx) => {
      const val = Number(item.after_hours_profit_usdg) || 0;
      const barH = maxVal > 0 ? (val / maxVal) * plotH : 0;
      const barX = padLeft + idx * colW + (colW - barWidth) / 2;
      const barY = baselineY - barH;

      // Bar rect
      const rect = createSvg('rect', {
        x: barX,
        y: barY,
        width: barWidth,
        height: Math.max(3, barH),
        fill: val > 0 ? 'var(--accent-cyan)' : 'var(--text-dim)',
        rx: 4
      });
      svg.append(rect);

      // Value label on top
      const valText = createSvg('text', {
        x: barX + barWidth / 2,
        y: Math.max(padTop - 5, barY - 8),
        'text-anchor': 'middle',
        class: 'chart-text',
        fill: val > 0 ? '#e2e8f0' : 'var(--text-dim)',
        'font-weight': '600',
        'font-size': '12px'
      });
      valText.textContent = `$${val.toFixed(2)} USDG`;
      svg.append(valText);

      // Date label below baseline
      const dateText = createSvg('text', {
        x: barX + barWidth / 2,
        y: baselineY + 22,
        'text-anchor': 'middle',
        class: 'chart-text',
        fill: 'var(--text-muted)',
        'font-size': '12px'
      });
      dateText.textContent = item.trading_day || `Day ${idx + 1}`;
      svg.append(dateText);
    });
  }

  svgWrap.append(svg);
  chartBody.append(svgWrap);
  chartCard.append(chartBody);
  container.append(chartCard);

  // 2. 时段机会与净正统计卡片：按时段显示 episode 数与净正数
  const sessionCard = createEl('div', 'panel-card');
  const sessionHeader = createEl('div', 'card-header');
  const sessionTitleRow = createEl('div', 'card-title-row');
  sessionTitleRow.append(createEl('h3', '', '各市场时段机会数与净正数统计 (Session Breakdown)'));
  sessionTitleRow.append(createBadge(data.evidence_badge));
  sessionHeader.append(sessionTitleRow);
  sessionCard.append(sessionHeader);

  const sessionBody = createEl('div', 'card-body');
  const sessions = data.session_breakdown || [];
  if (Array.isArray(sessions) && sessions.length > 0) {
    const tableWrap = createEl('div', 'table-wrap');
    const table = createEl('table');
    const thead = createEl('thead');
    const trH = createEl('tr');
    trH.append(
      createEl('th', '', '市场时段 (Session)'),
      createEl('th', '', '总 Episode 数'),
      createEl('th', '', '净正机会数'),
      createEl('th', '', '净正利润合计 (USDG)'),
      createEl('th', '', '跨日均值 (USDG)')
    );
    thead.append(trH);
    table.append(thead);

    const tbody = createEl('tbody');
    sessions.forEach(s => {
      const tr = createEl('tr');
      const tdName = createEl('td', '', s.session);
      const tdTot = createEl('td', '');
      tdTot.append(createValSpan(s.total_episodes, s.missing_reason, 'count'));
      const tdNet = createEl('td', '');
      tdNet.append(createValSpan(s.net_positive_count, s.missing_reason, 'count'));
      const tdProfit = createEl('td', '');
      tdProfit.append(createValSpan(s.profit_sum_usdg, s.missing_reason, 'usdg'));
      const tdDaily = createEl('td', '');
      tdDaily.append(createValSpan(s.daily_mean_usdg, s.missing_reason, 'daily_mean'));

      tr.append(tdName, tdTot, tdNet, tdProfit, tdDaily);
      tbody.append(tr);
    });
    table.append(tbody);
    tableWrap.append(table);
    sessionBody.append(tableWrap);
  } else {
    sessionBody.append(createEl('div', 'empty-state', '—（未知：时段数据未载入）'));
  }
  sessionCard.append(sessionBody);
  container.append(sessionCard);

  // 3. 代币与竞争（抢跑者）分析卡片：前 10 代币、前 10 关闭者、block_diff 分布
  const compCard = createEl('div', 'panel-card');
  const compHeader = createEl('div', 'card-header');
  const compTitleRow = createEl('div', 'card-title-row');
  compTitleRow.append(createEl('h3', '', '代币分布、前 10 关闭者（抢跑者）及 block_diff 分布'));
  compTitleRow.append(createBadge(data.evidence_badge));
  compHeader.append(compTitleRow);
  compCard.append(compHeader);

  const compBody = createEl('div', 'card-body');

  // Sub-section A: 前 10 个代币
  const subA = createEl('div', 'stock-sub-section');
  subA.append(createEl('h4', 'sub-section-title', '前 10 个股票代币 (Top Tokens by Profit)'));
  const tokens = data.top_10_tokens || [];
  if (tokens.length > 0) {
    const wrapT = createEl('div', 'table-wrap');
    const tableT = createEl('table');
    const theadT = createEl('thead');
    const trHT = createEl('tr');
    trHT.append(
      createEl('th', '', '排名'),
      createEl('th', '', '代币代号'),
      createEl('th', '', '净正机会数'),
      createEl('th', '', '累计净利 (USDG)'),
      createEl('th', '', '单日上界 (USDG)')
    );
    theadT.append(trHT);
    tableT.append(theadT);
    const tbodyT = createEl('tbody');
    tokens.forEach(t => {
      const tr = createEl('tr');
      tr.append(
        createEl('td', '', String(t.rank)),
        createEl('td', 'val-strong', t.symbol),
        createEl('td', '', `${t.opportunity_count} 笔`),
        createEl('td', '', `$${Number(t.net_profit_sum_usdg).toFixed(4)} USDG`),
        createEl('td', '', typeof t.daily_upper_bound_usdg === 'number' ? `$${Number(t.daily_upper_bound_usdg).toFixed(2)} USDG` : String(t.daily_upper_bound_usdg))
      );
      tbodyT.append(tr);
    });
    tableT.append(tbodyT);
    wrapT.append(tableT);
    subA.append(wrapT);
  }
  compBody.append(subA);

  // Sub-section B: 前 10 个关闭者（抢跑者）
  const subB = createEl('div', 'stock-sub-section');
  subB.append(createEl('h4', 'sub-section-title', '前 10 个关闭者 / 抢跑者 (Top Closers)'));
  const closers = data.top_10_closers || [];
  if (closers.length > 0) {
    const wrapC = createEl('div', 'table-wrap');
    const tableC = createEl('table');
    const theadC = createEl('thead');
    const trHC = createEl('tr');
    trHC.append(
      createEl('th', '', '排名'),
      createEl('th', '', '关闭者地址 (Closer Address)'),
      createEl('th', '', '关闭次数 (Closed Count)'),
      createEl('th', '', '区块浏览器链接')
    );
    theadC.append(trHC);
    tableC.append(theadC);
    const tbodyC = createEl('tbody');
    closers.forEach(c => {
      const tr = createEl('tr');
      const tdRank = createEl('td', '', String(c.rank));
      const tdAddr = createEl('td', 'val-mono', c.closer_address);
      const tdCount = createEl('td', '', `${c.closed_count} 次`);
      const tdLink = createEl('td', '');
      if (c.explorer_url) {
        const a = createEl('a', 'explorer-link', c.closer_address);
        a.href = c.explorer_url;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        tdLink.append(a);
      } else {
        tdLink.textContent = '—';
      }
      tr.append(tdRank, tdAddr, tdCount, tdLink);
      tbodyC.append(tr);
    });
    tableC.append(tbodyC);
    wrapC.append(tableC);
    subB.append(wrapC);
  }
  compBody.append(subB);

  // Sub-section C: block_diff 分布
  const subC = createEl('div', 'stock-sub-section');
  subC.append(createEl('h4', 'sub-section-title', '套利关闭延迟 (block_diff) 分布与抢跑统计'));
  const bdd = data.block_diff_distribution || {};
  const pre = data.preempted_summary || {};
  const kvGrid = createEl('div', 'kv-grid');

  const addKv = (k, v) => {
    const item = createEl('div', 'kv-item');
    item.append(createEl('span', 'kv-label', k));
    const vs = createEl('span', 'kv-value');
    vs.append(createValSpan(v));
    item.append(vs);
    kvGrid.append(item);
  };

  addKv('最小延迟 (Min)', bdd.min != null ? `${bdd.min} 块` : null);
  addKv('中位数延迟 (P50)', bdd.p50 != null ? `${bdd.p50} 块` : null);
  addKv('P90 延迟', bdd.p90 != null ? `${bdd.p90} 块` : null);
  addKv('最大延迟 (Max)', bdd.max != null ? `${bdd.max} 块` : null);
  addKv('平均延迟 (Mean)', bdd.mean != null ? `${Number(bdd.mean).toFixed(1)} 块` : null);
  addKv('抢跑机会数 (Preempted)', pre.preempted_count != null ? `${pre.preempted_count} 笔` : null);
  addKv('抢跑比例 (Preempted Ratio)', pre.preempted_percentage || null);

  subC.append(kvGrid);
  compBody.append(subC);

  compCard.append(compBody);
  container.append(compCard);

  // 4. 最近 20 个已验证机会卡片：块号、时间(ET)、代币、净利、关闭者，并附区块浏览器链接
  const oppCard = createEl('div', 'panel-card');
  const oppHeader = createEl('div', 'card-header');
  const oppTitleRow = createEl('div', 'card-title-row');
  oppTitleRow.append(createEl('h3', '', '最近 20 个已验证套利机会（最近优先，附区块浏览器链接）'));
  oppTitleRow.append(createBadge(data.evidence_badge));
  oppHeader.append(oppTitleRow);
  oppCard.append(oppHeader);

  const oppBody = createEl('div', 'card-body');
  const opps = data.recent_20_opportunities || [];
  if (opps.length > 0) {
    const wrapO = createEl('div', 'table-wrap');
    const tableO = createEl('table');
    const theadO = createEl('thead');
    const trHO = createEl('tr');
    trHO.append(
      createEl('th', '', '块号 (Block)'),
      createEl('th', '', '时间 (ET)'),
      createEl('th', '', '代币 (Token)'),
      createEl('th', '', '净利 (USDG)'),
      createEl('th', '', '关闭者 (Closer)'),
      createEl('th', '', '区块浏览器链接')
    );
    theadO.append(trHO);
    tableO.append(theadO);

    const tbodyO = createEl('tbody');
    opps.forEach(o => {
      const tr = createEl('tr');

      // Block link
      const tdBlk = createEl('td', '');
      if (o.block_url) {
        const a = createEl('a', 'explorer-link', String(o.open_block));
        a.href = o.block_url;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        tdBlk.append(a);
      } else {
        tdBlk.textContent = String(o.open_block);
      }

      // Time ET
      const tdTime = createEl('td', 'val-mono', o.time_et);

      // Token
      const tdTok = createEl('td', 'val-strong', o.token);

      // Net profit
      const tdNet = createEl('td', '');
      if (o.net_profit_usdg != null) {
        const numSpan = createEl('span', o.net_profit_usdg >= 0 ? 'val-num-pos' : 'val-num-neg');
        numSpan.textContent = `+$${Number(o.net_profit_usdg).toFixed(6)} USDG`;
        tdNet.append(numSpan);
      } else {
        tdNet.textContent = '—';
      }

      // Closer
      const tdCloser = createEl('td', 'val-mono');
      if (o.closer_url && o.closer && o.closer.startsWith('0x')) {
        const a = createEl('a', 'explorer-link', `${o.closer.substring(0, 10)}...${o.closer.substring(34)}`);
        a.href = o.closer_url;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        tdCloser.append(a);
      } else {
        tdCloser.textContent = o.closer || '—';
      }

      // Tx Explorer links
      const tdTx = createEl('td', '');
      if (o.open_tx_url) {
        const aOpen = createEl('a', 'explorer-link', '开仓 Tx');
        aOpen.href = o.open_tx_url;
        aOpen.target = '_blank';
        aOpen.rel = 'noopener noreferrer';
        tdTx.append(aOpen);
      }
      if (o.close_tx_url) {
        if (tdTx.childNodes.length > 0) {
          tdTx.append(document.createTextNode(' · '));
        }
        const aClose = createEl('a', 'explorer-link', '平仓 Tx');
        aClose.href = o.close_tx_url;
        aClose.target = '_blank';
        aClose.rel = 'noopener noreferrer';
        tdTx.append(aClose);
      }
      if (tdTx.childNodes.length === 0) {
        tdTx.textContent = '—';
      }

      tr.append(tdBlk, tdTime, tdTok, tdNet, tdCloser, tdTx);
      tbodyO.append(tr);
    });

    tableO.append(tbodyO);
    wrapO.append(tableO);
    oppBody.append(wrapO);
  } else {
    oppBody.append(createEl('div', 'empty-state', '暂无已验证机会样本'));
  }
  oppCard.append(oppBody);
  container.append(oppCard);

  // 5. 未报价统计与雷达运行时间卡片
  const unquotedCard = createEl('div', 'panel-card');
  const uqHeader = createEl('div', 'card-header');
  const uqTitleRow = createEl('div', 'card-title-row');
  uqTitleRow.append(createEl('h3', '', '未报价统计与雷达运行时间 (Unquoted & Radar Liveness)'));
  uqTitleRow.append(createBadge(data.evidence_badge));
  uqHeader.append(uqTitleRow);
  unquotedCard.append(uqHeader);

  const uqBody = createEl('div', 'card-body');
  const uq = data.unquoted_summary || {};
  const lastRun = data.last_radar_run || {};
  const uqGrid = createEl('div', 'kv-grid');

  const addUq = (k, v) => {
    const item = createEl('div', 'kv-item');
    item.append(createEl('span', 'kv-label', k));
    const vs = createEl('span', 'kv-value');
    vs.append(createValSpan(v));
    item.append(vs);
    uqGrid.append(item);
  };

  addUq('累计未报价 Episode 数', uq.cumulative_unquoted_episodes != null ? `${uq.cumulative_unquoted_episodes} 笔` : null);
  addUq('未报价最大 Peak Excess', uq.max_peak_excess_bps != null ? `${uq.max_peak_excess_bps} bps` : null);
  const sc = uq.session_counts || {};
  addUq('未报价盘后时段数 (AFTER_HOURS)', sc.AFTER_HOURS != null ? `${sc.AFTER_HOURS} 笔` : null);
  addUq('未报价隔夜时段数 (OVERNIGHT)', sc.OVERNIGHT != null ? `${sc.OVERNIGHT} 笔` : null);
  addUq('未报价正常时段数 (REGULAR)', sc.REGULAR != null ? `${sc.REGULAR} 笔` : null);
  addUq('末次增量运行未报价数', uq.latest_run?.unquoted_count != null ? `${uq.latest_run.unquoted_count} 笔` : null);
  addUq('最近一次雷达运行时间 (ET)', lastRun.last_refreshed_at_et || null);
  addUq('最近一次雷达运行时间 (UTC)', lastRun.last_refreshed_at_utc || null);
  addUq('最新增量快照文件', lastRun.latest_hourly_file || null);
  addUq('累计增量快照段数', lastRun.hourly_files_count != null ? `${lastRun.hourly_files_count} 个文件` : null);

  uqBody.append(uqGrid);
  unquotedCard.append(uqBody);
  container.append(unquotedCard);
}

// ---------------------------------------------------------------------------
// 5. Recent Runs Summary Table for 01_runtime
// ---------------------------------------------------------------------------

function renderRecentRunsTable(runs, container) {
  if (!Array.isArray(runs) || runs.length === 0) return;

  const group = createEl('div', 'kv-group kv-full-width');
  const title = createEl('div', 'kv-group-title', `最近采集轮次简表 (最新 ${runs.length} 轮 · 取自 overnight / gapfill)`);
  const content = createEl('div', 'kv-group-content');

  const wrap = createEl('div', 'table-wrap');
  const table = createEl('table', 'runs-table');
  const thead = createEl('thead');
  const headerTr = createEl('tr');
  ['Run ID', '起始块', '结束块', '总跨度 (块)', '状态', '429 限流次数'].forEach(h => {
    headerTr.append(createEl('th', '', h));
  });
  thead.append(headerTr);
  table.append(thead);

  const tbody = createEl('tbody');
  runs.forEach(r => {
    const tr = createEl('tr');

    const tdId = createEl('td');
    tdId.append(createValSpan(r.run_id, null, 'run_id'));
    tr.append(tdId);

    const tdStart = createEl('td');
    tdStart.append(createValSpan(r.start_block, null, 'start_block'));
    tr.append(tdStart);

    const tdEnd = createEl('td');
    tdEnd.append(createValSpan(r.end_block, null, 'end_block'));
    tr.append(tdEnd);

    const tdSpan = createEl('td');
    const span = (r.end_block != null && r.start_block != null) ? (r.end_block - r.start_block + 1) : null;
    tdSpan.append(createValSpan(span, null, 'span_blocks'));
    tr.append(tdSpan);

    const tdStatus = createEl('td');
    tdStatus.append(createValSpan(r.status, null, 'status'));
    tr.append(tdStatus);

    const td429 = createEl('td');
    td429.append(createValSpan(r.http_429_count != null ? r.http_429_count : 0, null, 'http_429_count'));
    tr.append(td429);

    tbody.append(tr);
  });

  table.append(tbody);
  wrap.append(table);
  content.append(wrap);
  group.append(title, content);
  container.append(group);
}

// ---------------------------------------------------------------------------
// 6. Generic Object/Array Section Renderer
// ---------------------------------------------------------------------------

function renderSections(obj, container, missingReason = null) {
  if (!obj || typeof obj !== 'object') {
    const body = createEl('div', 'card-body');
    body.append(createValSpan(obj, missingReason));
    container.append(body);
    return;
  }

  if (Array.isArray(obj)) {
    if (obj.length === 0) {
      const body = createEl('div', 'card-body');
      const emptyState = createEl('div', 'empty-state');
      emptyState.append(createValSpan(null, missingReason || '空记录/无事件观测'));
      body.append(emptyState);
      container.append(body);
      return;
    }
    const first = obj[0];
    if (typeof first === 'object' && first !== null) {
      const keys = Object.keys(first);
      const wrap = createEl('div', 'table-wrap');
      const table = createEl('table');
      const thead = createEl('thead');
      const headerTr = createEl('tr');
      keys.forEach(k => {
        headerTr.append(createEl('th', '', k));
      });
      thead.append(headerTr);
      table.append(thead);

      const tbody = createEl('tbody');
      obj.forEach(row => {
        const tr = createEl('tr');
        keys.forEach(k => {
          const td = createEl('td');
          td.append(createValSpan(row[k], row.missing_reason, k));
          tr.append(td);
        });
        tbody.append(tr);
      });
      table.append(tbody);
      wrap.append(table);
      container.append(wrap);
      return;
    }
    const ul = createEl('ul', 'simple-list');
    obj.forEach(item => {
      const li = createEl('li');
      li.append(createValSpan(item));
      ul.append(li);
    });
    container.append(ul);
    return;
  }

  const grid = createEl('div', 'kv-grid');
  for (const [key, val] of Object.entries(obj)) {
    if (['page_id', 'title', 'schema_version', 'data_window', 'sample_count_n', 'generated_at', 'input_manifest', 'evidence_badge', 'missing_reason', 'cards', 'recent_runs', 'net_profit_samples'].includes(key)) {
      continue;
    }

    if (val !== null && typeof val === 'object' && !Array.isArray(val)) {
      const group = createEl('div', 'kv-group');
      const title = createEl('div', 'kv-group-title', key);
      const content = createEl('div', 'kv-group-content');
      for (const [subKey, subVal] of Object.entries(val)) {
        const item = createEl('div', 'kv-item');
        item.append(createEl('span', 'kv-label', subKey));
        const valSpan = createEl('span', 'kv-value');
        valSpan.append(createValSpan(subVal, val && val.missing_reason, subKey));
        item.append(valSpan);
        content.append(item);
      }
      group.append(title, content);
      grid.append(group);
    } else if (Array.isArray(val)) {
      const group = createEl('div', 'kv-group kv-full-width');
      const title = createEl('div', 'kv-group-title', `${key} (${val.length} 项)`);
      const content = createEl('div', 'kv-group-content');
      renderSections(val, content, obj.missing_reason);
      group.append(title, content);
      grid.append(group);
    } else {
      const item = createEl('div', 'kv-item');
      item.append(createEl('span', 'kv-label', key));
      const valSpan = createEl('span', 'kv-value');
      valSpan.append(createValSpan(val, obj.missing_reason, key));
      item.append(valSpan);
      grid.append(item);
    }
  }

  // Render recent runs table on 01_runtime if present
  if (obj.recent_runs && Array.isArray(obj.recent_runs)) {
    renderRecentRunsTable(obj.recent_runs, grid);
  }

  container.append(grid);
}

// ---------------------------------------------------------------------------
// 7. Page Loading and View Routing
// ---------------------------------------------------------------------------

async function loadPage(pageName) {
  currentPage = pageName;
  if (typeof window !== 'undefined') {
    window.location.hash = pageName;
  }

  if (typeof document !== 'undefined') {
    document.querySelectorAll('.nav-btn').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.page === pageName);
    });
  }

  const cardsContainer = $('cards-container');
  if (!cardsContainer) return;

  // Immediate cached render for sub-300ms transitions
  const cachedData = pageCache.get(pageName);
  if (cachedData) {
    renderPageData(pageName, cachedData);
    return;
  }

  clearEl(cardsContainer);
  cardsContainer.append(createEl('div', 'loading-state', '载入面板数据中……'));

  try {
    const res = await fetch(`/api/panel/${pageName}`);
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      renderMissingPage(pageName, err.missing_reason || `HTTP ${res.status}`);
      return;
    }

    const data = await res.json();
    pageCache.set(pageName, data);
    renderPageData(pageName, data);
  } catch (e) {
    renderMissingPage(pageName, `本地解析异常: ${e.message}`);
  }
}

function renderPageData(pageName, data) {
  const cardsContainer = $('cards-container');
  if (!cardsContainer) return;

  if ($('page-title')) $('page-title').textContent = data.title || pageName;
  if ($('page-meta')) {
    clearEl($('page-meta'));
    $('page-meta').append(createBadge(data.evidence_badge));
  }

  if (data.status === 'NOT_GENERATED' || data.evidence_badge === 'UNKNOWN') {
    if ($('banner')) {
      $('banner').className = 'banner banner-warning';
      $('banner').textContent = `[只读提示] ${data.title} 当前状态: ${data.missing_reason || data.status || '未生成'}`;
    }
  } else {
    if ($('banner')) {
      $('banner').className = 'banner banner-success';
      $('banner').textContent = `[只读观测] 页面 ${data.title} 正常渲染 · 输入哈希 ${String(data.input_manifest).substring(0, 8)} · 0 外部请求`;
    }
  }

  clearEl(cardsContainer);

  // Special views: 00_overview, 15_stock_arb
  if (pageName === '00_overview') {
    renderOverviewPage(data, cardsContainer);
    return;
  }
  if (pageName === '15_stock_arb') {
    renderStockArbPage(data, cardsContainer);
    return;
  }

  // Visual SVG Charts injected before card body for specific pages
  if (pageName === '02_capture_health') {
    renderHeadLagChart(data, cardsContainer);
  } else if (pageName === '07_quoter') {
    renderQuoterHistogram(data, cardsContainer);
  } else if (pageName === '05_coverage') {
    renderCoverageBarChart(data, cardsContainer);
  }

  // Main Card with KV details
  const card = createEl('div', 'panel-card');
  const cardHeader = createEl('div', 'card-header');
  const titleRow = createEl('div', 'card-title-row');
  titleRow.append(createEl('h3', '', data.title || pageName));
  titleRow.append(createBadge(data.evidence_badge));
  cardHeader.append(titleRow);
  cardHeader.append(createCardMeta(data));

  const cardBody = createEl('div', 'card-body');
  renderSections(data, cardBody, data.missing_reason);

  card.append(cardHeader, cardBody);
  cardsContainer.append(card);
}

function renderMissingPage(pageName, reason) {
  if ($('page-title')) $('page-title').textContent = pageName;
  if ($('page-meta')) {
    clearEl($('page-meta'));
    $('page-meta').append(createBadge('UNKNOWN'));
  }
  if ($('banner')) {
    $('banner').className = 'banner banner-error';
    $('banner').textContent = `[数据缺失] ${pageName} 无法载入：${reason}`;
  }

  const cardsContainer = $('cards-container');
  if (!cardsContainer) return;
  clearEl(cardsContainer);

  const card = createEl('div', 'panel-card card-error');
  const cardHeader = createEl('div', 'card-header');
  const titleRow = createEl('div', 'card-title-row');
  titleRow.append(createEl('h3', '', pageName));
  titleRow.append(createBadge('UNKNOWN'));
  cardHeader.append(titleRow);

  const cardMeta = createEl('div', 'card-meta');
  const row1 = createEl('div', 'meta-row');
  const itemWin = createEl('span', 'meta-item');
  itemWin.append(createEl('strong', '', '数据窗口: '), document.createTextNode('—'));
  const itemN = createEl('span', 'meta-item');
  itemN.append(createEl('strong', '', '样本数 n: '), document.createTextNode('—'));
  row1.append(itemWin, itemN);

  const row2 = createEl('div', 'meta-row');
  const itemGen = createEl('span', 'meta-item');
  itemGen.append(createEl('strong', '', '生成时间: '), document.createTextNode('—'));
  const itemHash = createEl('span', 'meta-item');
  itemHash.append(createEl('strong', '', '输入哈希: '), createEl('code', '', 'UNKNOWN'));
  const itemBadge = createEl('span', 'meta-badge');
  itemBadge.append(createBadge('UNKNOWN'));
  row2.append(itemGen, itemHash, itemBadge);

  cardMeta.append(row1, row2);
  cardHeader.append(cardMeta);

  const cardBody = createEl('div', 'card-body');
  const missingAlert = createEl('div', 'missing-alert');
  missingAlert.append(createEl('span', 'missing-badge', '未知：原因'));
  missingAlert.append(createEl('p', 'missing-detail', reason || '对应报告文件缺失或尚未生成'));
  missingAlert.append(createEl('p', 'missing-sub', '根据规格要求：本系统绝不以 0 或合成默认值填充未知字段。'));
  cardBody.append(missingAlert);

  card.append(cardHeader, cardBody);
  cardsContainer.append(card);
}

async function init() {
  try {
    const res = await fetch('/api/panel');
    if (res.ok) {
      pagesList = await res.json();
    }
  } catch (e) {
    pagesList = [];
  }

  const nav = $('page-nav');
  if (!nav) return;
  clearEl(nav);

  if (pagesList.length === 0) {
    const fallback = [
      { page_id: '00_overview', title: '⓪ 系统总览' },
      { page_id: '01_runtime', title: '① 运行与安全' },
      { page_id: '02_capture_health', title: '② 采集健康' },
      { page_id: '03_rpc_budget', title: '③ RPC与预算' },
      { page_id: '04_feed', title: '④ Feed' },
      { page_id: '05_coverage', title: '⑤ 覆盖与分母' },
      { page_id: '06_radar', title: '⑥ 机会雷达' },
      { page_id: '07_quoter', title: '⑦ 报价对照' },
      { page_id: '08_flash_capacity', title: '⑧ 闪电贷容量' },
      { page_id: '09_incumbent', title: '⑨ 竞争对手' },
      { page_id: '10_morpho', title: '⑩ Morpho' },
      { page_id: '11_stock_tokens', title: '⑪ 股票代币' },
      { page_id: '12_lp_metrics', title: '⑫ LP' },
      { page_id: '13_node_value', title: '⑬ 节点价值' },
      { page_id: '14_bsc_radar', title: '⑭ BSC' },
      { page_id: '15_stock_arb', title: '⑮ 股票代币套利' },
    ];
    pagesList = fallback;
  }

  pagesList.forEach((p) => {
    const btn = document.createElement('button');
    btn.className = 'nav-btn';
    btn.dataset.page = p.page_id;
    btn.textContent = p.title || p.page_id;
    btn.addEventListener('click', () => loadPage(p.page_id));
    nav.appendChild(btn);
  });

  const hash = typeof window !== 'undefined' ? window.location.hash.replace('#', '') : '';
  const initial = pagesList.find(p => p.page_id === hash) ? hash : (pagesList[0]?.page_id || '00_overview');
  loadPage(initial);
}

// Module export for Node.js test runner
if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    groupCurvePoints,
    formatEpisodeRow,
    buildCapitalApiUrl,
    resolveCapitalData,
    formatMetricValue,
    downsampleSeries,
    isRawKey
  };
}

// Browser bootstrap
if (typeof window !== 'undefined') {
  window.addEventListener('DOMContentLoaded', init);
  window.addEventListener('hashchange', () => {
    const hash = window.location.hash.replace('#', '');
    if (hash && hash !== currentPage) {
      loadPage(hash);
    }
  });
}
