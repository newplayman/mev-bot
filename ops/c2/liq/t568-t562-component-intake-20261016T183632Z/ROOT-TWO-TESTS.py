import sys,unittest,importlib.util,json
sys.dont_write_bytecode=True
p='/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t562-posthoc-health-audit-20261016T181538Z/evidence-t562-20261016T181538Z/tests/test_t562_scope_counterexamples.py'
s=importlib.util.spec_from_file_location('c2_t562_counter',p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m)
suite=unittest.TestSuite([m.T562ScopeCounterexamplesSuite('test_scope_05_health_future_skew_over_10s_rejected'),m.T562ScopeCounterexamplesSuite('test_scope_07_recovery_gate_requires_two_good_after_pause')])
r=unittest.TextTestRunner(verbosity=2).run(suite);print(json.dumps({'tests':r.testsRun,'errors':len(r.errors),'failures':len(r.failures),'network_requested':False}));sys.exit(0 if r.wasSuccessful() else 1)
