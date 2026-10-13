# NAVI 唯一单日清算者只读采集报告 (2026-10-12)

- **任务状态**: [DONE] NAVI 2026-10-12 Top 5 清算者只读采集阶段完成；单 worker/nice 10(实测19)/RLIMIT_AS 3GiB(3221225472)。
- **运行环境与进程**: U26D 宿主机 PID=2784700，退出码 0，当前无残留守护进程。
- **账本与预算门禁**: 严格继承全局 600 账本，前置强校验历史 1..9 成对一致；本次短单新增 6 calls (seq 10..15)，累计 15 calls，全局剩余 585 calls。
- **端点与频率门禁**: 官方 `graphql.mainnet.sui.io/graphql`，单次上限 8MiB，请求间隔严格保持 >= 10.0s (跨重启由前置 reserve UTC 戳保障)，零 4xx/429。
- **目标清算者集**: 从 2026-10-12 真实 cached raw 交易按发生频次提取 Top 5 Senders，未编造地址。
- **采集与分页覆盖**:
  1. `0xa635...5045`: fetched=44, within-day=44, explicitFailed=3, liquidationFailed=3, missingCommand=0, 完整覆盖=true
  2. `0xb0c4...59b6`: fetched=5, within-day=5, explicitFailed=3, liquidationFailed=2, missingCommand=0, 完整覆盖=true
  3. `0xbc6a...fa58`: fetched=3, within-day=3, explicitFailed=2, liquidationFailed=0, missingCommand=0, 完整覆盖=true
  4. `0xbb5c...0b81`: fetched=2, within-day=2, explicitFailed=1, liquidationFailed=0, missingCommand=0, 完整覆盖=true
  5. `0xb813...1ca1`: fetched=2, within-day=2, explicitFailed=1, liquidationFailed=0, missingCommand=0, 完整覆盖=true
- **全量失败证据 (共 10 笔 explicit FAILURE/FAILED)**:
  - `0xa635...`:
    * `7eUXnRaSNwy4f8oBff8AzZao3nREjDFbitfxDRSorpnE` (FAILURE, 2026-10-12T06:55:09Z, NAVI liquidation_v2, 命中清算)
    * `EvqTW12aeZ6BoGXcn7xwV4JMZmekJzxQStWS9rHqcXqC` (FAILURE, 2026-10-12T07:01:07Z, NAVI liquidation_v2, 命中清算)
    * `2i4sRhUAZSGhcasceMYdv2DwHhYu9SSvtCz337J1BCwu` (FAILURE, 2026-10-12T21:45:58Z, NAVI liquidation_v2, 命中清算)
  - `0xb0c4...`:
    * `5Adn1BYXWYrhNYHfSXnaw1BkbFPQPDmEx6iA6gNDCAEP` (FAILURE, 2026-10-12T21:45:57Z, NAVI liquidation_v2, 命中清算)
    * `DWVsMqfxdm9HX2wjRZnJWe6cKSmEgGQ7ST8cMrhUMsCE` (FAILURE, 2026-10-12T23:01:44Z, Pyth/Oracle/Swap, 非清算调用)
    * `9LCe5PofdJeGfk2eGQrowNdiMHimX3eCbvP8dvhqNarF` (FAILURE, 2026-10-12T23:02:18Z, NAVI liquidation_v2, 命中清算)
  - `0xbc6a...`:
    * `ByrWhrHXwp49vHtCthgRFC5JyNH52JhF5Cb3W4gRtCfN` (FAILURE, 2026-10-12T05:51:55Z, Pyth/Oracle/Swap, 非清算调用)
    * `8ivnqC6bsSPCCuyYWs98YzpE5AP4tuQmH2pE6ycDP3vK` (FAILURE, 2026-10-12T06:59:03Z, Pyth/Oracle/Swap, 非清算调用)
  - `0xbb5c...`:
    * `G7tPwCryhSem5UaunXZr4nf71DiDKVGSMsjNuwBZHuPo` (FAILURE, 2026-10-12T06:59:03Z, Pyth/Oracle/Swap, 非清算调用)
  - `0xb813...`:
    * `89enaWETskEvHQzhGrsJepBqHpqE6BjrjdRFc5My8bH8` (FAILURE, 2026-10-12T05:51:55Z, Pyth/Oracle/Swap, 非清算调用)
- **指标与客观未知项声明**:
  - Top 5 Senders 清算失败笔数确证为 5 笔；非清算失败 5 笔；缺失指令 0 笔；单日分页覆盖全部达成 (all=True)。
  - 全网失败 PTB 总数保持 UNKNOWN (非全网无界扫描)。
  - HF 历史健康因子破 1 至清算延迟保持 UNKNOWN (主网 GraphQL 公开端点无借贷头寸历史时序快照及事件内 HF 字段)。
- **交付物落盘**: `ops/c2/nevm/NAVI_DAY_CAPTURE/` 下 `capture.py`, `numbers.json`, `RUN_OUTPUT`, `REPORT.md`。
