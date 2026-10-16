import importlib.util,unittest,socket
from pathlib import Path
spec=importlib.util.spec_from_file_location('independent_tests','/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-t384-tax-independent-20261016T064206Z/evidence-20261016T064206Z/tests/test_safety_and_negative_contracts.py')
mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
mod.BASE_TEST_RUNS='/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/mev-bot/.claude/worktrees/onchain-arbitrage-research-b5afe3/ops/c2/liq/t390-tax-independent-intake-20261016T070409Z/root-replay'
def blocked(*a,**k): raise RuntimeError('ROOT_REPLAY_SOCKET_BLOCKED')
socket.socket.connect=blocked;socket.socket.connect_ex=blocked;socket.create_connection=blocked
names=['test_negative_loan_missing_leg','test_negative_loan_repayment_mismatch','test_negative_holder_balance_mismatch','test_negative_trace_call_reverted']
suite=unittest.TestSuite(mod.SafetyAndNegativeContractTests(n)for n in names)
r=unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(not r.wasSuccessful())
