import time
from health_gate import initial_state, transition, PAUSED, RUNNING, TERMINATED
from rpc_client import DEADLINE_TS, FatalRPC

def test_sync_pause():
    state = initial_state()
    mono = 1000.0
    utc = "2026-10-16T05:00:00Z"
    now_epoch = 1792140000.0
    deadline = DEADLINE_TS
    
    # 1. BAD outcome due to syncing=True -> transitions to PAUSED
    state, ev = transition(state, "BAD", mono, utc, now_epoch, deadline, reason="eth_syncing_not_false")
    assert state["status"] == PAUSED, f"Expected PAUSED, got {state['status']}"
    assert state["normal_streak"] == 0
    
    # 2. Recheck after 60s with GOOD -> still PAUSED (normal_streak=1)
    state, ev = transition(state, "GOOD", mono + 60.0, utc, now_epoch + 60.0, deadline)
    assert state["status"] == PAUSED
    assert state["normal_streak"] == 1
    
    # 3. Second GOOD after another 60s -> RUNNING
    state, ev = transition(state, "GOOD", mono + 120.0, utc, now_epoch + 120.0, deadline)
    assert state["status"] == RUNNING
    assert state["normal_streak"] == 0
    print("[PASS] test_sync_pause")

def test_age_pause_and_900s_terminate():
    state = initial_state()
    mono = 1000.0
    utc = "2026-10-16T05:00:00Z"
    now_epoch = 1792140000.0
    deadline = DEADLINE_TS
    
    # Stale block age -> PAUSED
    state, ev = transition(state, "BAD", mono, utc, now_epoch, deadline, reason="execution_latest_age_over_30s")
    assert state["status"] == PAUSED
    
    # Continuous BAD for > 900s -> TERMINATED
    state, ev = transition(state, "BAD", mono + 905.0, utc, now_epoch + 905.0, deadline, reason="execution_latest_age_over_30s")
    assert state["status"] == TERMINATED
    assert "over_900s" in state["reason"]
    print("[PASS] test_age_pause_and_900s_terminate")

def test_unknown_and_fatal_stop():
    state = initial_state()
    mono = 1000.0
    utc = "2026-10-16T05:00:00Z"
    now_epoch = 1792140000.0
    deadline = DEADLINE_TS
    
    # HTTP or chain mismatch or unknown health -> immediately TERMINATED
    state, ev = transition(state, "UNKNOWN", mono, utc, now_epoch, deadline, reason="health chain mismatch: chainId=1")
    assert state["status"] == TERMINATED
    assert "mismatch" in state["reason"]
    print("[PASS] test_unknown_and_fatal_stop")

def test_deadline_stop():
    state = initial_state()
    mono = 1000.0
    utc = "2026-10-16T10:55:07Z"
    now_epoch = DEADLINE_TS + 1.0
    
    # Past deadline -> TERMINATED
    state, ev = transition(state, "GOOD", mono, utc, now_epoch, DEADLINE_TS)
    assert state["status"] == TERMINATED
    assert state["reason"] == "absolute_deadline"
    print("[PASS] test_deadline_stop")

def test_push_operand_not_confused_with_opcode():
    # Bytecode: 60 f4 60 00 (PUSH1 0xf4, PUSH1 0x00)
    # 0xf4 is the operand of PUSH1, NOT a DELEGATECALL opcode!
    raw = bytes.fromhex("60f46000")
    
    # Naive check would return True:
    naive_has_delegatecall = (b"\xf4" in raw)
    assert naive_has_delegatecall is True, "Naive check should find byte 0xf4"
    
    # Real EVM opcode traversal:
    pc = 0
    found_delegatecall_opcode = False
    while pc < len(raw):
        op = raw[pc]
        if 0x60 <= op <= 0x7f:  # PUSH1..PUSH32
            push_size = op - 0x60 + 1
            pc += 1 + push_size
        else:
            if op == 0xf4:  # DELEGATECALL
                found_delegatecall_opcode = True
                break
            pc += 1
            
    assert not found_delegatecall_opcode, "Operand 0xf4 must NOT be classified as DELEGATECALL opcode"
    print("[PASS] test_push_operand_not_confused_with_opcode")

def run_all():
    test_sync_pause()
    test_age_pause_and_900s_terminate()
    test_unknown_and_fatal_stop()
    test_deadline_stop()
    test_push_operand_not_confused_with_opcode()
    print("ALL 5 FIXTURE TESTS PASSED.")

if __name__ == "__main__":
    run_all()
