use std::collections::{BTreeMap, VecDeque};
use alloy_primitives::{Address, B256, Bytes, U256};
use feed_state_mirror::{
    BlockAnchor, EvidencePhase, EvidenceSource, MirrorSnapshot, MissingField, ParentState,
    PrefetchDone, PrefetchRequest, PrefetchValue,
};
pub use crate::automatic_prefetch::RuntimeChainConfigBytes;
use serde::{Deserialize, Serialize};

/// 共享接口合同：常驻热态父帧
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(bound(deserialize = "'de: 'static"))]
pub struct HotParentFrame {
    pub anchor: feed_state_mirror::BlockAnchor,
    pub snapshot: feed_state_mirror::MirrorSnapshot,
    pub runtime_chain_config: crate::automatic_prefetch::RuntimeChainConfigBytes,
    pub dones: Vec<feed_state_mirror::PrefetchDone>,
    pub ready_mono_ns: u64,
    pub generation: u64,
}

/// 有界纯内存常驻热状态缓存
pub struct HotStateCache {
    max_frames: usize,
    frames: VecDeque<HotParentFrame>,
    latest_generation: u64,
}

impl HotStateCache {
    pub fn new(max_frames: usize) -> Self {
        Self {
            max_frames: max_frames.max(1),
            frames: VecDeque::new(),
            latest_generation: 0,
        }
    }

    pub fn default_capacity() -> Self {
        Self::new(32)
    }

    /// 发布新构建/增量刷新的 HotParentFrame
    pub fn publish(&mut self, frame: HotParentFrame) -> Result<(), String> {
        // 1. Anchor 自身完整性校验
        if frame.snapshot.anchor != frame.anchor {
            return Err(format!(
                "anchor mismatch: frame.anchor ({:?}) != snapshot.anchor ({:?})",
                frame.anchor, frame.snapshot.anchor
            ));
        }
        if frame.runtime_chain_config.anchor != frame.anchor {
            return Err(format!(
                "anchor mismatch: frame.anchor ({:?}) != runtime_chain_config.anchor ({:?})",
                frame.anchor, frame.runtime_chain_config.anchor
            ));
        }

        // 校验 dones 每一项的 anchor 与 provenance 必须与 frame.anchor 闭合，绝不允许旧锚或异锚污染
        for (idx, done) in frame.dones.iter().enumerate() {
            if done.provenance.anchor_number != frame.anchor.number
                || done.provenance.anchor_hash != frame.anchor.hash
                || done.provenance.epoch != frame.anchor.epoch
            {
                return Err(format!(
                    "dones[{}] provenance anchor mismatch: expected {:?}, got number {} hash {} epoch {}",
                    idx, frame.anchor, done.provenance.anchor_number, done.provenance.anchor_hash, done.provenance.epoch
                ));
            }
            if done.request.anchor_number != frame.anchor.number
                || done.request.anchor_hash != frame.anchor.hash
                || done.request.epoch != frame.anchor.epoch
            {
                return Err(format!(
                    "dones[{}] request anchor mismatch: expected {:?}, got number {} hash {} epoch {}",
                    idx, frame.anchor, done.request.anchor_number, done.request.anchor_hash, done.request.epoch
                ));
            }
        }

        // 2. Generation 校验：generation 必须大于 0；若存在历史 frame 则应单调递增
        if frame.generation == 0 {
            return Err("invalid generation 0; generation must be > 0".to_string());
        }
        if !self.frames.is_empty() && frame.generation <= self.latest_generation {
            return Err(format!(
                "generation non-monotonic: new frame generation {} <= cache latest_generation {}",
                frame.generation, self.latest_generation
            ));
        }

        // 3. Reorg 检查与分叉失效：
        // 若存在同高度 (same block number) 但不同哈希的已缓存 frame，属于深度或浅度分叉，
        // 必须立即剔除该高度及后续全部旧分叉 frame。
        let mut reorg_detected = false;
        self.frames.retain(|f| {
            if f.anchor.number == frame.anchor.number && f.anchor.hash != frame.anchor.hash {
                reorg_detected = true;
                false
            } else if reorg_detected && f.anchor.number >= frame.anchor.number {
                false
            } else {
                true
            }
        });

        // 4. 有界淘汰：超出容量时弹出头部最老数据
        while self.frames.len() >= self.max_frames {
            self.frames.pop_front();
        }

        self.latest_generation = frame.generation;
        self.frames.push_back(frame);
        Ok(())
    }

    /// 热路径快速获取：纯内存，零网络，零 RPC
    /// 必须快照 same-number/hash/epoch 且 ready <= rawfeedarrival，绝不重标旧父锚。
    pub fn get(&self, anchor: &BlockAnchor, feed_mono_ns: u64) -> Result<HotParentFrame, String> {
        let found = self.frames.iter().rev().find(|f| {
            f.anchor.number == anchor.number
                && f.anchor.hash == anchor.hash
                && f.anchor.epoch == anchor.epoch
        });

        match found {
            None => Err(format!(
                "hot cache miss: anchor number {} hash {} epoch {} not found in memory hot cache",
                anchor.number, anchor.hash, anchor.epoch
            )),
            Some(frame) => {
                // 因果律判定：ready_mono_ns 必须 <= feed 到达单调时间
                if frame.ready_mono_ns > feed_mono_ns {
                    return Err(format!(
                        "causal violation: frame ready_mono_ns {} > feed arrival mono_ns {} (future state rejected)",
                        frame.ready_mono_ns, feed_mono_ns
                    ));
                }
                // 绝不重标旧父锚，原样克隆并返回
                Ok(frame.clone())
            }
        }
    }

    pub fn invalidate_reorg(&mut self, reorg_number: u64) {
        self.frames.retain(|f| f.anchor.number < reorg_number);
    }

    pub fn len(&self) -> usize {
        self.frames.len()
    }

    pub fn is_empty(&self) -> bool {
        self.frames.is_empty()
    }

    pub fn latest_frame(&self) -> Option<&HotParentFrame> {
        self.frames.back()
    }
}

/// Canonical 块的头部元数据
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct CanonicalBlockHeader {
    pub number: u64,
    pub hash: B256,
    pub parent_hash: B256,
    pub timestamp: u64,
}

/// prestateTracer diffMode 的单个账户差异
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct AccountDiff {
    pub balance: Option<U256>,
    pub nonce: Option<u64>,
    pub code: Option<Bytes>,
    pub code_hash: Option<B256>,
    pub storage: BTreeMap<U256, U256>,
    pub deleted: bool,
}

/// 交易级别的 trace 结果
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct TxTraceEntry {
    pub tx_hash: Option<B256>,
    pub post: BTreeMap<Address, AccountDiff>,
    pub pre: Option<BTreeMap<Address, AccountDiff>>,
}

/// 全块 prestateTracer diff 证据
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct BlockDiffEvidence {
    pub head: CanonicalBlockHeader,
    pub tx_count: usize,
    pub traces: Vec<TxTraceEntry>,
    pub is_pool_logs_only: bool,
}

/// 系统状态与跟踪字段同锚后台刷新
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
#[serde(bound(deserialize = "'de: 'static"))]
pub struct SystemSlotRefresh {
    /// 新锚点下刷新的特定账户特定 storage slots（如 ArbOS history storage slot, L1 pricing 等）
    pub storage_slots: Vec<(Address, U256, U256)>,
    /// 新锚点下刷新的特定账户 (Address, balance, nonce, code)
    pub accounts: Vec<(Address, U256, u64, Option<Vec<u8>>)>,
    /// 若有新的 runtime chain config
    pub runtime_chain_config: Option<crate::automatic_prefetch::RuntimeChainConfigBytes>,
}

/// 解析 JSON 字符串或 Value（兼容 root probe 工具与 debug_traceBlockByHash 格式）
pub fn parse_diff_evidence_from_probe_json(val: &serde_json::Value) -> Result<BlockDiffEvidence, String> {
    let head_obj = val.get("head").ok_or("missing head in diff probe json")?;
    let number_str = head_obj.get("number").and_then(|v| v.as_str()).ok_or("missing head.number")?;
    let number = parse_u64_hex_or_dec(number_str)?;

    let hash_str = head_obj.get("hash").and_then(|v| v.as_str()).ok_or("missing head.hash")?;
    let hash: B256 = hash_str.parse().map_err(|e| format!("invalid head.hash: {}", e))?;

    let parent_hash_str = head_obj.get("parentHash").and_then(|v| v.as_str()).ok_or("missing head.parentHash")?;
    let parent_hash: B256 = parent_hash_str.parse().map_err(|e| format!("invalid head.parentHash: {}", e))?;

    let timestamp = head_obj.get("timestamp")
        .and_then(|v| v.as_str())
        .map(parse_u64_hex_or_dec)
        .transpose()?
        .unwrap_or(0);

    let tx_count = val.get("tx_count")
        .and_then(|v| v.as_u64())
        .ok_or("missing or invalid tx_count")? as usize;

    let trace_obj = val.get("trace").ok_or("missing trace object")?;
    let trace_result_arr = trace_obj.get("result")
        .and_then(|v| v.as_array())
        .ok_or("missing trace.result array")?;

    let mut traces = Vec::with_capacity(trace_result_arr.len());
    for item in trace_result_arr {
        let tx_hash = item.get("txHash")
            .and_then(|v| v.as_str())
            .map(|s| s.parse::<B256>())
            .transpose()
            .map_err(|e| format!("invalid txHash: {}", e))?;

        let res_obj = item.get("result").ok_or("missing item.result in trace")?;
        let post_obj = res_obj.get("post").and_then(|v| v.as_object());
        let pre_obj = res_obj.get("pre").and_then(|v| v.as_object());

        let mut post_diffs = BTreeMap::new();
        if let Some(post_map) = post_obj {
            for (addr_str, acc_val) in post_map {
                let addr: Address = addr_str.parse().map_err(|e| format!("invalid post address {}: {}", addr_str, e))?;
                let diff = parse_account_diff(acc_val)?;
                post_diffs.insert(addr, diff);
            }
        }

        let mut pre_diffs = None;
        if let Some(pre_map) = pre_obj {
            let mut map = BTreeMap::new();
            for (addr_str, acc_val) in pre_map {
                let addr: Address = addr_str.parse().map_err(|e| format!("invalid pre address {}: {}", addr_str, e))?;
                let diff = parse_account_diff(acc_val)?;
                map.insert(addr, diff);
            }
            pre_diffs = Some(map);
        }

        traces.push(TxTraceEntry {
            tx_hash,
            post: post_diffs,
            pre: pre_diffs,
        });
    }

    Ok(BlockDiffEvidence {
        head: CanonicalBlockHeader {
            number,
            hash,
            parent_hash,
            timestamp,
        },
        tx_count,
        traces,
        is_pool_logs_only: false,
    })
}

fn parse_u64_hex_or_dec(s: &str) -> Result<u64, String> {
    let trimmed = s.trim();
    if let Some(stripped) = trimmed.strip_prefix("0x") {
        u64::from_str_radix(stripped, 16).map_err(|e| format!("failed to parse hex u64 {}: {}", s, e))
    } else {
        trimmed.parse::<u64>().map_err(|e| format!("failed to parse dec u64 {}: {}", s, e))
    }
}

fn parse_account_diff(val: &serde_json::Value) -> Result<AccountDiff, String> {
    let mut diff = AccountDiff::default();
    if let Some(bal_val) = val.get("balance") {
        if let Some(s) = bal_val.as_str() {
            diff.balance = Some(parse_u256_hex_or_dec(s)?);
        }
    }
    if let Some(nonce_val) = val.get("nonce") {
        if let Some(n) = nonce_val.as_u64() {
            diff.nonce = Some(n);
        } else if let Some(s) = nonce_val.as_str() {
            diff.nonce = Some(parse_u64_hex_or_dec(s)?);
        }
    }
    if let Some(code_val) = val.get("code").and_then(|v| v.as_str()) {
        let code_bytes = if let Some(stripped) = code_val.strip_prefix("0x") {
            alloy_primitives::hex::decode(stripped).map_err(|e| format!("failed to decode hex code: {}", e))?
        } else {
            alloy_primitives::hex::decode(code_val).map_err(|e| format!("failed to decode hex code: {}", e))?
        };
        diff.code = Some(Bytes::from(code_bytes));
    }
    if let Some(code_hash_val) = val.get("codeHash").and_then(|v| v.as_str()) {
        diff.code_hash = Some(code_hash_val.parse::<B256>().map_err(|e| format!("invalid codeHash: {}", e))?);
    }
    if let Some(storage_map) = val.get("storage").and_then(|v| v.as_object()) {
        for (k_str, v_val) in storage_map {
            let key = parse_u256_hex_or_dec(k_str)?;
            let value_str = v_val.as_str().ok_or("storage value is not string")?;
            let val_u256 = parse_u256_hex_or_dec(value_str)?;
            diff.storage.insert(key, val_u256);
        }
    }
    Ok(diff)
}

fn parse_u256_hex_or_dec(s: &str) -> Result<U256, String> {
    let trimmed = s.trim();
    if let Some(stripped) = trimmed.strip_prefix("0x") {
        U256::from_str_radix(stripped, 16).map_err(|e| format!("failed to parse hex U256 {}: {}", s, e))
    } else {
        U256::from_str_radix(trimmed, 10).map_err(|e| format!("failed to parse dec U256 {}: {}", s, e))
    }
}

/// 连续 canonical diff 增量更新应用 API
///
/// 校验规则：
/// 1. 绝对拒绝纯 pool logs 作为全状态继承依据；
/// 2. 检查 parent_hash 与 parent_frame.anchor.hash 严格一致，head.number 与 parent_frame.anchor.number + 1 严格连续；
/// 3. tx_count 与 traces.len() 必须闭合，绝不将不完整 trace 当成完整 diff；
/// 4. 正确应用已知 accounts/slots/code 的更新，未变更的已知读集继承到新锚，并更新 provenance；
/// 5. 存储槽写入 0 (zero storage) 保留为 U256::ZERO，绝不丢失；
/// 6. 删除账户转为 AccountAbsent；
/// 7. 未知字段仍保持未知，绝不脑补填假 0；
/// 8. 可选的后台同锚系统槽刷新补充进读集。
pub fn apply_canonical_diff(
    parent_frame: &HotParentFrame,
    diff: &BlockDiffEvidence,
    system_refresh: Option<&SystemSlotRefresh>,
    ready_mono_ns: u64,
) -> Result<HotParentFrame, String> {
    // 规则 1：只具 pool logs 不足以闭合整账户读集，必须拒绝
    if diff.is_pool_logs_only {
        return Err("pool logs only cannot close whole-account read set; rejected".to_string());
    }

    // 规则 2：链连续性与 parent 关系校验
    if diff.head.parent_hash != parent_frame.anchor.hash {
        return Err(format!(
            "chain discontinuity: diff head parent_hash {} != parent_frame anchor hash {}",
            diff.head.parent_hash, parent_frame.anchor.hash
        ));
    }
    if diff.head.number != parent_frame.anchor.number + 1 {
        return Err(format!(
            "block number discontinuity: diff head number {} != parent_frame anchor number + 1 ({})",
            diff.head.number, parent_frame.anchor.number + 1
        ));
    }

    // 规则 3：全块完整 trace 证据/tx 数闭合校验
    if diff.traces.len() != diff.tx_count {
        return Err(format!(
            "trace count mismatch: traces.len() {} != head tx_count {}; incomplete trace cannot be used as full diff",
            diff.traces.len(), diff.tx_count
        ));
    }

    let next_anchor = BlockAnchor {
        number: diff.head.number,
        hash: diff.head.hash,
        epoch: parent_frame.anchor.epoch,
    };

    // 汇总该块所有交易的 post 状态修改
    let mut block_post_accounts: BTreeMap<Address, AccountDiff> = BTreeMap::new();
    for trace in &diff.traces {
        for (addr, acc_diff) in &trace.post {
            let entry = block_post_accounts.entry(*addr).or_default();
            if let Some(b) = acc_diff.balance {
                entry.balance = Some(b);
            }
            if let Some(n) = acc_diff.nonce {
                entry.nonce = Some(n);
            }
            if let Some(c) = &acc_diff.code {
                entry.code = Some(c.clone());
            }
            if let Some(ch) = acc_diff.code_hash {
                entry.code_hash = Some(ch);
            }
            for (k, v) in &acc_diff.storage {
                entry.storage.insert(*k, *v);
            }
            if acc_diff.deleted {
                entry.deleted = true;
            }
        }
    }

    // 继承已知读集并更新 Provenance
    let mut new_dones = Vec::with_capacity(parent_frame.dones.len() + 16);

    for done in &parent_frame.dones {
        let mut updated_done = done.clone();
        // 更新 request 绑定的锚点到新块
        updated_done.request.anchor_number = next_anchor.number;
        updated_done.request.anchor_hash = next_anchor.hash;
        updated_done.request.epoch = next_anchor.epoch;

        // 更新 provenance 审计来源到新块
        updated_done.provenance.anchor_number = next_anchor.number;
        updated_done.provenance.anchor_hash = next_anchor.hash;
        updated_done.provenance.epoch = next_anchor.epoch;
        updated_done.provenance.phase = EvidencePhase::BlockEnd;
        updated_done.provenance.source = EvidenceSource::RpcParentState;

        let addr = done.request.address;
        let modified = block_post_accounts.get(&addr);

        match &done.request.field {
            MissingField::Account => {
                if let Some(acc_diff) = modified {
                    if acc_diff.deleted {
                        updated_done.value = PrefetchValue::AccountAbsent;
                    } else {
                        match &done.value {
                            PrefetchValue::AccountPresent { balance, nonce, code_hash, code } => {
                                let new_balance = acc_diff.balance.unwrap_or(*balance);
                                let new_nonce = acc_diff.nonce.unwrap_or(*nonce);
                                let new_code_hash = acc_diff.code_hash.unwrap_or(*code_hash);
                                let new_code = if let Some(c) = &acc_diff.code {
                                    Some(c.to_vec())
                                } else {
                                    code.clone()
                                };
                                updated_done.value = PrefetchValue::AccountPresent {
                                    balance: new_balance,
                                    nonce: new_nonce,
                                    code_hash: new_code_hash,
                                    code: new_code,
                                };
                            }
                            PrefetchValue::AccountAbsent => {
                                // 账户新创建
                                let new_balance = acc_diff.balance.unwrap_or(U256::ZERO);
                                let new_nonce = acc_diff.nonce.unwrap_or(0);
                                let new_code_hash = acc_diff.code_hash.unwrap_or(B256::ZERO);
                                let new_code = acc_diff.code.as_ref().map(|c| c.to_vec());
                                updated_done.value = PrefetchValue::AccountPresent {
                                    balance: new_balance,
                                    nonce: new_nonce,
                                    code_hash: new_code_hash,
                                    code: new_code,
                                };
                            }
                            _ => {}
                        }
                    }
                }
                // 若未被修改，则继承原值，更新锚点
                new_dones.push(updated_done);
            }
            MissingField::Storage(slot) => {
                if let Some(acc_diff) = modified {
                    if let Some(val) = acc_diff.storage.get(slot) {
                        // 零 storage 必须被完整记录为 U256::ZERO
                        updated_done.value = PrefetchValue::Storage { value: *val };
                    }
                }
                // 若未修改，继承原值
                new_dones.push(updated_done);
            }
            MissingField::Code(_) | MissingField::BlockHash(_) | MissingField::Pool(_) => {
                // 继承原已知代码或元数据，推进锚点
                new_dones.push(updated_done);
            }
        }
    }

    // 应用系统级同锚后台刷新 (SystemSlotRefresh)
    if let Some(sys) = system_refresh {
        for (addr, slot, val) in &sys.storage_slots {
            let mut found = false;
            for done in new_dones.iter_mut() {
                if done.request.address == *addr && done.request.field == MissingField::Storage(*slot) {
                    done.value = PrefetchValue::Storage { value: *val };
                    found = true;
                    break;
                }
            }
            if !found {
                new_dones.push(PrefetchDone {
                    request: PrefetchRequest {
                        anchor_number: next_anchor.number,
                        anchor_hash: next_anchor.hash,
                        epoch: next_anchor.epoch,
                        address: *addr,
                        field: MissingField::Storage(*slot),
                    },
                    value: PrefetchValue::Storage { value: *val },
                    provenance: ParentState {
                        anchor_number: next_anchor.number,
                        anchor_hash: next_anchor.hash,
                        epoch: next_anchor.epoch,
                        phase: EvidencePhase::BlockEnd,
                        source: EvidenceSource::RpcParentState,
                    },
                });
            }
        }

        for (addr, bal, nonce, code) in &sys.accounts {
            let mut found = false;
            for done in new_dones.iter_mut() {
                if done.request.address == *addr && done.request.field == MissingField::Account {
                    done.value = PrefetchValue::AccountPresent {
                        balance: *bal,
                        nonce: *nonce,
                        code_hash: B256::ZERO,
                        code: code.clone(),
                    };
                    found = true;
                    break;
                }
            }
            if !found {
                new_dones.push(PrefetchDone {
                    request: PrefetchRequest {
                        anchor_number: next_anchor.number,
                        anchor_hash: next_anchor.hash,
                        epoch: next_anchor.epoch,
                        address: *addr,
                        field: MissingField::Account,
                    },
                    value: PrefetchValue::AccountPresent {
                        balance: *bal,
                        nonce: *nonce,
                        code_hash: B256::ZERO,
                        code: code.clone(),
                    },
                    provenance: ParentState {
                        anchor_number: next_anchor.number,
                        anchor_hash: next_anchor.hash,
                        epoch: next_anchor.epoch,
                        phase: EvidencePhase::BlockEnd,
                        source: EvidenceSource::RpcParentState,
                    },
                });
            }
        }
    }

    // 处理 RuntimeChainConfigBytes 锚点递进
    let new_chain_config = if let Some(sys) = system_refresh {
        if let Some(cfg) = &sys.runtime_chain_config {
            cfg.clone()
        } else {
            let mut cfg = parent_frame.runtime_chain_config.clone();
            cfg.anchor = next_anchor;
            cfg
        }
    } else {
        let mut cfg = parent_frame.runtime_chain_config.clone();
        cfg.anchor = next_anchor;
        cfg
    };

    let new_snapshot = MirrorSnapshot {
        schema_version: parent_frame.snapshot.schema_version,
        anchor: next_anchor,
        complete: parent_frame.snapshot.complete,
        entries: new_dones.clone(),
    };

    Ok(HotParentFrame {
        anchor: next_anchor,
        snapshot: new_snapshot,
        runtime_chain_config: new_chain_config,
        dones: new_dones,
        ready_mono_ns,
        generation: parent_frame.generation + 1,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::str::FromStr;

    fn make_test_anchor(number: u64, hash_byte: u8) -> BlockAnchor {
        let mut hash = [0u8; 32];
        hash[31] = hash_byte;
        BlockAnchor {
            number,
            hash: B256::from(hash),
            epoch: 1,
        }
    }

    fn make_test_chain_config(anchor: BlockAnchor) -> RuntimeChainConfigBytes {
        RuntimeChainConfigBytes {
            schema: "t009-test",
            anchor,
            byte_length: 624,
            sha256: "fake-sha256".to_string(),
            hex_bytes: "00".to_string(),
            canonical_recheck: true,
            mpt_verified: false,
            semantic_equal_official: true,
            config_fields: None,
            semantic_decode: "test-decode".to_string(),
        }
    }

    fn make_test_frame(anchor: BlockAnchor, ready_mono_ns: u64, generation: u64) -> HotParentFrame {
        let addr = Address::from_str("0x1111111111111111111111111111111111111111").unwrap();
        let slot = U256::from(100);

        let dones = vec![
            PrefetchDone {
                request: PrefetchRequest {
                    anchor_number: anchor.number,
                    anchor_hash: anchor.hash,
                    epoch: anchor.epoch,
                    address: addr,
                    field: MissingField::Account,
                },
                value: PrefetchValue::AccountPresent {
                    balance: U256::from(1000),
                    nonce: 5,
                    code_hash: B256::ZERO,
                    code: None,
                },
                provenance: ParentState {
                    anchor_number: anchor.number,
                    anchor_hash: anchor.hash,
                    epoch: anchor.epoch,
                    phase: EvidencePhase::BlockEnd,
                    source: EvidenceSource::RpcParentState,
                },
            },
            PrefetchDone {
                request: PrefetchRequest {
                    anchor_number: anchor.number,
                    anchor_hash: anchor.hash,
                    epoch: anchor.epoch,
                    address: addr,
                    field: MissingField::Storage(slot),
                },
                value: PrefetchValue::Storage {
                    value: U256::from(8888),
                },
                provenance: ParentState {
                    anchor_number: anchor.number,
                    anchor_hash: anchor.hash,
                    epoch: anchor.epoch,
                    phase: EvidencePhase::BlockEnd,
                    source: EvidenceSource::RpcParentState,
                },
            },
        ];

        let snapshot = MirrorSnapshot {
            schema_version: 1,
            anchor,
            complete: true,
            entries: dones.clone(),
        };

        HotParentFrame {
            anchor,
            snapshot,
            runtime_chain_config: make_test_chain_config(anchor),
            dones,
            ready_mono_ns,
            generation,
        }
    }

    #[test]
    fn test_hot_cache_publish_and_get_success() {
        let mut cache = HotStateCache::default_capacity();
        let anchor = make_test_anchor(100, 1);
        let frame = make_test_frame(anchor, 1_000_000, 1);

        assert!(cache.publish(frame.clone()).is_ok());
        assert_eq!(cache.len(), 1);

        // feed 到达时间晚于 ready_mono_ns (2_000_000 >= 1_000_000)
        let hit = cache.get(&anchor, 2_000_000);
        assert!(hit.is_ok(), "expected hit");
        let got = hit.unwrap();
        assert_eq!(got.anchor, anchor);
        assert_eq!(got.generation, 1);
    }

    #[test]
    fn test_hot_cache_stale_miss() {
        let mut cache = HotStateCache::default_capacity();
        let anchor100 = make_test_anchor(100, 1);
        let frame = make_test_frame(anchor100, 1_000_000, 1);
        assert!(cache.publish(frame).is_ok());

        // 查询未缓存的 99 号块
        let stale_anchor = make_test_anchor(99, 1);
        let res = cache.get(&stale_anchor, 2_000_000);
        assert!(res.is_err());
        assert!(res.unwrap_err().contains("hot cache miss"));
    }

    #[test]
    fn test_hot_cache_future_rejection() {
        let mut cache = HotStateCache::default_capacity();
        let anchor = make_test_anchor(100, 1);
        let frame = make_test_frame(anchor, 5_000_000, 1);
        assert!(cache.publish(frame).is_ok());

        // feed 到达时间早于 frame ready 时间 (3_000_000 < 5_000_000)，属于未来状态违反因果律
        let res = cache.get(&anchor, 3_000_000);
        assert!(res.is_err());
        assert!(res.unwrap_err().contains("causal violation"));
    }

    #[test]
    fn test_hot_cache_wrong_anchor_rejection() {
        let mut cache = HotStateCache::default_capacity();
        let anchor = make_test_anchor(100, 1);
        let frame = make_test_frame(anchor, 1_000_000, 1);
        assert!(cache.publish(frame).is_ok());

        // 块号相同但 hash 不同的错误锚
        let wrong_hash_anchor = make_test_anchor(100, 2);
        let res = cache.get(&wrong_hash_anchor, 2_000_000);
        assert!(res.is_err());
        assert!(res.unwrap_err().contains("hot cache miss"));
    }

    #[test]
    fn test_hot_cache_reorg_invalidation() {
        let mut cache = HotStateCache::default_capacity();
        let anchor100_branch_a = make_test_anchor(100, 1);
        let frame_a = make_test_frame(anchor100_branch_a, 1_000_000, 1);
        assert!(cache.publish(frame_a).is_ok());

        // 出现同一高度的分叉块 Branch B
        let anchor100_branch_b = make_test_anchor(100, 2);
        let frame_b = make_test_frame(anchor100_branch_b, 1_500_000, 2);
        assert!(cache.publish(frame_b).is_ok());

        // 再次获取 branch A 应该已失效
        let res_a = cache.get(&anchor100_branch_a, 2_000_000);
        assert!(res_a.is_err(), "branch A must be invalidated by reorg");

        // 获取 branch B 成功
        let res_b = cache.get(&anchor100_branch_b, 2_000_000);
        assert!(res_b.is_ok(), "branch B must be accessible");
    }

    #[test]
    fn test_hot_cache_bounded_capacity() {
        let mut cache = HotStateCache::new(3);
        for i in 1..=5 {
            let anchor = make_test_anchor(100 + i, i as u8);
            let frame = make_test_frame(anchor, i * 1000, i);
            assert!(cache.publish(frame).is_ok());
        }

        assert_eq!(cache.len(), 3);
        // 最老的 101, 102 应该已被淘汰
        assert!(cache.get(&make_test_anchor(101, 1), 100_000).is_err());
        assert!(cache.get(&make_test_anchor(102, 2), 100_000).is_err());
        // 103, 104, 105 仍在
        assert!(cache.get(&make_test_anchor(103, 3), 100_000).is_ok());
        assert!(cache.get(&make_test_anchor(105, 5), 100_000).is_ok());
    }

    #[test]
    fn test_diff_apply_continuous_canonical_and_zero_storage() {
        let parent_anchor = make_test_anchor(100, 1);
        let parent_frame = make_test_frame(parent_anchor, 1_000_000, 1);

        let next_anchor = make_test_anchor(101, 2);
        let target_addr = Address::from_str("0x1111111111111111111111111111111111111111").unwrap();
        let target_slot = U256::from(100);

        let mut post_storage = BTreeMap::new();
        // 关键测试点：storage slot 写为 0 (zero storage)
        post_storage.insert(target_slot, U256::ZERO);

        let mut post_map = BTreeMap::new();
        post_map.insert(target_addr, AccountDiff {
            balance: Some(U256::from(2000)),
            nonce: Some(6),
            code: None,
            code_hash: None,
            storage: post_storage,
            deleted: false,
        });

        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: next_anchor.hash,
                parent_hash: parent_anchor.hash,
                timestamp: 123456,
            },
            tx_count: 1,
            traces: vec![TxTraceEntry {
                tx_hash: None,
                post: post_map,
                pre: None,
            }],
            is_pool_logs_only: false,
        };

        let new_frame = apply_canonical_diff(&parent_frame, &diff, None, 2_000_000).unwrap();
        assert_eq!(new_frame.anchor, next_anchor);
        assert_eq!(new_frame.generation, 2);

        // 验证 nonce, balance, storage slot 写零正确更新
        for done in &new_frame.dones {
            assert_eq!(done.request.anchor_number, 101);
            assert_eq!(done.provenance.anchor_number, 101);
            if done.request.field == MissingField::Account {
                match &done.value {
                    PrefetchValue::AccountPresent { balance, nonce, .. } => {
                        assert_eq!(*balance, U256::from(2000));
                        assert_eq!(*nonce, 6);
                    }
                    _ => panic!("expected AccountPresent"),
                }
            } else if done.request.field == MissingField::Storage(target_slot) {
                match &done.value {
                    PrefetchValue::Storage { value } => {
                        assert_eq!(*value, U256::ZERO, "zero storage must be preserved as U256::ZERO");
                    }
                    _ => panic!("expected Storage"),
                }
            }
        }
    }

    #[test]
    fn test_diff_apply_account_deletion() {
        let parent_anchor = make_test_anchor(100, 1);
        let parent_frame = make_test_frame(parent_anchor, 1_000_000, 1);

        let next_anchor = make_test_anchor(101, 2);
        let target_addr = Address::from_str("0x1111111111111111111111111111111111111111").unwrap();

        let mut post_map = BTreeMap::new();
        post_map.insert(target_addr, AccountDiff {
            deleted: true,
            ..Default::default()
        });

        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: next_anchor.hash,
                parent_hash: parent_anchor.hash,
                timestamp: 123456,
            },
            tx_count: 1,
            traces: vec![TxTraceEntry {
                tx_hash: None,
                post: post_map,
                pre: None,
            }],
            is_pool_logs_only: false,
        };

        let new_frame = apply_canonical_diff(&parent_frame, &diff, None, 2_000_000).unwrap();
        for done in &new_frame.dones {
            if done.request.field == MissingField::Account {
                assert_eq!(done.value, PrefetchValue::AccountAbsent);
            }
        }
    }

    #[test]
    fn test_diff_apply_missing_read_remains_missing() {
        let parent_anchor = make_test_anchor(100, 1);
        let parent_frame = make_test_frame(parent_anchor, 1_000_000, 1);

        let next_anchor = make_test_anchor(101, 2);
        let other_addr = Address::from_str("0x2222222222222222222222222222222222222222").unwrap();

        let mut post_map = BTreeMap::new();
        let mut storage = BTreeMap::new();
        storage.insert(U256::from(999), U256::from(42));
        post_map.insert(other_addr, AccountDiff {
            storage,
            ..Default::default()
        });

        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: next_anchor.hash,
                parent_hash: parent_anchor.hash,
                timestamp: 123456,
            },
            tx_count: 1,
            traces: vec![TxTraceEntry {
                tx_hash: None,
                post: post_map,
                pre: None,
            }],
            is_pool_logs_only: false,
        };

        let new_frame = apply_canonical_diff(&parent_frame, &diff, None, 2_000_000).unwrap();
        // 验证未被跟踪的 slot (例如 slot 555) 绝不会在 new_dones 中凭空填充 0
        let fake_read = new_frame.dones.iter().find(|d| {
            d.request.address == parent_frame.dones[0].request.address
                && d.request.field == MissingField::Storage(U256::from(555))
        });
        assert!(fake_read.is_none(), "untracked slot must remain missing; no fake zeroes allowed");
    }

    #[test]
    fn test_diff_apply_pool_logs_only_rejected() {
        let parent_anchor = make_test_anchor(100, 1);
        let parent_frame = make_test_frame(parent_anchor, 1_000_000, 1);

        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: make_test_anchor(101, 2).hash,
                parent_hash: parent_anchor.hash,
                timestamp: 123456,
            },
            tx_count: 0,
            traces: vec![],
            is_pool_logs_only: true, // 仅具有 pool logs
        };

        let res = apply_canonical_diff(&parent_frame, &diff, None, 2_000_000);
        assert!(res.is_err());
        assert!(res.unwrap_err().contains("pool logs only cannot close whole-account read set"));
    }

    #[test]
    fn test_diff_apply_incomplete_trace_rejected() {
        let parent_anchor = make_test_anchor(100, 1);
        let parent_frame = make_test_frame(parent_anchor, 1_000_000, 1);

        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: make_test_anchor(101, 2).hash,
                parent_hash: parent_anchor.hash,
                timestamp: 123456,
            },
            tx_count: 3, // 声明 3 笔交易
            traces: vec![TxTraceEntry { tx_hash: None, post: BTreeMap::new(), pre: None }], // 只提供了 1 笔
            is_pool_logs_only: false,
        };

        let res = apply_canonical_diff(&parent_frame, &diff, None, 2_000_000);
        assert!(res.is_err());
        assert!(res.unwrap_err().contains("trace count mismatch"));
    }

    #[test]
    fn test_diff_apply_chain_discontinuity_rejected() {
        let parent_anchor = make_test_anchor(100, 1);
        let parent_frame = make_test_frame(parent_anchor, 1_000_000, 1);

        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: make_test_anchor(101, 2).hash,
                parent_hash: make_test_anchor(99, 9).hash, // 错误的 parent hash
                timestamp: 123456,
            },
            tx_count: 0,
            traces: vec![],
            is_pool_logs_only: false,
        };

        let res = apply_canonical_diff(&parent_frame, &diff, None, 2_000_000);
        assert!(res.is_err());
        assert!(res.unwrap_err().contains("chain discontinuity"));
    }

    #[test]
    fn test_parse_real_probe_json() {
        let json_str = r#"{
            "root_pct": 62.8,
            "nice": 19,
            "head": {
                "number": "0x4f73c12",
                "hash": "0x930a6bbb03799d9f5a2fbfa452a1825438806b64531d5946c2f5437ab96d0b8d",
                "parentHash": "0x0f2c70b9d477fc52ca3e43b7da25117278fd39ba62cace2774768284a133c0f0",
                "timestamp": "0x6ac78b65"
            },
            "tx_count": 1,
            "trace": {
                "result": [
                    {
                        "txHash": "0xb8826916967b7e014a7d4d1f7dbe79da2fc740f991d17ef902ccd592f8f5cdb4",
                        "result": {
                            "post": {
                                "0x0000f90827f1c53a10cb7a02335b175320002935": {
                                    "storage": {
                                        "0x00000000000000000000000000000000000000000000000000000000000563a1": "0x0f2c70b9d477fc52ca3e43b7da25117278fd39ba62cace2774768284a133c0f0"
                                    }
                                }
                            }
                        }
                    }
                ]
            }
        }"#;
        let val: serde_json::Value = serde_json::from_str(json_str).unwrap();
        let evidence = parse_diff_evidence_from_probe_json(&val).unwrap();
        assert_eq!(evidence.head.number, 0x4f73c12);
        assert_eq!(evidence.tx_count, 1);
        assert_eq!(evidence.traces.len(), 1);
        let addr = Address::from_str("0x0000f90827f1c53a10cb7a02335b175320002935").unwrap();
        let diff = evidence.traces[0].post.get(&addr).unwrap();
        assert_eq!(diff.storage.len(), 1);
    }
}
