({
  version: "T640_RAW_STORAGE_V2",
  tokens: ["0x0bd7d308f8e1639fab988df18a8011f41eacad73", "0x5fc5360d0400a0fd4f2af552add042d716f1d168", "0xaa07a0e9209e16ac99708c3ec70159c6ef3128a3"],
  frames: [], events: [], active: [], slots: [], pending: null,
  used: 0, peakUsed: 0, finished: false, finalStateCoverage: "UNKNOWN", rootError: "", rootErrorCapture: "OBSERVED", finalRemaining: 0, finalizing: false, halted: false, truncated: false, errorSeen: false, faultSeen: false, unknownObserved: false,
  limits: {events: 160, frames: 96, depth: 64, retainedBytes: 88000, memoryEnd: 65536, inputBytes: 1536, slots: 32},
  ascii: function(value, limit) {
    var s = String(value), r = "", n = Math.min(s.length, limit);
    for (var i = 0; i < n; i++) { var c = s.charCodeAt(i); r += c >= 32 && c <= 126 && c !== 38 && c !== 60 && c !== 62 ? s.charAt(i) : "?"; }
    return r;
  },
  captureText: function(value, limit) {
    var s = String(value), n = Math.min(s.length, limit), lossy = false;
    for (var i = 0; i < n; i++) { var c = s.charCodeAt(i); if (c < 32 || c > 126 || c === 38 || c === 60 || c === 62) lossy = true; }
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
  repeat: function(c, n) { return new Array(n + 1).join(c); },
  hexCount: function(n) { var s = n.toString(16); while (s.length < 8) s = "0" + s; return "0x" + s; },
  view: function(frames, events, worst) {
    var fs = frames, es = events;
    if (worst) {
      fs = [];
      for (var i = 0; i < frames.length; i++) {
        var f = {}, source = frames[i];
        for (var key in source) f[key] = source[key];
        if (source.balanceOfReturn) { f.balanceOfReturn = {}; for (var outputKey in source.balanceOfReturn) f.balanceOfReturn[outputKey] = source.balanceOfReturn[outputKey]; }
        // Reserve the exact serialized fields that may still grow, not a per-frame allowance.
        if (!this.finished) {
          f.rollback = "NOT_REVERTED";
          if (f.exit === "UNKNOWN") { f.exit = "RETURNED"; f.error = this.repeat("\\", 128); f.errorCapture = "UNKNOWN_TRUNCATED"; }
          if (!f.caller || f.caller === "UNKNOWN") f.caller = "0x" + this.repeat("f", 40);
          if (f.parent === null && f.type === "ROOT") f.type = "CREATE";
          if (f.balanceOfReturn && f.balanceOfReturn.evidence === "FRAME_RESULT_GET_OUTPUT") {
            f.balanceOfReturn.status = "OBSERVED_32B";
            f.balanceOfReturn.bytes = 9007199254740991;
            f.balanceOfReturn.output = "0x" + this.repeat("f", 64);
          }
        }
        fs.push(f);
      }
      es = events.slice();
      var count = this.finished ? 0 : (this.finalizing ? this.finalRemaining : this.slots.length);
      for (var j = 0; j < count; j++) {
        var slot = this.slots[this.slots.length - count + j];
        es.push({kind: "final_state", storage: slot.storage, slot: slot.slot, actual: "0x" + this.repeat("f", 64), stateScope: "RESULT_DB_FINAL", slotMeaning: "UNKNOWN", id: es.length});
      }
    }
    return {version: this.version, scope: "SOURCE143_EXACT_HISTORICAL_POINT_ONLY", qualification: "UNKNOWN", frames: fs, events: es, limits: this.limits,
      retainedBudgetCharged: this.used, truncated: worst && !this.finished ? false : this.truncated, errorSeen: worst && !this.finished ? false : this.errorSeen, unknownObserved: worst && !this.finished ? false : this.unknownObserved,
      rootError: worst && !this.finished ? this.repeat("\\", 128) : this.rootError, rootErrorCapture: worst && !this.finished ? "UNKNOWN_TRUNCATED" : this.rootErrorCapture,
      finalStateCoverage: worst && !this.finished ? "OBSERVED_RETAINED_SLOTS_ONLY" : this.finalStateCoverage, codeResolution: "UNKNOWN", coverage: worst && !this.finished ? "RAW_OBSERVABLES_ONLY" : (this.truncated || this.errorSeen || this.unknownObserved ? "UNKNOWN" : "RAW_OBSERVABLES_ONLY"),
      byteAccounting: {actualEnvelopeUTF8: "0x00000000", reservedEnvelopeUTF8: "0x00000000", futureReserveUTF8: "0x00000000", peakReservedEnvelopeUTF8: this.hexCount(this.peakUsed), rpcEnvelopeCap: 131072}};
  },
  envelopeBytes: function(payload) {
    // All retained strings are ASCII: hex, fixed literals, or captureText-normalized errors.
    // Thus this JSON character count equals its UTF-8 byte count, including JSON escapes.
    return JSON.stringify({jsonrpc: "2.0", id: 6313, result: payload}).length;
  },
  fits: function(frames, events) {
    var finalCount = this.finished ? 0 : (this.finalizing ? this.finalRemaining : this.slots.length);
    var candidate = this.view(frames, events, true), charge = 0;
    for (var iteration = 0; iteration < 3; iteration++) { candidate.retainedBudgetCharged = charge; charge = this.envelopeBytes(candidate); }
    if (events.length + finalCount > this.limits.events || charge > this.limits.retainedBytes || charge > 131072) { this.stop(); return false; }
    this.used = charge; this.peakUsed = Math.max(this.peakUsed, charge); return true;
  },
  emit: function(e) {
    if (this.halted) return -1;
    e.id = this.events.length;
    if (!this.fits(this.frames, this.events.concat([e]))) return -1;
    this.events.push(e); return e.id;
  },
  addFrame: function(f) {
    if (this.frames.length >= this.limits.frames || this.active.length >= this.limits.depth) { this.stop(); return null; }
    f.id = this.frames.length; f.parent = this.active.length ? this.active[this.active.length - 1] : null;
    f.depth = null; f.caller = f.caller || "UNKNOWN"; f.exit = "UNKNOWN"; f.rollback = "UNKNOWN"; f.error = ""; f.errorCapture = "UNKNOWN";
    if (!this.fits(this.frames.concat([f]), this.events)) return null;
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
      var capturedInput = this.input(frame.getInput());
      var f = {type: type, storage: storage, codeTarget: target, codeResolution: "UNKNOWN", from: this.hex(frame.getFrom(), 20), input: capturedInput, context: parent ? "FRAME_TARGET" : "UNKNOWN"};
      if (this.tokens.indexOf(storage) >= 0 && capturedInput.hex.slice(0, 10) === "0x70a08231")
        f.balanceOfReturn = type === "DELEGATECALL" ?
          {status: "UNKNOWN_DELEGATE_ASSOCIATED", bytes: null, output: null, evidence: "STORAGE_CONTEXT_ONLY"} :
          {status: "UNKNOWN", bytes: 32, output: "0x" + this.repeat("f", 64), evidence: "FRAME_RESULT_GET_OUTPUT"};
      this.addFrame(f);
    } catch (e) { this.errorSeen = true; this.stop(); }
  },
  exit: function(frame) {
    if (this.halted) return;
    this.abandon("exit_without_next_step");
    var f = this.current();
    if (!f || f.parent === null) { this.errorSeen = true; this.stop(); return; }
    try {
      var err = frame.getError(); f.exit = err ? "REVERTED" : "RETURNED";
      if (f.balanceOfReturn && f.type !== "DELEGATECALL") {
        if (err) {
          f.balanceOfReturn.status = "UNKNOWN"; f.balanceOfReturn.bytes = null; f.balanceOfReturn.output = null;
        } else {
          var output = frame.getOutput(), outputLength = output.length;
          f.balanceOfReturn.bytes = outputLength;
          if (outputLength === 32) {
            f.balanceOfReturn.status = "OBSERVED_32B";
            f.balanceOfReturn.output = this.hex(output, 32);
          } else {
            f.balanceOfReturn.output = null;
          }
        }
      }
      var captured = this.captureText(err || "", 128); f.error = captured.text; f.errorCapture = captured.capture;
      this.active.pop(); this.fits(this.frames, this.events);
    } catch (e) { this.errorSeen = true; this.stop(); }
  },
  fault: function(log, db) {
    // No stack/memory/address/depth access is valid after an error.
    var err;
    try { err = log.getError(); } catch (e) { err = "getError unavailable"; }
    this.errorSeen = true; this.faultSeen = true;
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
    this.slots.push({storage: storage, slot: slot});
    // slots is independently bounded to 32; fits reserves its exact final-state row.
    this.fits(this.frames, this.events);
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
      if (!f) f = this.addFrame({type: "ROOT", storage: storage, codeTarget: storage, codeResolution: "UNKNOWN", from: this.hex(log.contract.getCaller(), 20), caller: this.hex(log.contract.getCaller(), 20), input: this.input(log.contract.getInput()), context: "STEP_ADDRESS"});
      if (!f || this.halted) return;
      if (f.depth === null) {
        f.depth = depth; f.caller = this.hex(log.contract.getCaller(), 20);
        var actualInput = this.input(log.contract.getInput());
        if (JSON.stringify(actualInput) !== JSON.stringify(f.input)) { this.unknownObserved = true; this.errorSeen = true; }
      }
      if (f.depth !== depth || f.storage !== storage) { this.abandon("storage_or_depth_mismatch"); this.emit({kind: "context", context: "UNKNOWN", frame: f.id}); this.errorSeen = true; return; }
      this.complete(log, db, f, depth, storage, pc);
      var op = log.op.toString();
      if (this.tokens.indexOf(storage) < 0 || (op !== "SLOAD" && op !== "SSTORE" && op !== "KECCAK256" && op !== "SHA3")) return;
      if (this.hex(log.contract.getCaller(), 20) !== f.caller) { this.unknownObserved = true; throw "caller_context_changed"; }
      var e = {kind: "operation", op: op, frame: f.id, pc: pc, completion: "UNKNOWN", slotMeaning: "UNKNOWN"};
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
    this.rootError = rootError; this.rootErrorCapture = rootCapture.capture;
    if (this.frames.length) { this.frames[0].type = ctx.type === "CALL" || ctx.type === "CREATE" ? ctx.type : this.frames[0].type; this.frames[0].exit = ctx.error ? "REVERTED" : "RETURNED"; this.frames[0].error = rootError; this.frames[0].errorCapture = rootCapture.capture; }
    for (var i = 0; i < this.frames.length; i++) {
      var f = this.frames[i], p = f.parent === null ? null : this.frames[f.parent];
      if (f.exit === "UNKNOWN") this.unknownObserved = true;
      f.rollback = f.exit === "REVERTED" || (p && p.rollback === "REVERTED") ? "REVERTED" :
        (this.faultSeen ? "UNKNOWN" : (f.exit === "RETURNED" && (!p || p.rollback === "NOT_REVERTED") && !this.truncated ? "NOT_REVERTED" : "UNKNOWN"));
      if (f.balanceOfReturn && (f.rollback !== "NOT_REVERTED" || this.faultSeen)) { f.balanceOfReturn.status = "UNKNOWN"; f.balanceOfReturn.output = null; }
    }
    var finalCount = 0; this.finalizing = true; this.finalRemaining = this.slots.length;
    for (var j = 0; j < this.slots.length && !this.halted; j++) {
      var s = this.slots[j], value = "UNKNOWN";
      try { value = this.hex(db.getState(toAddress(s.storage), toWord(s.slot)), 32); } catch (e) { this.errorSeen = true; }
      this.finalRemaining--;
      if (this.emit({kind: "final_state", storage: s.storage, slot: s.slot, actual: value, stateScope: "RESULT_DB_FINAL", slotMeaning: "UNKNOWN"}) >= 0 && value !== "UNKNOWN") finalCount++;
    }
    this.finished = true;
    this.finalStateCoverage = !this.halted && finalCount === this.slots.length ? "OBSERVED_RETAINED_SLOTS_ONLY" : "UNKNOWN";
    this.fits(this.frames, this.events);
    var output = this.view(this.frames, this.events, false);
    output.coverage = this.truncated || this.errorSeen || this.unknownObserved ? "UNKNOWN" : "RAW_OBSERVABLES_ONLY";
    var actual = this.envelopeBytes(output), reserved = this.used;
    output.byteAccounting.actualEnvelopeUTF8 = this.hexCount(actual);
    output.byteAccounting.reservedEnvelopeUTF8 = this.hexCount(reserved);
    output.byteAccounting.futureReserveUTF8 = this.hexCount(Math.max(0, reserved - actual));
    return output;
  }
})
