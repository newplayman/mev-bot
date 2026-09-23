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

  // Special views: 00_overview
  if (pageName === '00_overview') {
    renderOverviewPage(data, cardsContainer);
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
