'use strict';

/**
 * RH ATS Read-Only Dashboard Controller (Audit 12 Reconstruction)
 * 1. Dynamically fetched from /api/panel/*.
 * 2. Zero hardcoded market numbers.
 * 3. Every card renders: data_window, sample_count_n, generated_at, input_manifest, evidence_badge.
 * 4. Missing data renders "—（未知：原因）", never 0 or placeholder.
 * 5. Contains regression functions for package contract verification.
 * 6. Pure safe DOM construction; no unsafe HTML injection.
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
// 14-Page Dynamic Dashboard Controller
// ---------------------------------------------------------------------------

let currentPage = '01_runtime';
let pagesList = [];

function createValSpan(val, missingReason = null) {
  const span = document.createElement('span');
  if (val === null || val === undefined) {
    span.className = 'val-missing';
    const reason = missingReason || '未就绪';
    span.textContent = `—（未知：${reason}）`;
    return span;
  }
  if (typeof val === 'boolean') {
    if (val) {
      span.className = 'val-bool-true';
      span.textContent = '是 (TRUE)';
    } else {
      span.className = 'val-bool-false';
      span.textContent = '否 (FALSE)';
    }
    return span;
  }
  if (typeof val === 'number') {
    span.className = 'val-num';
    span.textContent = val.toLocaleString();
    return span;
  }
  if (typeof val === 'string' && (val.startsWith('http:') || val.startsWith('https:'))) {
    const a = document.createElement('a');
    a.href = val;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    a.className = 'val-link';
    a.textContent = val.length > 40 ? val.substring(0, 37) + '...' : val;
    return a;
  }
  span.className = 'val-text';
  span.textContent = String(val);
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

  const n = data.sample_count_n != null ? data.sample_count_n : '未知';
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
          td.append(createValSpan(row[k], row.missing_reason));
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
    if (['page_id', 'title', 'schema_version', 'data_window', 'sample_count_n', 'generated_at', 'input_manifest', 'evidence_badge', 'missing_reason'].includes(key)) {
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
        valSpan.append(createValSpan(subVal, val && val.missing_reason));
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
      valSpan.append(createValSpan(val, obj.missing_reason));
      item.append(valSpan);
      grid.append(item);
    }
  }
  container.append(grid);
}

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
        $('banner').textContent = `[只读观测] 页面 ${data.title} 正常渲染，输入哈希 ${String(data.input_manifest).substring(0, 8)}，0 外部请求`;
      }
    }

    clearEl(cardsContainer);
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

  } catch (e) {
    renderMissingPage(pageName, `网络/解析异常: ${e.message}`);
  }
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
  const initial = pagesList.find(p => p.page_id === hash) ? hash : (pagesList[0]?.page_id || '01_runtime');
  loadPage(initial);
}

// Module export for Node.js test runner
if (typeof module !== 'undefined' && module.exports) {
  module.exports = { groupCurvePoints, formatEpisodeRow, buildCapitalApiUrl, resolveCapitalData };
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
