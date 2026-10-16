({
  version: "T635_RAW_STORAGE_V1",
  tokens: ["0x0bd7d308f8e1639fab988df18a8011f41eacad73", "0x5fc5360d0400a0fd4f2af552add042d716f1d168", "0xaa07a0e9209e16ac99708c3ec70159c6ef3128a3"],
  frames: [], events: [], active: [], slots: [], pending: null,
  used: 0, halted: false, truncated: false, errorSeen: false, unknownObserved: false,
  limits: {events: 160, frames: 96, depth: 64, retainedBytes: 88000, memoryEnd: 65536, inputBytes: 1536, slots: 32},
  ascii: function(value, limit) {
    var s = String(value), r = "", n = Math.min(s.length, limit);
    for (var i = 0; i < n; i++) { var c = s.charCodeAt(i); r += c >= 32 && c <= 126 ? s.charAt(i) : "?"; }
    return r;
  },
  captureText: function(value, limit) {
    var s = String(value), n = Math.min(s.length, limit), lossy = false;
    for (var i = 0; i < n; i++) { var c = s.charCodeAt(i); if (c < 32 || c > 126) lossy = true; }
    if (s.length > limit || lossy) this.unknownObserved = true;
    return {text: this.ascii(s, limit), capture: s.length > limit ? "UNKNOWN_TRUNCATED" : (lossy ? "UNKNOWN_LOSSY" : "OBSERVED")};
  },
  stop: function() { this.halted = true; this.truncated = true; this.pending = null; },
  hex: function(v, bytes) {
    var h = toHex(v).toLowerCase();
    if (!(new RegExp("^0x[0-9a-f]{" + (bytes * 2) + "}$")).test(h)) throw "invalid_hex";
    return h;
  },
  word: function(v) {
    var s = v.toString(16).toLowerCase();
    if (!/^[0-9a-f]{1,64}$/.test(s)) throw "invalid_word";
    while (s.length < 64) s = "0" + s;
    return "0x" + s;
  },
  input: function(v) {
    var n = v.length;
    if (typeof n !== "number" || n < 0) throw "input_length_unknown";
    var take = Math.min(n, this.limits.inputBytes), h = this.hex(v.slice(0, take), take);
    if (n > take) this.unknownObserved = true;
    return {hex: h, bytes: n, capture: n > take ? "UNKNOWN_TRUNCATED" : "OBSERVED"};
  },
  emit: function(e) {
    if (this.halted) return -1;
    var n = JSON.stringify(e).length + 16;
    if (this.events.length >= this.limits.events || this.used + n > this.limits.retainedBytes) { this.stop(); return -1; }
    e.id = this.events.length; this.events.push(e); this.used += n; return e.id;
  },
  addFrame: function(f) {
    // Reserve all future bounded error/rollback fields before retaining the frame.
    var charge = JSON.stringify(f).length + 512;
    if (this.frames.length >= this.limits.frames || this.active.length >= this.limits.depth || this.used + charge > this.limits.retainedBytes) { this.stop(); return null; }
    this.used += charge; f.id = this.frames.length; f.parent = this.active.length ? this.active[this.active.length - 1] : null;
    f.depth = null; f.exit = "UNKNOWN"; f.rollback = "UNKNOWN"; f.error = ""; f.errorCapture = "UNKNOWN";
    this.frames.push(f); this.active.push(f.id); return f;
  },
  current: function() { return this.active.length ? this.frames[this.active[this.active.length - 1]] : null; },
  abandon: function(reason) {
    if (this.pending) { this.unknownObserved = true; this.emit({kind: "completion", operation: this.pending.id, completion: "UNKNOWN", reason: reason}); }
    this.pending = null;
  },
  enter: function(frame) {
    if (this.halted) return;
    this.abandon("call_boundary");
    try {
      var parent = this.current(), type = this.ascii(frame.getType(), 20), target = this.hex(frame.getTo(), 20);
      if (!parent) this.unknownObserved = true;
      var storage = (type === "DELEGATECALL" || type === "CALLCODE") ? (parent ? parent.storage : "UNKNOWN") : target;
      this.addFrame({type: type, storage: storage, codeTarget: target, codeResolution: "UNKNOWN", from: this.hex(frame.getFrom(), 20), input: this.input(frame.getInput()), context: parent ? "FRAME_TARGET" : "UNKNOWN"});
    } catch (e) { this.errorSeen = true; this.stop(); }
  },
  exit: function(frame) {
    if (this.halted) return;
    this.abandon("exit_without_next_step");
    var f = this.current();
    if (!f || f.parent === null) { this.errorSeen = true; this.stop(); return; }
    try {
      var err = frame.getError(); f.exit = err ? "REVERTED" : "RETURNED";
      var captured = this.captureText(err || "", 128); f.error = captured.text; f.errorCapture = captured.capture;
      this.active.pop();
    } catch (e) { this.errorSeen = true; this.stop(); }
  },
  fault: function(log, db) {
    // No stack/memory/address/depth access is valid after an error.
    var err;
    try { err = log.getError(); } catch (e) { err = "getError unavailable"; }
    this.errorSeen = true;
    this.abandon("fault_without_completion");
    var captured = this.captureText(err, 128);
    this.emit({kind: "fault", error: captured.text, errorCapture: captured.capture, context: "UNKNOWN"});
  },
  complete: function(log, db, f, depth, storage, pc) {
    var p = this.pending; this.pending = null;
    if (!p) return;
    if (p.frame !== f.id || p.depth !== depth || p.storage !== storage || pc !== p.pc + 1) {
      this.unknownObserved = true;
      this.emit({kind: "completion", operation: p.id, completion: "UNKNOWN", reason: "next_step_context_or_pc_mismatch"}); return;
    }
    try {
      if (log.stack.length() !== p.nextStackLength) throw "next_stack_length_mismatch";
      var e = {kind: "completion", operation: p.id, frame: f.id, completion: "OBSERVED_NEXT_STEP", stateScope: "STEP_LOCAL"};
      if (p.op === "SSTORE") {
        e.actual = this.hex(db.getState(toAddress(storage), toWord(p.slot)), 32);
        if (e.actual !== p.proposed) { this.unknownObserved = true; e.completion = "UNKNOWN"; e.reason = "observed_value_differs_from_proposed"; }
      } else e.actual = this.word(log.stack.peek(0));
      this.emit(e);
    } catch (e) { this.unknownObserved = true; this.emit({kind: "completion", operation: p.id, completion: "UNKNOWN", reason: this.ascii(e, 96)}); }
  },
  remember: function(storage, slot) {
    for (var i = 0; i < this.slots.length; i++) if (this.slots[i].storage === storage && this.slots[i].slot === slot) return;
    if (this.slots.length >= this.limits.slots) { this.stop(); return; }
    // Fixed reservation includes the retained key and its result(db) observation.
    if (this.used + 800 > this.limits.retainedBytes) { this.stop(); return; }
    this.used += 800; this.slots.push({storage: storage, slot: slot});
  },
  step: function(log, db) {
    if (this.halted) return;
    // The error check must precede every other log access, including pending completion.
    var err;
    try { err = log.getError(); } catch (e) { this.errorSeen = true; this.stop(); return; }
    if (err) { this.fault(log, db); return; }
    try {
      var storage = this.hex(log.contract.getAddress(), 20), depth = log.getDepth(), pc = log.getPC();
      if (typeof depth !== "number" || depth < 0 || depth > this.limits.depth || typeof pc !== "number" || pc < 0 || pc > 9007199254740991) throw "depth_or_pc_unknown";
      var f = this.current();
      if (!f) f = this.addFrame({type: "ROOT", storage: storage, codeTarget: storage, codeResolution: "UNKNOWN", from: this.hex(log.contract.getCaller(), 20), input: this.input(log.contract.getInput()), context: "STEP_ADDRESS"});
      if (!f || this.halted) return;
      if (f.depth === null) f.depth = depth;
      if (f.depth !== depth || f.storage !== storage) { this.abandon("storage_or_depth_mismatch"); this.emit({kind: "context", context: "UNKNOWN", frame: f.id}); this.errorSeen = true; return; }
      this.complete(log, db, f, depth, storage, pc);
      var op = log.op.toString();
      if (this.tokens.indexOf(storage) < 0 || (op !== "SLOAD" && op !== "SSTORE" && op !== "KECCAK256" && op !== "SHA3")) return;
      var caller = this.hex(log.contract.getCaller(), 20), input = this.input(log.contract.getInput());
      var e = {kind: "operation", op: op, frame: f.id, depth: depth, pc: pc, storage: storage, codeTarget: f.codeTarget, codeResolution: f.codeResolution, caller: caller, input: input, completion: "UNKNOWN", slotMeaning: "UNKNOWN"};
      var count = log.stack.length(), slot, proposed, expected;
      if (op === "SLOAD" || op === "SSTORE") {
        if (count < (op === "SSTORE" ? 2 : 1)) throw "stack_underflow_unknown";
        slot = this.word(log.stack.peek(0)); e.slot = slot;
        e.before = this.hex(db.getState(toAddress(storage), toWord(slot)), 32);
        if (op === "SSTORE") { proposed = this.word(log.stack.peek(1)); e.proposed = proposed; }
        expected = op === "SSTORE" ? count - 2 : count;
        this.remember(storage, slot);
      } else {
        if (count < 2) throw "stack_underflow_unknown";
        var offsetHex = this.word(log.stack.peek(0)), sizeHex = this.word(log.stack.peek(1));
        e.offset = offsetHex; e.size = sizeHex;
        // Convert to Number only after a small bounded hexadecimal value is established.
        if (sizeHex !== "0x" + (new Array(63)).join("0") + "40" || !/^0x0{60}[0-9a-f]{4}$/.test(offsetHex)) {
          this.unknownObserved = true; e.preimage = "UNKNOWN"; e.reason = "not_64B_or_offset_over_memory_cap"; this.emit(e); return;
        }
        var offset = parseInt(offsetHex.slice(-4), 16), length = log.memory.length();
        if (offset + 64 > this.limits.memoryEnd || offset + 64 > length) {
          this.unknownObserved = true; e.preimage = "UNKNOWN"; e.reason = "memory_boundary_or_expansion"; this.emit(e); return;
        }
        e.preimage = this.hex(log.memory.slice(offset, offset + 64), 64);
        e.firstWord = "0x" + e.preimage.slice(2, 66); e.secondWord = "0x" + e.preimage.slice(66);
        e.relation = "UNKNOWN"; expected = count - 1;
      }
      var id = this.emit(e);
      if (id >= 0 && !this.halted) this.pending = {id: id, op: op, frame: f.id, depth: depth, storage: storage, pc: pc, slot: slot, proposed: proposed, nextStackLength: expected};
    } catch (e) {
      this.errorSeen = true; this.abandon("observation_exception");
      this.emit({kind: "diagnostic", context: "UNKNOWN", reason: this.ascii(e, 96)});
    }
  },
  result: function(ctx, db) {
    this.abandon("trace_end_without_next_step");
    var rootCapture = this.captureText(ctx.error || "", 128), rootError = rootCapture.text;
    if (this.frames.length) { this.frames[0].exit = ctx.error ? "REVERTED" : "RETURNED"; this.frames[0].error = rootError; this.frames[0].errorCapture = rootCapture.capture; }
    for (var i = 0; i < this.frames.length; i++) {
      var f = this.frames[i], p = f.parent === null ? null : this.frames[f.parent];
      if (f.exit === "UNKNOWN") this.unknownObserved = true;
      f.rollback = f.exit === "REVERTED" || (p && p.rollback === "REVERTED") ? "REVERTED" :
        (f.exit === "RETURNED" && (!p || p.rollback === "NOT_REVERTED") && !this.truncated ? "NOT_REVERTED" : "UNKNOWN");
    }
    var finalCount = 0;
    for (var j = 0; j < this.slots.length && !this.halted; j++) {
      var s = this.slots[j], value = "UNKNOWN";
      try { value = this.hex(db.getState(toAddress(s.storage), toWord(s.slot)), 32); } catch (e) { this.errorSeen = true; }
      if (this.emit({kind: "final_state", storage: s.storage, slot: s.slot, actual: value, stateScope: "RESULT_DB_FINAL", slotMeaning: "UNKNOWN"}) >= 0 && value !== "UNKNOWN") finalCount++;
    }
    return {version: this.version, scope: "SOURCE143_EXACT_HISTORICAL_POINT_ONLY", qualification: "UNKNOWN", events: this.events, frames: this.frames, limits: this.limits, retainedBudgetCharged: this.used, truncated: this.truncated, errorSeen: this.errorSeen, unknownObserved: this.unknownObserved, rootError: rootError, rootErrorCapture: rootCapture.capture, finalStateCoverage: !this.halted && finalCount === this.slots.length ? "OBSERVED_RETAINED_SLOTS_ONLY" : "UNKNOWN", codeResolution: "UNKNOWN", coverage: this.truncated || this.errorSeen || this.unknownObserved ? "UNKNOWN" : "RAW_OBSERVABLES_ONLY"};
  }
})
