pub use crate::automatic_prefetch::RuntimeChainConfigBytes;
use alloy_primitives::{keccak256, Address, Bytes, B256, U256};
use feed_state_mirror::{
    BlockAnchor, EvidencePhase, EvidenceSource, MirrorSnapshot, MissingField, ParentState,
    PrefetchDone, PrefetchRequest, PrefetchValue,
};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet, VecDeque};

/// Empty code hash: keccak256("")
pub const KECCAK256_EMPTY: B256 = B256::new([
    0xc5, 0xd2, 0x46, 0x01, 0x86, 0xf7, 0x23, 0x3c, 0x92, 0x7e, 0x7d, 0xb2, 0xdc, 0xc7, 0x03, 0xc0,
    0xe5, 0x00, 0xb6, 0x53, 0xca, 0x82, 0x27, 0x3b, 0x7b, 0xfa, 0xd8, 0x04, 0x5d, 0x85, 0xa4, 0x70,
]);

/// Arbitrum Nitro 链配置/运行时敏感核心系统地址

/// 共享接口合同：常驻热态父帧（字段名与类型严格保持）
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
    /// 严格校验 anchor、snapshot、dones 全项一致与 provenance，杜绝伪造与陈旧/未来字段混入
    pub fn publish(&mut self, frame: HotParentFrame) -> Result<(), String> {
        // 1. Anchor 自身一致性校验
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

        // 2. snapshot.entries 与 dones 必须同一完整集合、全项内容、全项 provenance 严格一致校验
        if frame.snapshot.entries.len() != frame.dones.len() {
            return Err(format!(
                "snapshot.entries.len() ({}) != dones.len() ({}); sets must be identical",
                frame.snapshot.entries.len(),
                frame.dones.len()
            ));
        }

        for (idx, (s_entry, done)) in frame
            .snapshot
            .entries
            .iter()
            .zip(frame.dones.iter())
            .enumerate()
        {
            if s_entry.request != done.request {
                return Err(format!(
                    "entry[{}] request mismatch between snapshot and dones: {:?} vs {:?}",
                    idx, s_entry.request, done.request
                ));
            }
            if s_entry.value != done.value {
                return Err(format!(
                    "entry[{}] value mismatch between snapshot and dones: {:?} vs {:?}",
                    idx, s_entry.value, done.value
                ));
            }
            if s_entry.provenance != done.provenance {
                return Err(format!(
                    "entry[{}] provenance mismatch between snapshot and dones: {:?} vs {:?}",
                    idx, s_entry.provenance, done.provenance
                ));
            }

            // 校验每一项的 request 锚点必须严格绑定当前 frame.anchor
            if done.request.anchor_number != frame.anchor.number
                || done.request.anchor_hash != frame.anchor.hash
                || done.request.epoch != frame.anchor.epoch
            {
                return Err(format!(
                    "entry[{}] request anchor mismatch: expected {:?}, got number {} hash {} epoch {}",
                    idx, frame.anchor, done.request.anchor_number, done.request.anchor_hash, done.request.epoch
                ));
            }

            // 校验每一项的 provenance 锚点必须严格绑定当前 frame.anchor，绝不允许陈旧/异锚
            if done.provenance.anchor_number != frame.anchor.number
                || done.provenance.anchor_hash != frame.anchor.hash
                || done.provenance.epoch != frame.anchor.epoch
            {
                return Err(format!(
                    "entry[{}] provenance anchor mismatch: expected {:?}, got number {} hash {} epoch {}",
                    idx, frame.anchor, done.provenance.anchor_number, done.provenance.anchor_hash, done.provenance.epoch
                ));
            }
        }

        // 3. Generation 校验：必须 > 0 且单调递增
        if frame.generation == 0 {
            return Err("invalid generation 0; generation must be > 0".to_string());
        }
        if !self.frames.is_empty() && frame.generation <= self.latest_generation {
            return Err(format!(
                "generation non-monotonic: new frame generation {} <= cache latest_generation {}",
                frame.generation, self.latest_generation
            ));
        }

        // 4. Reorg 检查与分叉失效：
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

        // 5. 有界淘汰：超出容量时弹出头部最老数据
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
                // 绝不重标旧父锚，原样返回完整帧克隆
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
    pub error: Option<String>,
}

/// 全块 prestateTracer diff 完整证据
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct BlockDiffEvidence {
    pub head: CanonicalBlockHeader,
    pub tx_count: usize,
    pub canonical_tx_hashes: Vec<B256>,
    pub traces: Vec<TxTraceEntry>,
    pub is_pool_logs_only: bool,
}

/// 系统状态与跟踪字段同锚后台刷新
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(bound(deserialize = "'de: 'static"))]
pub struct SystemSlotRefresh {
    /// 明确绑定的目标锚点，必须与待更新块锚点一致
    pub target_anchor: feed_state_mirror::BlockAnchor,
    /// 新锚点下刷新的特定账户特定 storage slots（如 ArbOS history storage slot, L1 pricing 等）
    pub storage_slots: Vec<(Address, U256, U256)>,
    /// 新锚点下刷新的特定账户 (Address, balance, nonce, code)
    pub accounts: Vec<(Address, U256, u64, Option<Vec<u8>>)>,
    /// 若有新的 runtime chain config（其 anchor 亦必须匹配 target_anchor）
    pub runtime_chain_config: Option<crate::automatic_prefetch::RuntimeChainConfigBytes>,
}

/// 解析 JSON（兼容 root probe 工具与 debug_traceBlockByHash 格式）
pub fn parse_diff_evidence_from_probe_json(
    val: &serde_json::Value,
) -> Result<BlockDiffEvidence, String> {
    let head_obj = val.get("head").ok_or("missing head in diff probe json")?;
    let number_str = head_obj
        .get("number")
        .and_then(|v| v.as_str())
        .ok_or("missing head.number")?;
    let number = parse_u64_hex_or_dec(number_str)?;

    let hash_str = head_obj
        .get("hash")
        .and_then(|v| v.as_str())
        .ok_or("missing head.hash")?;
    let hash: B256 = hash_str
        .parse()
        .map_err(|e| format!("invalid head.hash: {}", e))?;

    let parent_hash_str = head_obj
        .get("parentHash")
        .and_then(|v| v.as_str())
        .ok_or("missing head.parentHash")?;
    let parent_hash: B256 = parent_hash_str
        .parse()
        .map_err(|e| format!("invalid head.parentHash: {}", e))?;

    let timestamp = head_obj
        .get("timestamp")
        .and_then(|v| v.as_str())
        .map(parse_u64_hex_or_dec)
        .transpose()?
        .unwrap_or(0);

    let tx_count = val
        .get("tx_count")
        .and_then(|v| v.as_u64())
        .ok_or("missing or invalid tx_count")? as usize;

    let trace_obj = val.get("trace").ok_or("missing trace object")?;
    let trace_result_arr = trace_obj
        .get("result")
        .and_then(|v| v.as_array())
        .ok_or("missing trace.result array")?;

    // Canonical identity must come from the separately fetched block transaction list.
    let mut canonical_tx_hashes = Vec::with_capacity(trace_result_arr.len());
    if let Some(explicit_hashes) = val.get("canonical_tx_hashes").and_then(|v| v.as_array()) {
        for h_val in explicit_hashes {
            let h_str = h_val
                .as_str()
                .ok_or("canonical_tx_hashes element is not string")?;
            let h: B256 = h_str
                .parse()
                .map_err(|e| format!("invalid tx hash in canonical_tx_hashes: {}", e))?;
            canonical_tx_hashes.push(h);
        }
    }

    let mut traces = Vec::with_capacity(trace_result_arr.len());
    for item in trace_result_arr {
        let item_error = item
            .get("error")
            .and_then(|v| v.as_str())
            .map(|s| s.to_string());

        let tx_hash = item
            .get("txHash")
            .and_then(|v| v.as_str())
            .map(|s| s.parse::<B256>())
            .transpose()
            .map_err(|e| format!("invalid txHash: {}", e))?;

        let res_obj = item.get("result");
        let mut post_diffs = BTreeMap::new();
        let mut pre_diffs = None;

        if let Some(res) = res_obj {
            if let Some(post_map) = res.get("post").and_then(|v| v.as_object()) {
                for (addr_str, acc_val) in post_map {
                    let addr: Address = addr_str
                        .parse()
                        .map_err(|e| format!("invalid post address {}: {}", addr_str, e))?;
                    let diff = parse_account_diff(acc_val)?;
                    post_diffs.insert(addr, diff);
                }
            }

            if let Some(pre_map) = res.get("pre").and_then(|v| v.as_object()) {
                let mut map = BTreeMap::new();
                for (addr_str, acc_val) in pre_map {
                    let addr: Address = addr_str
                        .parse()
                        .map_err(|e| format!("invalid pre address {}: {}", addr_str, e))?;
                    let diff = parse_account_diff(acc_val)?;
                    map.insert(addr, diff);
                }
                pre_diffs = Some(map);
            }
        }

        traces.push(TxTraceEntry {
            tx_hash,
            post: post_diffs,
            pre: pre_diffs,
            error: item_error,
        });
    }

    if val
        .get("canonical_tx_hashes")
        .and_then(|v| v.as_array())
        .is_none()
    {
        return Err(
            "missing independent canonical_tx_hashes from canonical block transaction list".into(),
        );
    }

    Ok(BlockDiffEvidence {
        head: CanonicalBlockHeader {
            number,
            hash,
            parent_hash,
            timestamp,
        },
        tx_count,
        canonical_tx_hashes,
        traces,
        is_pool_logs_only: false,
    })
}

fn parse_u64_hex_or_dec(s: &str) -> Result<u64, String> {
    let trimmed = s.trim();
    if let Some(stripped) = trimmed.strip_prefix("0x") {
        u64::from_str_radix(stripped, 16)
            .map_err(|e| format!("failed to parse hex u64 {}: {}", s, e))
    } else {
        trimmed
            .parse::<u64>()
            .map_err(|e| format!("failed to parse dec u64 {}: {}", s, e))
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
            alloy_primitives::hex::decode(stripped)
                .map_err(|e| format!("failed to decode hex code: {}", e))?
        } else {
            alloy_primitives::hex::decode(code_val)
                .map_err(|e| format!("failed to decode hex code: {}", e))?
        };
        diff.code = Some(Bytes::from(code_bytes));
    }
    if let Some(code_hash_val) = val.get("codeHash").and_then(|v| v.as_str()) {
        diff.code_hash = Some(
            code_hash_val
                .parse::<B256>()
                .map_err(|e| format!("invalid codeHash: {}", e))?,
        );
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
        U256::from_str_radix(stripped, 16)
            .map_err(|e| format!("failed to parse hex U256 {}: {}", s, e))
    } else {
        U256::from_str_radix(trimmed, 10)
            .map_err(|e| format!("failed to parse dec U256 {}: {}", s, e))
    }
}

/// 状态演进模拟器中已知的账户快照信息
#[derive(Clone, Debug)]
struct EvolvingAccount {
    account_known: bool,
    is_present: bool,
    was_deleted: bool,
    balance: U256,
    nonce: u64,
    code_hash: B256,
    code: Option<Vec<u8>>,
    storage: BTreeMap<U256, U256>,
}

/// 连续 canonical diff 增量更新应用核心 API
///
/// 严格执行父级 review 6 大规范：
/// 1. 绝对拒绝纯 pool logs（不可闭合全状态）；
/// 2. 链连续性与 parent 关系闭合；
/// 3. 全块完整 trace 证据/tx 数闭合校验，对齐 canonical tx hashes 顺序，拒绝重复/缺漏/error/空 result；
/// 4. 基于 pinned-prestate.go 真实 diff 算法顺序执行交易：
///    - pre-only storage 清零（从 post 省略则置 U256::ZERO，绝不可沿用旧值）；
///    - pre-only account 删除（从 post 省略则置 Absent 并彻底清空其全部 storage）；
///    - 交易顺序应用删除与重建；
///    - 绝不默认 B256::ZERO 作为 code_hash，根据真实 code 计算 keccak256，空为 KECCAK256_EMPTY；
///    - 拒绝推断未知字段为 0（未跟踪字段保持未知）；
/// 5. SystemSlotRefresh 必须严格绑定 next_anchor 且逐项校验；
/// 6. RuntimeChainConfig 重锚必须证明敏感系统合约在完整 diff 中无变化或同锚 RPC 刷新。
pub fn apply_canonical_diff(
    parent_frame: &HotParentFrame,
    diff: &BlockDiffEvidence,
    system_refresh: Option<&SystemSlotRefresh>,
    ready_mono_ns: u64,
) -> Result<HotParentFrame, String> {
    // 1. 规则 1：只具 pool logs 不足以闭合整账户读集，必须拒绝
    if diff.is_pool_logs_only {
        return Err("pool logs only cannot close whole-account read set; rejected".to_string());
    }

    // 2. 规则 2：链连续性与 parent 关系校验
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

    let next_anchor = BlockAnchor {
        number: diff.head.number,
        hash: diff.head.hash,
        epoch: parent_frame.anchor.epoch,
    };

    // 3. 规则 3：交易完整性、tx hashes 顺序与 error 拒绝
    if diff.canonical_tx_hashes.len() != diff.tx_count {
        return Err(format!(
            "canonical_tx_hashes count mismatch: count {} != tx_count {}",
            diff.canonical_tx_hashes.len(),
            diff.tx_count
        ));
    }
    if diff.traces.len() != diff.tx_count {
        return Err(format!(
            "trace count mismatch: traces.len() {} != head tx_count {}; incomplete trace cannot be used as full diff",
            diff.traces.len(),
            diff.tx_count
        ));
    }

    // 检查 canonical_tx_hashes 不允许重复
    let mut seen_hashes = BTreeSet::new();
    for (i, hash) in diff.canonical_tx_hashes.iter().enumerate() {
        if !seen_hashes.insert(*hash) {
            return Err(format!(
                "duplicate canonical tx hash detected at index {}: {}",
                i, hash
            ));
        }
    }

    // 逐笔交易对齐 canonical block 交易哈希与顺序，并核对 error
    for (i, trace) in diff.traces.iter().enumerate() {
        let expected_hash = diff.canonical_tx_hashes[i];
        let actual_hash = trace.tx_hash.ok_or_else(|| {
            format!(
                "trace at index {} is missing tx_hash; cannot align with canonical block",
                i
            )
        })?;

        if actual_hash != expected_hash {
            return Err(format!(
                "trace tx_hash mismatch at index {}: expected {}, got {}",
                i, expected_hash, actual_hash
            ));
        }

        if let Some(err) = &trace.error {
            return Err(format!(
                "trace at index {} contains execution error: {}; diff cannot be trusted",
                i, err
            ));
        }
    }

    // 4. 初始化已知账户状态演进模拟器
    let mut accounts_state: BTreeMap<Address, EvolvingAccount> = BTreeMap::new();

    for done in &parent_frame.dones {
        let addr = done.request.address;
        let entry = accounts_state
            .entry(addr)
            .or_insert_with(|| EvolvingAccount {
                account_known: false,
                is_present: false,
                was_deleted: false,
                balance: U256::ZERO,
                nonce: 0,
                code_hash: KECCAK256_EMPTY,
                code: None,
                storage: BTreeMap::new(),
            });

        match &done.value {
            PrefetchValue::AccountPresent {
                balance,
                nonce,
                code_hash,
                code,
            } => {
                entry.account_known = true;
                entry.is_present = true;
                entry.balance = *balance;
                entry.nonce = *nonce;
                if let Some(c) = code {
                    let computed = keccak256(c);
                    if computed != *code_hash {
                        return Err(format!("parent frame has contradictory code/code_hash for {addr}: {computed} != {code_hash}"));
                    }
                }
                if *code_hash == B256::ZERO {
                    return Err(format!(
                        "parent frame has unknown zero code_hash for present account {addr}"
                    ));
                }
                entry.code_hash = *code_hash;
                entry.code = code.clone();
            }
            PrefetchValue::AccountAbsent => {
                entry.account_known = true;
                entry.is_present = false;
            }
            PrefetchValue::Storage { value } => {
                if let MissingField::Storage(slot) = done.request.field {
                    entry.storage.insert(slot, *value);
                }
            }
            _ => {}
        }
    }

    // 5. 按照交易顺序应用每一笔交易的 diff（按 pinned-prestate.go 真实语义）
    for (_tx_idx, trace) in diff.traces.iter().enumerate() {
        // (A) 账户删除判定：
        // 根据 pinned-prestate.go 268-270 行：被 SELFDESTRUCT 删除的账户在 diffMode 下
        // 会从 `post` 中剔除 (pruned from post)，但保留在 `pre` 中！
        // 因此：若账户在 pre 中出现且不在 post 中（或者在 post 中显式 deleted = true），该账户在当前 tx 中被删除！
        if let Some(pre_map) = &trace.pre {
            for (addr, _pre_diff) in pre_map {
                let is_in_post = trace.post.contains_key(addr);
                let explicitly_deleted = trace.post.get(addr).map(|d| d.deleted).unwrap_or(false);

                if !is_in_post || explicitly_deleted {
                    let acc = accounts_state
                        .entry(*addr)
                        .or_insert_with(|| EvolvingAccount {
                            account_known: false,
                            is_present: false,
                            was_deleted: false,
                            balance: U256::ZERO,
                            nonce: 0,
                            code_hash: KECCAK256_EMPTY,
                            code: None,
                            storage: BTreeMap::new(),
                        });
                    acc.is_present = false;
                    acc.account_known = true;
                    acc.was_deleted = true;
                    acc.balance = U256::ZERO;
                    acc.nonce = 0;
                    acc.code_hash = KECCAK256_EMPTY;
                    acc.code = None;
                    // 关键：删除账号已有 storage 不可沿用旧值，必须彻底清空！
                    acc.storage.clear();
                }
            }
        }

        // (B) 账户修改与新创建处理
        for (addr, post_diff) in &trace.post {
            if post_diff.deleted {
                let acc = accounts_state
                    .entry(*addr)
                    .or_insert_with(|| EvolvingAccount {
                        account_known: false,
                        is_present: false,
                        was_deleted: false,
                        balance: U256::ZERO,
                        nonce: 0,
                        code_hash: KECCAK256_EMPTY,
                        code: None,
                        storage: BTreeMap::new(),
                    });
                acc.is_present = false;
                acc.account_known = true;
                acc.was_deleted = true;
                acc.balance = U256::ZERO;
                acc.nonce = 0;
                acc.code_hash = KECCAK256_EMPTY;
                acc.code = None;
                acc.storage.clear();
                continue;
            }

            let acc = accounts_state
                .entry(*addr)
                .or_insert_with(|| EvolvingAccount {
                    account_known: false,
                    is_present: false,
                    was_deleted: false,
                    balance: U256::ZERO,
                    nonce: 0,
                    code_hash: KECCAK256_EMPTY,
                    code: None,
                    storage: BTreeMap::new(),
                });

            if !acc.is_present {
                let account_was_tracked = parent_frame.dones.iter().any(|d| {
                    d.request.address == *addr && d.request.field == MissingField::Account
                });
                if !account_was_tracked {
                    // Storage-only reads can still be updated exactly; do not synthesize
                    // account balance/nonce/code from a partial tracer diff.
                    for (slot, value) in &post_diff.storage {
                        acc.storage.insert(*slot, *value);
                    }
                    if let Some(pre_map) = &trace.pre {
                        if let Some(pre_diff) = pre_map.get(addr) {
                            for slot in pre_diff.storage.keys() {
                                if !post_diff.storage.contains_key(slot) {
                                    acc.storage.insert(*slot, U256::ZERO);
                                }
                            }
                        }
                    }
                    continue;
                }
                if post_diff.balance.is_none() || post_diff.nonce.is_none() {
                    return Err(format!(
                        "creation of tracked account {addr} lacks complete balance/nonce evidence"
                    ));
                }
                if let (Some(code), Some(code_hash)) = (&post_diff.code, post_diff.code_hash) {
                    if keccak256(code) != code_hash {
                        return Err(format!("trace has contradictory code/code_hash for {addr}"));
                    }
                }
                if post_diff.code.is_none() && post_diff.code_hash.is_none() {
                    return Err(format!(
                        "creation of tracked account {addr} lacks code or code_hash evidence"
                    ));
                }
                // 原来不存在（Absent）或者刚刚被删除，现在被新建或重新创建
                acc.is_present = true;
                acc.account_known = true;
                acc.balance = post_diff.balance.unwrap_or(U256::ZERO);
                acc.nonce = post_diff.nonce.unwrap_or(0);
                acc.code = post_diff.code.as_ref().map(|c| c.to_vec());
                acc.code_hash = if let Some(ch) = post_diff.code_hash {
                    if ch == B256::ZERO {
                        return Err(format!(
                            "trace has unknown zero code_hash for created account {addr}"
                        ));
                    }
                    ch
                } else if let Some(c) = &acc.code {
                    keccak256(c)
                } else {
                    return Err(format!("created account {addr} has no code hash evidence"));
                };
                // 新建账户之前的旧 storage 已经被清空
            } else {
                // 原来存在，进行增量字段更新
                if let Some(b) = post_diff.balance {
                    acc.balance = b;
                }
                if let Some(n) = post_diff.nonce {
                    acc.nonce = n;
                }
                if let Some(c) = &post_diff.code {
                    acc.code = Some(c.to_vec());
                    acc.code_hash = keccak256(c);
                }
                if let Some(ch) = post_diff.code_hash {
                    if ch != B256::ZERO {
                        acc.code_hash = ch;
                    }
                }
            }

            // (C) Storage 增量更新与清零（按 pinned-prestate.go 真实 diff 算法）：
            // 1. post 中显式出现的 key 为非零新值，直接写入
            for (k, v) in &post_diff.storage {
                acc.storage.insert(*k, *v);
            }

            // 2. 根据 pinned-prestate.go 321-337 行：
            // 若某 slot 在 pre 中存在（旧值非零），但在 post 中省略，说明 newVal == 0！
            // 该 slot 明确清零！将其置为 U256::ZERO！
            if let Some(pre_map) = &trace.pre {
                if let Some(pre_diff) = pre_map.get(addr) {
                    for (k, _pre_val) in &pre_diff.storage {
                        if !post_diff.storage.contains_key(k) {
                            acc.storage.insert(*k, U256::ZERO);
                        }
                    }
                }
            }
        }
    }

    // 6. 继承已知读集并更新 Provenance
    let mut new_dones = Vec::with_capacity(parent_frame.dones.len() + 16);

    for done in &parent_frame.dones {
        let mut updated_done = done.clone();
        updated_done.request.anchor_number = next_anchor.number;
        updated_done.request.anchor_hash = next_anchor.hash;
        updated_done.request.epoch = next_anchor.epoch;

        updated_done.provenance.anchor_number = next_anchor.number;
        updated_done.provenance.anchor_hash = next_anchor.hash;
        updated_done.provenance.epoch = next_anchor.epoch;
        updated_done.provenance.phase = EvidencePhase::BlockEnd;
        updated_done.provenance.source = EvidenceSource::RpcParentState;

        let addr = done.request.address;
        let acc_state = accounts_state.get(&addr);

        match &done.request.field {
            MissingField::Account => {
                if let Some(acc) = acc_state {
                    if !acc.is_present {
                        updated_done.value = PrefetchValue::AccountAbsent;
                    } else {
                        updated_done.value = PrefetchValue::AccountPresent {
                            balance: acc.balance,
                            nonce: acc.nonce,
                            code_hash: acc.code_hash,
                            code: acc.code.clone(),
                        };
                    }
                }
                new_dones.push(updated_done);
            }
            MissingField::Storage(slot) => {
                if let Some(acc) = acc_state {
                    if acc.account_known && !acc.is_present {
                        // 账户被销毁且未重建，storage 不存在（置零）
                        updated_done.value = PrefetchValue::Storage { value: U256::ZERO };
                    } else if let Some(v) = acc.storage.get(slot) {
                        // 已被更新（包含置 0）
                        updated_done.value = PrefetchValue::Storage { value: *v };
                    } else if acc.account_known && acc.was_deleted {
                        // 关键：账户曾被销毁后重建，但未重新写入此 slot：旧 storage 已被彻底销毁，不可沿用旧值，值为 0！
                        updated_done.value = PrefetchValue::Storage { value: U256::ZERO };
                    }
                }
                new_dones.push(updated_done);
            }
            MissingField::Code(_) | MissingField::BlockHash(_) | MissingField::Pool(_) => {
                new_dones.push(updated_done);
            }
        }
    }

    // 7. 应用系统级同锚后台刷新 (SystemSlotRefresh)，逐项验证并补充读集
    if let Some(sys) = system_refresh {
        // 关键返工项：必须严格核对 SystemSlotRefresh 的 target_anchor
        if sys.target_anchor != next_anchor {
            return Err(format!(
                "SystemSlotRefresh target_anchor mismatch: expected {:?}, got {:?}",
                next_anchor, sys.target_anchor
            ));
        }

        for (addr, slot, val) in &sys.storage_slots {
            let mut found = false;
            for done in new_dones.iter_mut() {
                if done.request.address == *addr
                    && done.request.field == MissingField::Storage(*slot)
                {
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
            let mut refreshed_code = code.clone();
            let mut code_hash = if let Some(c) = code {
                if c.is_empty() {
                    KECCAK256_EMPTY
                } else {
                    keccak256(c)
                }
            } else {
                KECCAK256_EMPTY
            };

            let mut found = false;
            for done in new_dones.iter_mut() {
                if done.request.address == *addr && done.request.field == MissingField::Account {
                    if code.is_none() {
                        if let PrefetchValue::AccountPresent {
                            code_hash: old_hash,
                            code: old_code,
                            ..
                        } = &done.value
                        {
                            code_hash = *old_hash;
                            refreshed_code = old_code.clone();
                            if let Some(old) = old_code {
                                if keccak256(old) != code_hash {
                                    return Err(format!(
                                        "existing account {addr} has contradictory code/code_hash"
                                    ));
                                }
                            }
                        } else {
                            return Err(format!(
                                "account refresh for absent account {addr} lacks code evidence"
                            ));
                        }
                    }
                    done.value = PrefetchValue::AccountPresent {
                        balance: *bal,
                        nonce: *nonce,
                        code_hash,
                        code: refreshed_code.clone(),
                    };
                    found = true;
                    break;
                }
            }
            if !found {
                if code.is_none() {
                    return Err(format!(
                        "new account refresh for {addr} lacks code evidence"
                    ));
                }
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
                        code_hash,
                        code: refreshed_code,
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

    // 8. RuntimeChainConfigBytes 继承与重锚事实证据检查
    let new_chain_config = if let Some(sys) = system_refresh {
        if let Some(cfg) = &sys.runtime_chain_config {
            if cfg.anchor != next_anchor {
                return Err(format!(
                    "SystemSlotRefresh runtime_chain_config anchor mismatch: expected {:?}, got {:?}",
                    next_anchor, cfg.anchor
                ));
            }
            cfg.clone()
        } else {
            verify_and_inherit_chain_config(parent_frame, diff, next_anchor)?
        }
    } else {
        verify_and_inherit_chain_config(parent_frame, diff, next_anchor)?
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

/// 检查并证明 ChainConfig 在当前块 diff 中无任何修改，方可继承旧配置
fn verify_and_inherit_chain_config(
    parent_frame: &HotParentFrame,
    diff: &BlockDiffEvidence,
    next_anchor: BlockAnchor,
) -> Result<crate::automatic_prefetch::RuntimeChainConfigBytes, String> {
    let length_req = crate::chain_config_plan::length_request(parent_frame.anchor);
    let length_done = parent_frame
        .dones
        .iter()
        .find(|d| d.request == length_req)
        .ok_or("cannot prove ChainConfig unchanged: tracked length_request missing")?;
    let blob_requests = crate::chain_config_plan::data_requests(parent_frame.anchor, length_done)?;
    let owner = length_req.address;
    let length_slot = match length_req.field {
        MissingField::Storage(s) => s,
        _ => unreachable!(),
    };
    let slots: BTreeSet<U256> = std::iter::once(length_slot)
        .chain(blob_requests.into_iter().filter_map(|r| match r.field {
            MissingField::Storage(s) => Some(s),
            _ => None,
        }))
        .collect();
    for slot in &slots {
        if !parent_frame
            .dones
            .iter()
            .any(|d| d.request.address == owner && d.request.field == MissingField::Storage(*slot))
        {
            return Err(format!(
                "cannot prove ChainConfig unchanged: tracked blob slot {slot} missing"
            ));
        }
    }

    for trace in &diff.traces {
        let post = trace.post.get(&owner);
        let pre = trace.pre.as_ref().and_then(|m| m.get(&owner));
        if post.map(|d| d.deleted).unwrap_or(false) {
            return Err(
                "ChainConfig owner deleted without same-anchor runtime config refresh".into(),
            );
        }
        for slot in &slots {
            if post.map(|d| d.storage.contains_key(slot)).unwrap_or(false)
                || pre.map(|d| d.storage.contains_key(slot)).unwrap_or(false)
            {
                return Err(format!("ChainConfig blob slot {slot} modified in full block diff; same-anchor runtime config refresh required"));
            }
        }
    }

    let mut cfg = parent_frame.runtime_chain_config.clone();
    cfg.anchor = next_anchor;
    Ok(cfg)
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

        let mut dones = vec![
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
                    code_hash: KECCAK256_EMPTY,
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

        // Include the exact pinned ChainConfig length and blob slots required
        // to prove byte-for-byte inheritance across a canonical diff.
        let length_request = crate::chain_config_plan::length_request(anchor);
        let length_done = PrefetchDone {
            request: length_request.clone(),
            value: PrefetchValue::Storage {
                value: U256::from(624),
            },
            provenance: ParentState {
                anchor_number: anchor.number,
                anchor_hash: anchor.hash,
                epoch: anchor.epoch,
                phase: EvidencePhase::BlockEnd,
                source: EvidenceSource::RpcParentState,
            },
        };
        let config_requests =
            crate::chain_config_plan::data_requests(anchor, &length_done).unwrap();
        dones.push(length_done);
        for request in config_requests {
            dones.push(PrefetchDone {
                request,
                value: PrefetchValue::Storage { value: U256::ZERO },
                provenance: ParentState {
                    anchor_number: anchor.number,
                    anchor_hash: anchor.hash,
                    epoch: anchor.epoch,
                    phase: EvidencePhase::BlockEnd,
                    source: EvidenceSource::RpcParentState,
                },
            });
        }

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

        let anchor100_branch_b = make_test_anchor(100, 2);
        let frame_b = make_test_frame(anchor100_branch_b, 1_500_000, 2);
        assert!(cache.publish(frame_b).is_ok());

        let res_a = cache.get(&anchor100_branch_a, 2_000_000);
        assert!(res_a.is_err(), "branch A must be invalidated by reorg");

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
        assert!(cache.get(&make_test_anchor(101, 1), 100_000).is_err());
        assert!(cache.get(&make_test_anchor(102, 2), 100_000).is_err());
        assert!(cache.get(&make_test_anchor(103, 3), 100_000).is_ok());
        assert!(cache.get(&make_test_anchor(105, 5), 100_000).is_ok());
    }

    #[test]
    fn test_snapshot_dones_mismatch_publish_rejected() {
        let mut cache = HotStateCache::default_capacity();
        let anchor = make_test_anchor(100, 1);
        let mut frame = make_test_frame(anchor, 1_000_000, 1);

        // 人为使 snapshot.entries 与 dones 不一致
        frame.snapshot.entries.pop();
        let res = cache.publish(frame);
        assert!(res.is_err());
        assert!(res.unwrap_err().contains("sets must be identical"));
    }

    #[test]
    fn test_tx_hashes_mismatch_or_unordered_rejected() {
        let parent_anchor = make_test_anchor(100, 1);
        let parent_frame = make_test_frame(parent_anchor, 1_000_000, 1);

        let tx_hash1 = B256::from([1u8; 32]);
        let tx_hash2 = B256::from([2u8; 32]);

        // 测试哈希顺序颠倒
        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: make_test_anchor(101, 2).hash,
                parent_hash: parent_anchor.hash,
                timestamp: 123456,
            },
            tx_count: 2,
            canonical_tx_hashes: vec![tx_hash1, tx_hash2],
            traces: vec![
                TxTraceEntry {
                    tx_hash: Some(tx_hash2), // 错序！
                    post: BTreeMap::new(),
                    pre: None,
                    error: None,
                },
                TxTraceEntry {
                    tx_hash: Some(tx_hash1),
                    post: BTreeMap::new(),
                    pre: None,
                    error: None,
                },
            ],
            is_pool_logs_only: false,
        };

        let res = apply_canonical_diff(&parent_frame, &diff, None, 2_000_000);
        assert!(res.is_err());
        assert!(res
            .unwrap_err()
            .contains("trace tx_hash mismatch at index 0"));
    }

    #[test]
    fn test_duplicate_canonical_tx_hash_rejected() {
        let parent_anchor = make_test_anchor(100, 1);
        let parent_frame = make_test_frame(parent_anchor, 1_000_000, 1);
        let tx_hash = B256::from([1u8; 32]);

        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: make_test_anchor(101, 2).hash,
                parent_hash: parent_anchor.hash,
                timestamp: 123456,
            },
            tx_count: 2,
            canonical_tx_hashes: vec![tx_hash, tx_hash], // 重复 hash
            traces: vec![
                TxTraceEntry {
                    tx_hash: Some(tx_hash),
                    post: BTreeMap::new(),
                    pre: None,
                    error: None,
                },
                TxTraceEntry {
                    tx_hash: Some(tx_hash),
                    post: BTreeMap::new(),
                    pre: None,
                    error: None,
                },
            ],
            is_pool_logs_only: false,
        };

        let res = apply_canonical_diff(&parent_frame, &diff, None, 2_000_000);
        assert!(res.is_err());
        assert!(res.unwrap_err().contains("duplicate canonical tx hash"));
    }

    #[test]
    fn test_trace_error_rejected() {
        let parent_anchor = make_test_anchor(100, 1);
        let parent_frame = make_test_frame(parent_anchor, 1_000_000, 1);
        let tx_hash = B256::from([1u8; 32]);

        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: make_test_anchor(101, 2).hash,
                parent_hash: parent_anchor.hash,
                timestamp: 123456,
            },
            tx_count: 1,
            canonical_tx_hashes: vec![tx_hash],
            traces: vec![TxTraceEntry {
                tx_hash: Some(tx_hash),
                post: BTreeMap::new(),
                pre: None,
                error: Some("execution reverted: out of gas".to_string()),
            }],
            is_pool_logs_only: false,
        };

        let res = apply_canonical_diff(&parent_frame, &diff, None, 2_000_000);
        assert!(res.is_err());
        assert!(res.unwrap_err().contains("contains execution error"));
    }

    #[test]
    fn test_prestate_pinned_zero_storage_clear() {
        // 核心实证测试：根据 pinned-prestate.go diffMode 真实算法：
        // 清零的 storage slot 会在 post 中被省略，仅出现在 pre 中！
        // 验证系统能够正确将该 slot 置为 U256::ZERO，而不是错误沿用旧值！
        let parent_anchor = make_test_anchor(100, 1);
        let parent_frame = make_test_frame(parent_anchor, 1_000_000, 1);

        let target_addr = Address::from_str("0x1111111111111111111111111111111111111111").unwrap();
        let target_slot = U256::from(100);
        let tx_hash = B256::from([1u8; 32]);

        let mut pre_storage = BTreeMap::new();
        pre_storage.insert(target_slot, U256::from(8888)); // pre 中旧值非零

        let mut pre_accounts = BTreeMap::new();
        pre_accounts.insert(
            target_addr,
            AccountDiff {
                balance: Some(U256::from(1000)),
                nonce: Some(5),
                storage: pre_storage,
                ..Default::default()
            },
        );

        // post 中 storage 省略了 target_slot（新值为 0）
        let mut post_accounts = BTreeMap::new();
        post_accounts.insert(
            target_addr,
            AccountDiff {
                balance: Some(U256::from(2000)),
                nonce: Some(6),
                storage: BTreeMap::new(), // post 中无此 key！
                ..Default::default()
            },
        );

        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: make_test_anchor(101, 2).hash,
                parent_hash: parent_anchor.hash,
                timestamp: 123456,
            },
            tx_count: 1,
            canonical_tx_hashes: vec![tx_hash],
            traces: vec![TxTraceEntry {
                tx_hash: Some(tx_hash),
                post: post_accounts,
                pre: Some(pre_accounts),
                error: None,
            }],
            is_pool_logs_only: false,
        };

        let new_frame = apply_canonical_diff(&parent_frame, &diff, None, 2_000_000).unwrap();
        let slot_done = new_frame
            .dones
            .iter()
            .find(|d| {
                d.request.address == target_addr
                    && d.request.field == MissingField::Storage(target_slot)
            })
            .unwrap();

        match &slot_done.value {
            PrefetchValue::Storage { value } => {
                assert_eq!(
                    *value,
                    U256::ZERO,
                    "pinned tracer zero storage clear must yield U256::ZERO!"
                );
            }
            _ => panic!("expected storage value"),
        }
    }

    #[test]
    fn test_prestate_pinned_account_deletion_via_pre_only() {
        // 根据 pinned-prestate.go 268-270 行：
        // deleted account 会从 post 中剔除，仅在 pre 中存在！
        let parent_anchor = make_test_anchor(100, 1);
        let parent_frame = make_test_frame(parent_anchor, 1_000_000, 1);

        let target_addr = Address::from_str("0x1111111111111111111111111111111111111111").unwrap();
        let target_slot = U256::from(100);
        let tx_hash = B256::from([1u8; 32]);

        let mut pre_accounts = BTreeMap::new();
        pre_accounts.insert(
            target_addr,
            AccountDiff {
                balance: Some(U256::from(1000)),
                nonce: Some(5),
                ..Default::default()
            },
        );

        // post 中该账户完全不存在（被 SELFDESTRUCT 剔除）
        let post_accounts = BTreeMap::new();

        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: make_test_anchor(101, 2).hash,
                parent_hash: parent_anchor.hash,
                timestamp: 123456,
            },
            tx_count: 1,
            canonical_tx_hashes: vec![tx_hash],
            traces: vec![TxTraceEntry {
                tx_hash: Some(tx_hash),
                post: post_accounts,
                pre: Some(pre_accounts),
                error: None,
            }],
            is_pool_logs_only: false,
        };

        let new_frame = apply_canonical_diff(&parent_frame, &diff, None, 2_000_000).unwrap();
        let acc_done = new_frame
            .dones
            .iter()
            .find(|d| d.request.address == target_addr && d.request.field == MissingField::Account)
            .unwrap();
        assert_eq!(acc_done.value, PrefetchValue::AccountAbsent);

        // 原有 storage 亦必须被清零/不存在
        let slot_done = new_frame
            .dones
            .iter()
            .find(|d| {
                d.request.address == target_addr
                    && d.request.field == MissingField::Storage(target_slot)
            })
            .unwrap();
        assert_eq!(
            slot_done.value,
            PrefetchValue::Storage { value: U256::ZERO }
        );
    }

    #[test]
    fn test_tx_sequence_account_delete_and_recreate() {
        // 测试在同一块中：tx 0 SELFDESTRUCT 删除账户，tx 1 CREATE 重新创建该账户
        // 系统必须正确按顺序处理，最终状态为 Present，且不可沿用 tx 0 前的旧 storage！
        let parent_anchor = make_test_anchor(100, 1);
        let parent_frame = make_test_frame(parent_anchor, 1_000_000, 1);

        let target_addr = Address::from_str("0x1111111111111111111111111111111111111111").unwrap();
        let target_slot = U256::from(100);
        let tx1_hash = B256::from([1u8; 32]);
        let tx2_hash = B256::from([2u8; 32]);

        // tx 0: 删除
        let mut pre_tx0 = BTreeMap::new();
        pre_tx0.insert(
            target_addr,
            AccountDiff {
                balance: Some(U256::from(1000)),
                ..Default::default()
            },
        );
        let post_tx0 = BTreeMap::new();

        // tx 1: 重建，新余额 777，新 nonce 1，未写 target_slot
        let mut post_tx1 = BTreeMap::new();
        post_tx1.insert(
            target_addr,
            AccountDiff {
                balance: Some(U256::from(777)),
                nonce: Some(1),
                code: Some(Bytes::from(vec![0x60, 0x00])),
                storage: BTreeMap::new(),
                deleted: false,
                ..Default::default()
            },
        );

        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: make_test_anchor(101, 2).hash,
                parent_hash: parent_anchor.hash,
                timestamp: 123456,
            },
            tx_count: 2,
            canonical_tx_hashes: vec![tx1_hash, tx2_hash],
            traces: vec![
                TxTraceEntry {
                    tx_hash: Some(tx1_hash),
                    post: post_tx0,
                    pre: Some(pre_tx0),
                    error: None,
                },
                TxTraceEntry {
                    tx_hash: Some(tx2_hash),
                    post: post_tx1,
                    pre: None,
                    error: None,
                },
            ],
            is_pool_logs_only: false,
        };

        let new_frame = apply_canonical_diff(&parent_frame, &diff, None, 2_000_000).unwrap();
        let acc_done = new_frame
            .dones
            .iter()
            .find(|d| d.request.address == target_addr && d.request.field == MissingField::Account)
            .unwrap();

        match &acc_done.value {
            PrefetchValue::AccountPresent {
                balance,
                nonce,
                code_hash,
                ..
            } => {
                assert_eq!(*balance, U256::from(777));
                assert_eq!(*nonce, 1);
                assert_ne!(*code_hash, B256::ZERO, "code_hash must not be B256::ZERO");
            }
            _ => panic!("expected recreated AccountPresent"),
        }

        // target_slot 旧值 8888 必须已被清空（不沿用旧 storage）
        let slot_done = new_frame
            .dones
            .iter()
            .find(|d| {
                d.request.address == target_addr
                    && d.request.field == MissingField::Storage(target_slot)
            })
            .unwrap();
        assert_eq!(
            slot_done.value,
            PrefetchValue::Storage { value: U256::ZERO }
        );
    }

    #[test]
    fn test_system_refresh_anchor_mismatch_rejected() {
        let parent_anchor = make_test_anchor(100, 1);
        let parent_frame = make_test_frame(parent_anchor, 1_000_000, 1);
        let tx_hash = B256::from([1u8; 32]);

        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: make_test_anchor(101, 2).hash,
                parent_hash: parent_anchor.hash,
                timestamp: 123456,
            },
            tx_count: 1,
            canonical_tx_hashes: vec![tx_hash],
            traces: vec![TxTraceEntry {
                tx_hash: Some(tx_hash),
                post: BTreeMap::new(),
                pre: None,
                error: None,
            }],
            is_pool_logs_only: false,
        };

        // 错误的 target_anchor (number 999 而不是 101)
        let sys_refresh = SystemSlotRefresh {
            target_anchor: make_test_anchor(999, 9),
            storage_slots: vec![],
            accounts: vec![],
            runtime_chain_config: None,
        };

        let res = apply_canonical_diff(&parent_frame, &diff, Some(&sys_refresh), 2_000_000);
        assert!(res.is_err());
        assert!(res.unwrap_err().contains("target_anchor mismatch"));
    }

    #[test]
    fn test_chain_config_modified_without_refresh_rejected() {
        let parent_anchor = make_test_anchor(100, 1);
        let parent_frame = make_test_frame(parent_anchor, 1_000_000, 1);
        let tx_hash = B256::from([1u8; 32]);

        // 修改实际 ChainConfig byte slot at the pinned subspace-7 owner.
        let config_slot = match crate::chain_config_plan::length_request(parent_anchor).field {
            MissingField::Storage(slot) => slot,
            _ => unreachable!(),
        };
        let mut post = BTreeMap::new();
        let owner = crate::chain_config_plan::length_request(parent_anchor).address;
        let mut storage = BTreeMap::new();
        storage.insert(config_slot, U256::from(1));
        post.insert(
            owner,
            AccountDiff {
                storage,
                ..Default::default()
            },
        );

        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: make_test_anchor(101, 2).hash,
                parent_hash: parent_anchor.hash,
                timestamp: 123456,
            },
            tx_count: 1,
            canonical_tx_hashes: vec![tx_hash],
            traces: vec![TxTraceEntry {
                tx_hash: Some(tx_hash),
                post,
                pre: None,
                error: None,
            }],
            is_pool_logs_only: false,
        };

        // 未提供同锚 runtime_chain_config 刷新
        let res = apply_canonical_diff(&parent_frame, &diff, None, 2_000_000);
        assert!(res.is_err());
        assert!(res.unwrap_err().contains("ChainConfig blob slot"));
    }

    #[test]
    fn test_unchanged_known_nonempty_code_and_hash_survive_empty_diff() {
        let anchor = make_test_anchor(100, 1);
        let mut parent = make_test_frame(anchor, 1_000_000, 1);
        let code = vec![0x60, 0x01, 0x00];
        let code_hash = keccak256(&code);
        for done in &mut parent.dones {
            if done.request.field == MissingField::Account {
                done.value = PrefetchValue::AccountPresent {
                    balance: U256::from(1000),
                    nonce: 5,
                    code_hash,
                    code: Some(code.clone()),
                };
            }
        }
        parent.snapshot.entries = parent.dones.clone();
        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: make_test_anchor(101, 2).hash,
                parent_hash: anchor.hash,
                timestamp: 0,
            },
            tx_count: 0,
            canonical_tx_hashes: vec![],
            traces: vec![],
            is_pool_logs_only: false,
        };
        let next = apply_canonical_diff(&parent, &diff, None, 2_000_000).unwrap();
        let account = next
            .dones
            .iter()
            .find(|d| d.request.field == MissingField::Account)
            .unwrap();
        assert!(
            matches!(&account.value, PrefetchValue::AccountPresent { code_hash: got_hash, code: Some(got_code), .. } if *got_hash == code_hash && *got_code == code)
        );
    }

    #[test]
    fn test_refresh_without_code_preserves_known_code_identity() {
        let anchor = make_test_anchor(100, 1);
        let mut parent = make_test_frame(anchor, 1_000_000, 1);
        let code = vec![0x60, 0x01, 0x00];
        let code_hash = keccak256(&code);
        let account_done = parent
            .dones
            .iter_mut()
            .find(|d| d.request.field == MissingField::Account)
            .unwrap();
        let address = account_done.request.address;
        account_done.value = PrefetchValue::AccountPresent {
            balance: U256::from(1000),
            nonce: 5,
            code_hash,
            code: Some(code.clone()),
        };
        parent.snapshot.entries = parent.dones.clone();
        let next_anchor = make_test_anchor(101, 2);
        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: next_anchor.hash,
                parent_hash: anchor.hash,
                timestamp: 0,
            },
            tx_count: 0,
            canonical_tx_hashes: vec![],
            traces: vec![],
            is_pool_logs_only: false,
        };
        let refresh = SystemSlotRefresh {
            target_anchor: next_anchor,
            storage_slots: vec![],
            accounts: vec![(address, U256::from(1001), 6, None)],
            runtime_chain_config: None,
        };
        let next = apply_canonical_diff(&parent, &diff, Some(&refresh), 2_000_000).unwrap();
        let account = next
            .dones
            .iter()
            .find(|d| d.request.field == MissingField::Account)
            .unwrap();
        assert!(
            matches!(&account.value, PrefetchValue::AccountPresent { code_hash: got_hash, code: Some(got_code), .. } if *got_hash == code_hash && *got_code == code)
        );
    }

    #[test]
    fn test_diff_apply_missing_read_remains_missing() {
        let parent_anchor = make_test_anchor(100, 1);
        let parent_frame = make_test_frame(parent_anchor, 1_000_000, 1);
        let next_anchor = make_test_anchor(101, 2);
        let other_addr = Address::from_str("0x2222222222222222222222222222222222222222").unwrap();
        let tx_hash = B256::from([1u8; 32]);

        let mut post_map = BTreeMap::new();
        let mut storage = BTreeMap::new();
        storage.insert(U256::from(999), U256::from(42));
        post_map.insert(
            other_addr,
            AccountDiff {
                storage,
                ..Default::default()
            },
        );

        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: next_anchor.hash,
                parent_hash: parent_anchor.hash,
                timestamp: 123456,
            },
            tx_count: 1,
            canonical_tx_hashes: vec![tx_hash],
            traces: vec![TxTraceEntry {
                tx_hash: Some(tx_hash),
                post: post_map,
                pre: None,
                error: None,
            }],
            is_pool_logs_only: false,
        };

        let new_frame = apply_canonical_diff(&parent_frame, &diff, None, 2_000_000).unwrap();
        // 未跟踪的 slot 555 绝不会凭空出现
        let fake_read = new_frame.dones.iter().find(|d| {
            d.request.address == parent_frame.dones[0].request.address
                && d.request.field == MissingField::Storage(U256::from(555))
        });
        assert!(
            fake_read.is_none(),
            "untracked slot must remain missing; no fake zeroes allowed"
        );
    }

    #[test]
    fn test_known_storage_without_account_does_not_become_absent() {
        let parent_anchor = make_test_anchor(100, 1);
        let mut parent = make_test_frame(parent_anchor, 1_000_000, 1);
        let address = parent.dones[0].request.address;
        let slot = match parent
            .dones
            .iter()
            .find(|d| {
                d.request.address == address && matches!(d.request.field, MissingField::Storage(_))
            })
            .unwrap()
            .request
            .field
        {
            MissingField::Storage(slot) => slot,
            _ => unreachable!(),
        };
        parent.dones.retain(|d| {
            !(d.request.address == address && d.request.field == MissingField::Account)
        });
        parent.snapshot.entries = parent.dones.clone();
        let next_anchor = make_test_anchor(101, 2);
        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: next_anchor.hash,
                parent_hash: parent_anchor.hash,
                timestamp: 0,
            },
            tx_count: 0,
            canonical_tx_hashes: vec![],
            traces: vec![],
            is_pool_logs_only: false,
        };
        let next = apply_canonical_diff(&parent, &diff, None, 2_000_000).unwrap();
        let storage = next
            .dones
            .iter()
            .find(|d| {
                d.request.address == address && d.request.field == MissingField::Storage(slot)
            })
            .unwrap();
        assert_eq!(
            storage.value,
            PrefetchValue::Storage {
                value: U256::from(8888)
            }
        );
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
            canonical_tx_hashes: vec![],
            traces: vec![],
            is_pool_logs_only: true,
        };

        let res = apply_canonical_diff(&parent_frame, &diff, None, 2_000_000);
        assert!(res.is_err());
        assert!(res
            .unwrap_err()
            .contains("pool logs only cannot close whole-account read set"));
    }

    #[test]
    fn test_diff_apply_chain_discontinuity_rejected() {
        let parent_anchor = make_test_anchor(100, 1);
        let parent_frame = make_test_frame(parent_anchor, 1_000_000, 1);

        let diff = BlockDiffEvidence {
            head: CanonicalBlockHeader {
                number: 101,
                hash: make_test_anchor(101, 2).hash,
                parent_hash: make_test_anchor(99, 9).hash,
                timestamp: 123456,
            },
            tx_count: 0,
            canonical_tx_hashes: vec![],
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
            "canonical_tx_hashes": ["0xb8826916967b7e014a7d4d1f7dbe79da2fc740f991d17ef902ccd592f8f5cdb4"],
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
        assert_eq!(evidence.canonical_tx_hashes.len(), 1);
        assert_eq!(evidence.traces.len(), 1);
        let mut trace_only = val.clone();
        trace_only
            .as_object_mut()
            .unwrap()
            .remove("canonical_tx_hashes");
        assert!(parse_diff_evidence_from_probe_json(&trace_only)
            .unwrap_err()
            .contains("missing independent canonical_tx_hashes"));
        let addr = Address::from_str("0x0000f90827f1c53a10cb7a02335b175320002935").unwrap();
        let diff = evidence.traces[0].post.get(&addr).unwrap();
        assert_eq!(diff.storage.len(), 1);
    }
}
