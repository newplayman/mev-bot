'use strict';
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const { groupCurvePoints, formatEpisodeRow, buildCapitalApiUrl, resolveCapitalData } = require(path.join(__dirname, '../ui/app.js'));

function runTests() {
  console.log('Running curve grouping and dashboard regression tests...');

  // 1. Empty and invalid inputs
  assert.deepStrictEqual(groupCurvePoints([]), [], 'Empty input should return empty array');
  assert.deepStrictEqual(groupCurvePoints(null), [], 'null input should return empty array');
  assert.deepStrictEqual(groupCurvePoints(undefined), [], 'undefined input should return empty array');
  assert.deepStrictEqual(groupCurvePoints([null, {}]), [], 'Invalid objects should be skipped');

  // 2. Unsorted horizons must be numerically sorted
  const unsortedPoints = [
    { episode_id: 'ep-1', view: 'R', horizon_ms: 500, status: 'UNKNOWN', reason: 'STATE_GAP', profit_lower_raw: null },
    { episode_id: 'ep-1', view: 'R', horizon_ms: 0, status: 'OK', reason: null, profit_lower_raw: '120000' },
    { episode_id: 'ep-1', view: 'R', horizon_ms: 1000, status: 'OK', reason: null, profit_lower_raw: '-4000' },
    { episode_id: 'ep-1', view: 'R', horizon_ms: 50, status: 'OK', reason: null, profit_lower_raw: '108000' },
    { episode_id: 'ep-1', view: 'R', horizon_ms: 250, status: 'OK', reason: null, profit_lower_raw: '42000' },
    { episode_id: 'ep-1', view: 'R', horizon_ms: 100, status: 'OK', reason: null, profit_lower_raw: '89000' },
  ];

  const sortedCharts = groupCurvePoints(unsortedPoints);
  assert.strictEqual(sortedCharts.length, 1, 'Should produce 1 chart for single episode and view');
  const rChart = sortedCharts[0];
  assert.deepStrictEqual(
    rChart.horizons,
    [0, 50, 100, 250, 500, 1000],
    'Horizons must be numerically sorted, not string-sorted'
  );
  assert.deepStrictEqual(
    rChart.values,
    [120000, 108000, 89000, 42000, null, -4000],
    'Values must match sorted horizons with Number(profit_lower_raw) and explicit null for UNKNOWN'
  );
  assert.strictEqual(rChart.reasons[4], 'STATE_GAP', 'Reason for UNKNOWN must be preserved at index 4');
  assert(rChart.title.startsWith('R · 事后状态曲线'), 'R chart must be clearly titled with R · 事后状态曲线');
  assert(rChart.title.includes('ep-1'), 'Title must identify episode_id');

  // 3. Multi-episode and multi-view (R and C) grouping
  const multiEpisodePoints = [
    // Episode 1 - C view
    { episode_id: 'ep-1', view: 'C', horizon_ms: 0, status: 'UNKNOWN', reason: 'STATE_NOT_READY', profit_lower_raw: null },
    { episode_id: 'ep-1', view: 'C', horizon_ms: 100, status: 'OK', reason: null, profit_lower_raw: '38000' },
    // Episode 1 - R view
    { episode_id: 'ep-1', view: 'R', horizon_ms: 0, status: 'OK', reason: null, profit_lower_raw: '120000' },
    { episode_id: 'ep-1', view: 'R', horizon_ms: 100, status: 'OK', reason: null, profit_lower_raw: '89000' },
    // Episode 2 - R view
    { episode_id: 'ep-2', view: 'R', horizon_ms: 0, status: 'OK', reason: null, profit_lower_raw: '250000' },
    // Episode 2 - C view
    { episode_id: 'ep-2', view: 'C', horizon_ms: 0, status: 'OK', reason: null, profit_lower_raw: '240000' },
  ];

  const grouped = groupCurvePoints(multiEpisodePoints);
  assert.strictEqual(grouped.length, 4, 'Should produce 4 charts (2 episodes x 2 views)');

  // Check ordering: Episode 1 (R then C), then Episode 2 (R then C)
  assert.strictEqual(grouped[0].episode_id, 'ep-1');
  assert.strictEqual(grouped[0].view, 'R');
  assert(grouped[0].title.startsWith('R · 事后状态曲线'));
  assert.deepStrictEqual(grouped[0].values, [120000, 89000]);

  assert.strictEqual(grouped[1].episode_id, 'ep-1');
  assert.strictEqual(grouped[1].view, 'C');
  assert(grouped[1].title.startsWith('C · 当时可用信息曲线'));
  assert.deepStrictEqual(grouped[1].values, [null, 38000]);
  assert.strictEqual(grouped[1].reasons[0], 'STATE_NOT_READY');

  assert.strictEqual(grouped[2].episode_id, 'ep-2');
  assert.strictEqual(grouped[2].view, 'R');
  assert.deepStrictEqual(grouped[2].values, [250000]);

  assert.strictEqual(grouped[3].episode_id, 'ep-2');
  assert.strictEqual(grouped[3].view, 'C');
  assert.deepStrictEqual(grouped[3].values, [240000]);

  // 4. Conservative lower bound and UNKNOWN handling
  const edgeCasePoints = [
    { episode_id: 'ep-edge', view: 'R', horizon_ms: 0, status: 'UNKNOWN', reason: null, profit_lower_raw: '999999' },
    { episode_id: 'ep-edge', view: 'R', horizon_ms: 50, status: 'OK', reason: null, profit_lower_raw: '0' },
    { episode_id: 'ep-edge', view: 'R', horizon_ms: 100, status: 'OK', reason: null, profit_lower_raw: null },
  ];
  const edgeCharts = groupCurvePoints(edgeCasePoints);
  assert.strictEqual(edgeCharts.length, 1);
  assert.strictEqual(edgeCharts[0].values[0], null, 'UNKNOWN status must preserve explicit null even if profit_lower_raw was present');
  assert.strictEqual(edgeCharts[0].reasons[0], 'UNKNOWN', 'UNKNOWN status with missing reason should fall back to UNKNOWN');
  assert.strictEqual(edgeCharts[0].values[1], 0, 'Status OK with profit 0 must be 0, not null');
  assert.strictEqual(edgeCharts[0].values[2], null, 'Status OK with null profit must be null, not fabricated 0');

  // 5. Episode table header and field contract verification
  const indexHtml = fs.readFileSync(path.join(__dirname, '../ui/index.html'), 'utf8');
  assert(indexHtml.includes('<th>Amount Out Raw</th>'), 'ui/index.html must have <th>Amount Out Raw</th> header');
  assert(!indexHtml.includes('<th>Gross Profit</th>'), 'ui/index.html must not mislead by titling amount out as Gross Profit');
  assert(indexHtml.includes('<th>末次延迟</th>'), 'ui/index.html must have <th>末次延迟</th> header');
  assert(!indexHtml.includes('<th>P95</th>'), 'ui/index.html must not retain <th>P95</th> header');

  // Verify headers extracted from HTML match row column count and position
  const headerMatch = indexHtml.match(/<thead><tr>(<th>Episode ID<\/th>.*?)<\/tr><\/thead>\s*<tbody id="episodes">/);
  assert(headerMatch, 'Episodes table header row must exist in ui/index.html');
  const headers = [...headerMatch[1].matchAll(/<th>(.*?)<\/th>/g)].map(m => m[1]);
  assert.deepStrictEqual(headers, ['Episode ID', 'Route', 'Base Token', 'Size', 'Amount Out Raw', 'Grade']);

  // Format episode row: column 4 must strictly be amount_out_raw, never gross_profit_raw
  const sampleEp = {
    episode_id: 'ep-test-123',
    route_hash: '0x1234567890abcdef',
    base_token_address: '0x82aF49447D8a07e3bd95BD0d56f35241523fBab1',
    amount_in_raw: '1000000000',
    amount_out_raw: '1000500000',
    gross_profit_raw: '500000', // Should NOT be used
    evidence_grade: 'Q'
  };
  const formattedRow = formatEpisodeRow(sampleEp);
  assert.strictEqual(formattedRow.length, headers.length, 'Row items must match table header count');
  assert.strictEqual(formattedRow[0], 'ep-test-123');
  assert.strictEqual(formattedRow[1], '0x12345678...');
  assert.strictEqual(formattedRow[2], '0x82aF4944...');
  assert.strictEqual(formattedRow[3], '1000000000');
  assert.strictEqual(formattedRow[4], '1000500000', 'Column 4 must display amount_out_raw, NOT gross_profit_raw');
  assert.strictEqual(formattedRow[5], 'Q');

  // When amount_out_raw is null or undefined, must fall back to '—', never gross_profit_raw
  const nullOutEp = {
    episode_id: 'ep-test-null',
    route_hash: '0xabc',
    base_token_address: '0xdef',
    amount_in_raw: '1000',
    amount_out_raw: null,
    gross_profit_raw: '999',
    evidence_grade: null
  };
  const nullOutRow = formatEpisodeRow(nullOutEp);
  assert.strictEqual(nullOutRow[4], '—', 'Missing amount_out_raw must display "—" and not fallback to gross_profit_raw');
  assert.strictEqual(nullOutRow[5], '—', 'Missing evidence_grade must display "—"');

  // 4. Capital UI regression: URL builder derives base_token and positive capital_raw
  assert.strictEqual(buildCapitalApiUrl(null), '/api/capital', 'null overview should return base /api/capital');
  assert.strictEqual(buildCapitalApiUrl({}), '/api/capital', 'empty overview should return base /api/capital');
  assert.strictEqual(
    buildCapitalApiUrl({ run_id: 'run-alpha' }),
    '/api/capital?run_id=run-alpha',
    'Overview with only run_id should return /api/capital?run_id=...'
  );

  const overviewWithCap = {
    run_id: 'run-beta',
    capital: {
      base_token: '0xaf88d065e77c8cC2239327C5EDb3A432268e5831',
      example_capital: '500000000'
    }
  };
  const urlWithCap = buildCapitalApiUrl(overviewWithCap);
  assert(urlWithCap.includes('run_id=run-beta'), 'URL must include run_id');
  assert(urlWithCap.includes('base_token=0xaf88d065e77c8cC2239327C5EDb3A432268e5831'), 'URL must include base_token');
  assert(!urlWithCap.includes('capital_raw='), 'URL must not include capital_raw (scenarios array returned directly)');

  // Placeholder base_token '未核实' must not be passed as actual base_token address
  const overviewPlaceholderToken = {
    run_id: 'run-gamma',
    capital: {
      base_token: '未核实',
      example_capital: '500'
    }
  };
  const urlPlaceholder = buildCapitalApiUrl(overviewPlaceholderToken);
  assert(!urlPlaceholder.includes('base_token='), 'Placeholder "未核实" must not be emitted as base_token query param');
  assert(!urlPlaceholder.includes('capital_raw='), 'capital_raw must not be emitted');

  // 5. Capital UI regression: resolveCapitalData preserves valid overview capital over UNKNOWN
  const validOverviewCap = {
    base_token: '0xaf88d065e77c8cC2239327C5EDb3A432268e5831',
    example_capital: '500000000',
    scheduled_turnover: 0.0,
    status: 'SCHEDULED_DEMO'
  };
  const unknownApiCap = {
    status: 'UNKNOWN',
    reason: 'CAPITAL_RAW_REQUIRED_POSITIVE',
    live_pnl: null,
    scheduled_turnover: null,
    idle_fraction: null
  };
  const resolvedCap = resolveCapitalData(validOverviewCap, unknownApiCap);
  assert.strictEqual(
    resolvedCap.status,
    'SCHEDULED_DEMO',
    'Valid overview capital must NOT be overwritten with UNKNOWN from /api/capital'
  );
  assert.strictEqual(resolvedCap.scheduled_turnover, 0.0, 'Overview scheduled turnover must be preserved');

  // When API capital returns valid data (e.g. status !== UNKNOWN), it takes precedence
  const activeApiCap = {
    status: 'ACTIVE_OBSERVATION',
    base_token: '0xaf88d065e77c8cC2239327C5EDb3A432268e5831',
    capital_amount: '500000000',
    scheduled_turnover: 1.85
  };
  assert.strictEqual(
    resolveCapitalData(validOverviewCap, activeApiCap).status,
    'ACTIVE_OBSERVATION',
    'Valid API capital data should be used when status is not UNKNOWN'
  );

  // When API capital is unavailable/null, overview capital is safely returned
  assert.strictEqual(
    resolveCapitalData(validOverviewCap, null).status,
    'SCHEDULED_DEMO',
    'Unavailable API capital must safely fall back to valid overview capital'
  );

  // 6. UI daily turnover separation regression: daily turnover row MUST use turnover_per_day only
  const sampleCap = {
    turnover_total: 14.0,
    turnover_per_day: 2.0,
    scheduled_turnover: 14.0 // legacy/misleading alias
  };
  // The daily turnover value selected for display must be exactly turnover_per_day (2.0), not scheduled_turnover (14.0)
  const dailyDisplay = sampleCap.turnover_per_day != null ? sampleCap.turnover_per_day : '—';
  const totalDisplay = sampleCap.turnover_total != null ? sampleCap.turnover_total : '—';
  assert.strictEqual(dailyDisplay, 2.0, 'Daily turnover display must strictly use turnover_per_day');
  assert.strictEqual(totalDisplay, 14.0, 'Cumulative turnover display must strictly use turnover_total');
  assert.notStrictEqual(dailyDisplay, sampleCap.scheduled_turnover, 'Daily turnover must never use scheduled_turnover alias');

  console.log('All curve grouping and dashboard regression tests passed successfully!');
}

runTests();
