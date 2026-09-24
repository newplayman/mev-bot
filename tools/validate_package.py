#!/usr/bin/env python3
"""Offline structure/SQL/contract checks. NOT a Rust compiler or RH integration test."""
from __future__ import annotations
import re
from pathlib import Path
import hashlib,importlib.util,json,os,re,shutil,sqlite3,subprocess,sys,tomllib,unittest
import yaml,jsonschema
ROOT=Path(__file__).resolve().parents[1]

# Ensure cargo, node, and user local binaries are detected in non-interactive environments
extra_paths = [str(Path.home() / '.cargo/bin'), str(Path.home() / '.local/bin'), '/usr/local/bin']
current_paths = os.environ.get('PATH', '').split(os.pathsep)
for ep in extra_paths:
    if ep not in current_paths:
        current_paths.insert(0, ep)
os.environ['PATH'] = os.pathsep.join(current_paths)

spec=importlib.util.spec_from_file_location('budget_estimator',ROOT/'tools/budget_estimator.py')
budget=importlib.util.module_from_spec(spec);spec.loader.exec_module(budget)

def db():
    c=sqlite3.connect(':memory:');c.executescript((ROOT/'rust/migrations/0001_initial.sql').read_text());return c
class PackageTests(unittest.TestCase):
    def test_01_docs_exist(self):
        for n in ['01_DEVELOPMENT_SPEC_CN.md','02_ACCEPTANCE_SPEC_CN.md','03_AGENT_TASK_CN.md','04_SOURCES_AND_LIMITATIONS_CN.md','05_RUST_DATABASE_ENGINEERING_CN.md','06_DASHBOARD_API_SPEC_CN.md','07_IMPLEMENTATION_STATUS_CN.md']:self.assertTrue((ROOT/n).exists(),n)
    def test_02_json_files_parse(self):
        for p in ROOT.rglob('*.json'):
            if 'data' not in p.parts:json.loads(p.read_text())
    def test_03_toml_files_parse(self):
        for p in ROOT.rglob('*.toml'):tomllib.loads(p.read_text())
    def test_04_yaml_parses(self):
        for p in ROOT.rglob('*.yaml'):yaml.safe_load(p.read_text())
    def test_05_schemas_are_valid(self):
        for p in (ROOT/'schemas').glob('*.json'):jsonschema.Draft202012Validator.check_schema(json.loads(p.read_text()))
    def test_06_demo_matches_schema(self):
        pairs = [
            ('fixtures/dashboard.demo.json', 'schemas/dashboard.schema.json'),
            ('fixtures/chain_manifest.demo.json', 'schemas/chain_manifest.schema.json'),
            ('fixtures/rpc_capabilities.demo.json', 'schemas/rpc_capabilities.schema.json'),
            ('fixtures/cost_forecast.demo.json', 'schemas/cost_forecast.schema.json'),
            ('fixtures/environment_report.demo.json', 'schemas/environment_report.schema.json'),
            ('fixtures/coverage_gaps.demo.json', 'schemas/coverage_gaps.schema.json'),
            ('fixtures/curves.demo.json', 'schemas/curves.schema.json'),
            ('fixtures/capital.demo.json', 'schemas/capital.schema.json'),
            ('fixtures/run_verdict.demo.json', 'schemas/run_verdict.schema.json'),
        ]
        for f, s in pairs:
            jsonschema.validate(json.loads((ROOT/f).read_text()), json.loads((ROOT/s).read_text()))
    def test_07_provider_template_matches_schema(self):
        jsonschema.validate(json.loads((ROOT/'templates/provider_evidence.template.json').read_text()),json.loads((ROOT/'schemas/provider_registry.schema.json').read_text()))
    def test_08_actual_providers_disabled(self):
        c=tomllib.loads((ROOT/'config/providers.example.toml').read_text());self.assertFalse(c['safety']['network_authorized']);self.assertTrue(all(not p['enabled'] for p in c['providers']))
    def test_09_same_keygroup_shared(self):
        c=tomllib.loads((ROOT/'config/demo.toml').read_text());self.assertEqual(c['providers'][0]['quota_id'],c['providers'][1]['quota_id']);self.assertEqual(c['providers'][0]['rate_id'],c['providers'][1]['rate_id'])
    def test_10_safety_flags(self):
        for n in ['demo.toml','providers.example.toml']:
            c=tomllib.loads((ROOT/'config'/n).read_text());self.assertFalse(c['safety']['signing_enabled']);self.assertFalse(c['safety']['broadcast_enabled']);self.assertFalse(c['safety']['paid_authorized'])
    def test_11_provider_refs_exist(self):
        for n in ['demo.toml','providers.example.toml']:
            c=tomllib.loads((ROOT/'config'/n).read_text());qs={q['id'] for q in c['quotas']};rs={r['id'] for r in c['rates']}
            for p in c['providers']:self.assertIn(p['quota_id'],qs);self.assertIn(p['rate_id'],rs)
    def test_12_sql_migration(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "test_migration.sqlite"
            c = sqlite3.connect(db_path)
            c.execute("PRAGMA foreign_keys = ON")
            # Step 1: Migration 0001
            c.executescript((ROOT/'rust/migrations/0001_initial.sql').read_text())
            t1 = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertEqual(len(t1), 11)

            # Step 2: Migration 0002
            c.executescript((ROOT/'rust/migrations/0002_curve_point_anchors.sql').read_text())
            cols_cp = {r[1] for r in c.execute("PRAGMA table_info(curve_points)").fetchall()}
            self.assertIn("selected_anchor_id", cols_cp)
            self.assertIn("target_time_ms", cols_cp)

            # Step 3: Migration 0003
            c.executescript((ROOT/'rust/migrations/0003_opportunity_windows_and_mode.sql').read_text())
            t3 = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertEqual(len(t3), 14)
            self.assertIn("opportunity_windows", t3)
            self.assertIn("scoped_dashboard_snapshots", t3)
            self.assertIn("database_metadata", t3)
            cols_ce = {r[1] for r in c.execute("PRAGMA table_info(capital_events)").fetchall()}
            self.assertIn("base_token_address", cols_ce)

            # Step 4: Migration 0004
            c.executescript((ROOT/'rust/migrations/0004_opportunity_quote_samples.sql').read_text())
            t4 = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertEqual(len(t4), 15)
            self.assertIn("opportunity_quote_samples", t4)
            cols_oqs = {r[1] for r in c.execute("PRAGMA table_info(opportunity_quote_samples)").fetchall()}
            self.assertIn("sample_id", cols_oqs)
            self.assertIn("window_id", cols_oqs)
            self.assertIn("net_profit_raw", cols_oqs)
            self.assertIn("cost_micro_units", cols_oqs)

            # Step 5: Migration 0005
            sql_0005 = (ROOT/'rust/migrations/0005_lifecycle_scenarios_and_evidence_integrity.sql').read_bytes()
            hash_0005 = hashlib.sha256(sql_0005).hexdigest()
            self.assertEqual(hash_0005, "d737e7c0331d2794fb7896d12548aa4e195fff3a44a353c511c030b1ecf87160")
            c.executescript(sql_0005.decode('utf-8'))
            t5 = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertEqual(len(t5), 17)
            self.assertIn("capital_scenarios", t5)
            self.assertIn("opportunity_observation_ledger", t5)
            cols_cp5 = {r[1] for r in c.execute("PRAGMA table_info(curve_points)").fetchall()}
            self.assertIn("actual_state_time_ms", cols_cp5)
            cols_ow5 = {r[1] for r in c.execute("PRAGMA table_info(opportunity_windows)").fetchall()}
            self.assertIn("window_seq", cols_ow5)
            self.assertIn("status", cols_ow5)
            self.assertIn("close_reason", cols_ow5)
            cols_ce5 = {r[1] for r in c.execute("PRAGMA table_info(capital_events)").fetchall()}
            self.assertIn("scenario_id", cols_ce5)

            # Step 6: Migration 0006
            sql_0006 = (ROOT/'rust/migrations/0006_view_aware_curves_and_source_evidence_integrity.sql').read_text()
            c.executescript(sql_0006)
            cols_cp6 = {r[1] for r in c.execute("PRAGMA table_info(curve_points)").fetchall()}
            self.assertIn("received_at_ms", cols_cp6)
            self.assertIn("reconstructed_at_ms", cols_cp6)
            cols_ce6 = {r[1] for r in c.execute("PRAGMA table_info(capital_events)").fetchall()}
            self.assertIn("knowledge_ready_at_ms", cols_ce6)

            # Check integrity
            self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            c.close()
    def test_13_sql_negative_budget_rejected(self):
        c=db()
        with self.assertRaises(sqlite3.IntegrityError):c.execute("INSERT INTO quota_accounts VALUES('a','p','CU',-1,0)")
    def test_14_sql_overspend_rejected(self):
        c=db();c.execute("INSERT INTO quota_accounts VALUES('a','p','CU',10,9)")
        with self.assertRaises(sqlite3.IntegrityError):c.execute("UPDATE quota_accounts SET spent_micro_units=11")
    def test_15_sql_conditional_reserve(self):
        c=db();c.execute("INSERT INTO quota_accounts VALUES('a','p','CU',10,9)");n=c.execute("UPDATE quota_accounts SET spent_micro_units=spent_micro_units+2 WHERE quota_id='a' AND 2<=hard_cap_micro_units-spent_micro_units").rowcount;self.assertEqual(n,0)
    def test_16_sql_live_pnl_rejected(self):
        c=db()
        with self.assertRaises(sqlite3.IntegrityError):c.execute("INSERT INTO runs VALUES('x','OBSERVATION','x',0,1,'100','h')")
    def test_17_sql_bad_raw_amount_rejected(self):
        c=db();c.execute("INSERT INTO runs VALUES('x','OBSERVATION','x',0,1,NULL,'h')")
        with self.assertRaises(sqlite3.IntegrityError):c.execute("INSERT INTO episodes VALUES('e','x','r','t','1.5','Q',NULL,NULL)")
    def test_18_sql_unknown_profit_rejected(self):
        c=db();c.execute("INSERT INTO runs VALUES('x','OBSERVATION','x',0,1,NULL,'h')");c.execute("INSERT INTO episodes VALUES('e','x','r','t','1','Q',NULL,NULL)")
        with self.assertRaises(sqlite3.IntegrityError):c.execute("INSERT INTO curve_points VALUES('e','C',50,'UNKNOWN','GAP','3',NULL)")
    def test_19_sql_zero_lock_rejected(self):
        c=db();c.execute("INSERT INTO runs VALUES('x','OBSERVATION','x',0,1,NULL,'h')");c.execute("INSERT INTO episodes VALUES('e','x','r','t','1','Q',NULL,NULL)")
        with self.assertRaises(sqlite3.IntegrityError):c.execute("INSERT INTO capital_events VALUES('c','x','e','1',1,1,1)")
    def test_20_budget_tariff(self):
        self.assertEqual(budget.estimate_provider('a','CU',{}, {},1000,'0.04')['units'],'40.00')
    def test_21_unknown_cost_not_zero(self):self.assertIsNone(budget.estimate_provider('a','CU',{'x':1},{})['units'])
    def test_22_example_arithmetic(self):self.assertEqual(budget.examples()[0]['units'],'10400000.00')
    def test_23_no_cross_provider_total(self):self.assertNotIn('total_units',{'providers':budget.examples()})
    def test_24_js_syntax(self):
        p=subprocess.run(['node','--check',str(ROOT/'ui/app.js')],capture_output=True,text=True);self.assertEqual(p.returncode,0,p.stderr)
    def test_25_no_unsafe_dom_or_cdn(self):
        s=(ROOT/'ui/app.js').read_text();self.assertNotIn('innerHTML',s);self.assertNotIn('https://',s);self.assertNotIn('ws://',s)
    def test_26_demo_is_synthetic(self):
        d=json.loads((ROOT/'fixtures/dashboard.demo.json').read_text());self.assertEqual(d['data_kind'],'DEMO_SYNTHETIC');self.assertIsNone(d['live_pnl']);self.assertFalse(d['market_ready'])
    def test_27_curves_are_six_points(self):
        d=json.loads((ROOT/'fixtures/dashboard.demo.json').read_text())
        for c in d['curves']:self.assertEqual(c['horizons'],[0,50,100,250,500,1000]);self.assertEqual(len(c['values']),6);self.assertTrue(any(v is None for v in c['values']))
    def test_28_no_fabricated_lock(self):
        self.assertIn('NOT compiled',(ROOT/'rust/Cargo.toml').read_text());self.assertTrue((ROOT/'scripts/bootstrap_build.sh').exists())
    def test_29_http_client_single_module(self):
        for p in (ROOT/'rust/src').glob('*.rs'):
            if 'reqwest::Client' in p.read_text():self.assertEqual(p.name,'transport.rs')
    def test_30_unimplemented_is_explicit(self):
        self.assertIn('FORMAL_MARKET_PIPELINE_NOT_IMPLEMENTED',(ROOT/'rust/src/main.rs').read_text());self.assertIn('EXACT_AMM_AND_HOOK_ADAPTER_REQUIRED',(ROOT/'rust/src/models.rs').read_text())
    def test_31_rs_modules_exist(self):
        for m in re.findall(r'(?:pub )?mod (\w+);',(ROOT/'rust/src/lib.rs').read_text()):self.assertTrue((ROOT/f'rust/src/{m}.rs').exists())
    def test_32_baseline_is_preserved(self):
        self.assertIn('开发规格 v1.0',(ROOT/'baseline/v1.0_original_CN.md').read_text());self.assertIn('## 19. 多 RPC 池',(ROOT/'01_DEVELOPMENT_SPEC_CN.md').read_text())
    def test_33_no_loopback_override(self):
        c=tomllib.loads((ROOT/'config/demo.toml').read_text());self.assertEqual(c['listen'],'127.0.0.1:8787')
    def test_34_config_separates_demo(self):
        a=tomllib.loads((ROOT/'config/demo.toml').read_text());b=tomllib.loads((ROOT/'config/providers.example.toml').read_text());self.assertNotEqual(a['database'],b['database'])
    def test_35_formal_plan_not_runtime(self):
        c=yaml.safe_load((ROOT/'config/full_research_plan.example.yaml').read_text());self.assertEqual(c['implementation_status'],'TARGET_CONTRACT_NOT_RUNTIME_CONFIG');self.assertFalse(c['rpc_pool']['majority_vote_is_consensus_proof'])
    def test_36_pricing_correction_documented(self):
        s=(ROOT/'01_DEVELOPMENT_SPEC_CN.md').read_text();self.assertIn('0.0002 CU/byte',s);self.assertIn('是错误',s)
    def test_37_rust_unit_tests_present(self):
        s1 = (ROOT/'rust/tests/contracts.rs').read_text()
        self.assertGreaterEqual(s1.count('#[test]') + s1.count('#[tokio::test]'), 35)
        for req_fn in ['amount_rejects_float', 'budget_overflow_rejected', 'capital_is_not_double_used', 'blocked_write_methods', 'config_cannot_enable_broadcast', 'config_cannot_enable_paid', 'eip1898_call_is_pinned', 'no_future_knowledge']:
            self.assertIn(f'fn {req_fn}', s1, f"Missing required contract test: {req_fn}")
        s2 = (ROOT/'rust/tests/engine_tests.rs').read_text()
        self.assertGreaterEqual(s2.count('#[test]') + s2.count('#[tokio::test]'), 14)
        s3 = (ROOT/'rust/tests/audit_regressions.rs').read_text()
        self.assertGreaterEqual(s3.count('#[test]') + s3.count('#[tokio::test]'), 63)
        s4 = (ROOT/'rust/src/store.rs').read_text()
        self.assertGreaterEqual(s4.count('#[test]') + s4.count('#[tokio::test]'), 1)
    def test_38_wal_gate_is_in_source(self):
        self.assertIn('(3,51,3)',(ROOT/'rust/src/store.rs').read_text());self.assertIn('sqlite_version()',(ROOT/'rust/src/store.rs').read_text())
    def test_39_curve_grouping_regression(self):
        node_bin = shutil.which('node')
        if node_bin:
            p = subprocess.run([node_bin, str(ROOT/'tools/test_curve_grouping.js')], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, f"Curve grouping regression tests failed:\n{p.stderr}\n{p.stdout}")
    def test_40_episode_table_amount_out_raw_contract(self):
        html = (ROOT/'ui/index.html').read_text()
        self.assertIn('<th>Amount Out Raw</th>', html)
        self.assertNotIn('<th>Gross Profit</th>', html)
        js = (ROOT/'ui/app.js').read_text()
        self.assertIn('amount_out_raw', js)
        self.assertNotIn('gross_profit_raw', js)
    def test_41_no_p95_alias_and_honest_latency(self):
        # Demo artifacts must never show a p95 (the original fabricated p95_ms latency alias).
        for p in [ROOT/'fixtures/dashboard.demo.json', ROOT/'ui/index.html', ROOT/'ui/demo.html']:
            self.assertNotIn('p95_ms', p.read_text())
            self.assertNotIn('p95', p.read_text().lower())
        # The live panel may show a p95 only as the measured head-lag quantile read from
        # F1_VERDICT.json (p95_lag_blocks); no p95_ms alias and no other p95 identifiers.
        js = (ROOT/'ui/app.js').read_text()
        self.assertNotIn('p95_ms', js)
        allowed = {'p95', 'p95_lag_blocks', 'p95val'}
        found = set(re.findall(r'p95\w*', js.lower()))
        self.assertTrue(found <= allowed, f"unexpected p95 identifiers in ui/app.js: {sorted(found - allowed)}")
        if found:
            self.assertIn('p95_lag_blocks', js, "p95 shown without reading the measured p95_lag_blocks field")
    def test_42_pkg_bypass_check(self):
        for p in (ROOT/'tools').glob('*.py'):
            text = p.read_text()
            uses_network = re.search(r"\burlopen\(|^\s*import requests\b|^\s*from requests\b|\brequests\.(get|post|Session)\b", text, re.M)
            if uses_network and ('data/observation' in text):
                forbidden_patterns = ['forbidden = ("data/demo", "data/observation")', 'PROTOTYPE_NOT_EVIDENCE']
                has_guard = any(guard in text for guard in forbidden_patterns)
                self.assertTrue(has_guard, f"Tool {p.name} contains network client and data/observation without write barrier guard!")

if __name__=='__main__':
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(PackageTests);res=unittest.TextTestRunner(stream=sys.stderr,verbosity=2).run(suite)
    cargo_bin = shutil.which('cargo')
    rust_compile = 'NOT_RUN_TOOLCHAIN_UNAVAILABLE'
    rust_tests_provided = 113
    rust_tests_executed = 0
    if cargo_bin:
        try:
            p = subprocess.run([cargo_bin, 'test', '--locked'], cwd=ROOT/'rust', capture_output=True, text=True, timeout=120)
            if p.returncode == 0:
                rust_compile = 'PASS'
                for m in re.finditer(r'test result: ok\.\s+(\d+)\s+passed', p.stdout):
                    rust_tests_executed += int(m.group(1))
            else:
                rust_compile = f'FAIL_EXIT_{p.returncode}'
        except Exception as ex:
            rust_compile = f'ERROR_{type(ex).__name__}'

    result = {
        'status': 'PASS' if (res.wasSuccessful() and (not cargo_bin or rust_compile == 'PASS')) else 'FAIL',
        'offline_contract_tests': res.testsRun,
        'failures': len(res.failures),
        'errors': len(res.errors),
        'python_sqlite_version': sqlite3.sqlite_version,
        'cargo_detected': bool(cargo_bin),
        'rust_compile': rust_compile,
        'rust_tests_provided': rust_tests_provided,
        'rust_tests_executed': rust_tests_executed,
        'market_rpc_calls': 0,
        'market_run_started': False,
        'note': 'SQL tests use in-memory SQLite and do not validate a production WAL deployment.'
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result['status'] == 'PASS' else 1)

