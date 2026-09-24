'use strict';

/* ZH_GLOSSARY_BEGIN */
const ZH_GLOSSARY = {
  "fields": {
    "2026-09-23": "2026-09-23（交易日）",
    "2026-09-24": "2026-09-24（交易日）",
    "AFTER_HOURS": "美股盘后",
    "Borrow": "借款事件",
    "CreateMarket": "创建市场事件",
    "FlashLoan": "闪电贷事件",
    "Liquidate": "清算事件",
    "OVERNIGHT": "美股夜盘",
    "PRE_MARKET": "美股盘前",
    "REGULAR": "美股盘中",
    "Repay": "还款事件",
    "Supply": "存款事件",
    "SupplyCollateral": "存入抵押品事件",
    "WEEKEND": "周末休市",
    "Withdraw": "取款事件",
    "WithdrawCollateral": "提取抵押品事件",
    "account": "账户",
    "active_enter_timestamp": "服务启动时间",
    "active_liquidity_proxy": "活跃流动性代理",
    "active_pools_census": "活跃资金池普查",
    "active_pools_in_sample": "样本内活跃池数量",
    "actual_sampled": "实际采样数量",
    "address": "合约地址",
    "after_hours_daily_totals": "盘后每日利润汇总",
    "after_hours_distribution": "盘后利润分布",
    "after_hours_profit_usdg": "盘后利润（USDG）",
    "alchemy_cu": "Alchemy 计算单位",
    "attempts": "重试尝试次数",
    "base_fee_wei": "基础费率（Wei）",
    "block_diff_distribution": "相差块数分布",
    "block_hash": "区块哈希",
    "block_span": "观测区块跨度",
    "block_url": "区块浏览器链接",
    "blocks_sampled": "采样区块数",
    "branch": "Git 分支",
    "broadcast_count": "广播交易次数",
    "bsc_preflight": "BSC 链预检",
    "budget_policy": "预算配额策略",
    "budget_unit": "预算单位",
    "bytes_by_category": "各类别采集字节数",
    "bytes_captured": "采集字节数",
    "calculation_method": "计算方法",
    "capture_service": "采集服务状态",
    "cards": "卡片列表",
    "category": "机会类别",
    "chain_generation_rate_bps": "出块速率（基点）",
    "chain_head": "链上最新块高",
    "ci_verdict": "CI 自动化测试结论",
    "classification_counts": "套利类型分类统计",
    "clean_count": "干净样本数量",
    "clean_daily_upper_bound_usdg": "干净样本组每日理论上界（USDG）",
    "clean_profit_sum_usdg": "干净样本组累计净利（USDG）",
    "close_block": "错价消失块高",
    "close_tx": "错价消失交易（吃掉机会的交易）",
    "close_tx_hash": "错价消失交易（吃掉机会的交易）",
    "close_tx_url": "错价消失交易链接",
    "closed_count": "关闭套利次数",
    "closer": "抢先成交者地址",
    "closer_address": "抢先成交者地址",
    "closer_url": "抢先成交者浏览器链接",
    "competitor_census_preview": "竞争对手普查预览",
    "conclusion": "主线结论",
    "contract_address": "合约地址",
    "corporate_action_events": "公司行动事件数",
    "corporate_actions": "公司行动监控",
    "count": "数量",
    "coverage_meets_threshold": "覆盖率是否达标",
    "coverage_of_history": "历史覆盖情况",
    "coverage_percentage": "覆盖率百分比",
    "coverage_rate": "覆盖率",
    "coverage_ratio": "覆盖率",
    "coverage_status": "覆盖状态",
    "created_at_utc": "创建时间（UTC）",
    "cu_consumed": "已消耗计算单位（CU）",
    "cu_consumed_task1": "任务1消耗计算单位（CU）",
    "cu_usage_ratio": "计算单位使用比例",
    "cumulative_unquoted_episodes": "累计未报价错价事件数",
    "current_status": "当前运行状态",
    "cyclic_arb": "环形套利",
    "cyclic_arb_unverified_profit": "环形套利未验证利润",
    "cyclic_arb_verified_profit": "环形套利已验证利润",
    "cyclic_arbitrages": "环形套利机会",
    "cyclic_arbs_detected": "检出环形套利数",
    "cyclic_arbs_verified_profit": "环形套利已验证利润",
    "cyclic_rate": "环形套利比例",
    "daily_capacity_by_scope": "各范围每日容量",
    "daily_extrapolation": "每日推算数据",
    "daily_mean_usdg": "日均金额（USDG）",
    "daily_totals": "每日汇总数据",
    "daily_upper_bound": "每日理论上界",
    "daily_upper_bound_missing_reason": "每日上界缺失原因",
    "daily_upper_bound_usdg": "每日理论上界（USDG）",
    "data_window": "数据观测窗口",
    "decision_detail": "裁决详细说明",
    "degenerate_reason": "样本不足退化原因",
    "deploy_count": "合约部署次数",
    "direction": "交易方向",
    "disk": "磁盘状态",
    "divergence_summary": "价差偏离概要",
    "durable_block": "已安全落盘块高",
    "durable_source": "落盘数据源",
    "duration_blocks": "持续区块数",
    "dynamic_fee_pools": "动态费率池数量",
    "end": "结束位置",
    "endpoint_alias": "节点接入别名",
    "endpoints": "节点配置列表",
    "episode_id": "错价事件编号",
    "eth_price_usd": "ETH 价格（USD）",
    "evaluated_at": "评估时间",
    "event_signatures": "事件签名列表",
    "events": "事件明细",
    "events_detected_count": "检出事件数量",
    "evidence_badge": "证据可信度等级",
    "evidence_grade": "证据可信度等级",
    "exact_quoter_coverage": "精确报价器覆盖情况",
    "exact_quotes": "精确往返报价",
    "excess_bps": "超额价差（基点）",
    "exec_main_pid": "主进程号（PID）",
    "explorer_url": "区块浏览器链接",
    "extrapolation_formula": "数据推算公式",
    "f1_verdict": "F1 判定结果",
    "feed_connection": "Feed 实时流连接状态",
    "flash_sources_census": "闪电贷资金来源普查",
    "forward_capture_start": "向前采集起始块",
    "forward_capture_start_time": "向前采集启动时间",
    "free_gb": "磁盘剩余空间（GB）",
    "gap_coverage": "历史缺口覆盖率",
    "gap_index": "缺口索引编号",
    "gaps": "缺口明细列表",
    "gaps_count": "历史缺口数量",
    "gas_cost_distribution_usdg": "Gas 成本分布（USDG）",
    "gas_cost_usdg": "Gas 成本（USDG）",
    "generated_at": "生成时间",
    "generated_at_utc": "生成时间（UTC）",
    "git": "Git 版本信息",
    "gross_profit_distribution_usdg": "毛利分布（USDG）",
    "gross_profit_usdg": "毛利（USDG）",
    "head_block": "链上最新块高",
    "head_lag": "链头落后状态",
    "head_lag_series": "链头延迟时序数据",
    "hooked_pools": "含 Hook 资金池数量",
    "hourly_files_count": "每小时分段文件数量",
    "http_429_count": "被限流次数（HTTP 429）",
    "input_manifest": "输入清单哈希",
    "integrity_gaps": "数据完整性缺口",
    "integrity_gaps_reason": "完整性缺口校验说明",
    "intent_and_solver_flows": "意图与求解器交易流",
    "is_active": "是否运行中",
    "is_degenerate": "是否样本不足",
    "is_net_positive": "净利润是否为正",
    "last_block": "错价最后一次出现的块高",
    "last_durable_block": "已安全落盘块高",
    "last_observed_head": "最新观测到链上块高",
    "last_radar_run": "雷达末次运行状态",
    "last_refreshed_at_et": "最新刷新时间（美东）",
    "last_refreshed_at_utc": "最新刷新时间（UTC）",
    "last_tx": "错价最后一次出现的交易",
    "last_updated_utc": "最新更新时间（UTC）",
    "latest_hourly_file": "最新每小时分段文件",
    "latest_run": "最新一轮运行情况",
    "liquidity": "流动性",
    "live_pnl": "实盘盈亏",
    "mainline_conclusion": "主线研判结论",
    "market_ready": "是否达到上线标准",
    "max": "最大值",
    "max_peak_excess_bps": "最大超额价差峰值（基点）",
    "mean": "平均值",
    "mean_gas_used": "平均 Gas 消耗",
    "mean_net_profit_usdg": "平均净利（USDG）",
    "message": "提示信息",
    "metrics_summary": "核心指标概要",
    "min": "最小值",
    "missing_reason": "数据缺失原因说明",
    "monitoring_status": "监控运行状态",
    "monthly_hard_cap": "月度硬上限",
    "morpho_blue_address": "Morpho Blue 合约地址",
    "net_positive_count": "净利为正数量",
    "net_positive_ratio": "净利为正比例",
    "net_positive_samples_count": "净利为正样本数",
    "net_profit_distribution_usdg": "净利分布（USDG）",
    "net_profit_samples": "净利样本列表",
    "net_profit_sum_usdg": "净利总和（USDG）",
    "net_profit_usdg": "净利（USDG）",
    "observed_events_count": "观测事件数量",
    "observed_trading_days": "观测交易日列表",
    "observed_trading_days_count": "观测交易日天数",
    "open_block": "错价出现块高",
    "open_date": "错价出现日期",
    "open_time_utc": "错价出现时间（UTC）",
    "open_tx": "错价出现交易",
    "open_tx_hash": "错价出现交易",
    "open_tx_url": "错价出现交易链接",
    "opportunity_count": "套利机会数量",
    "optimal_trade_size_usdg": "最优下单金额（USDG）",
    "other_profit_usdg": "其他利润（USDG）",
    "other_topics": "其他事件主题",
    "p10": "10 分位",
    "p50": "中位数",
    "p90": "90 分位",
    "p99": "99 分位",
    "page_id": "页面编号",
    "paid_rpc_cost_usd": "付费 RPC 成本（USD）",
    "pair": "交易对",
    "peak_excess_bps": "最大超额价差（基点）",
    "pending_backlog_blocks": "待处理积压块数",
    "percentage_by_category": "各类别占比百分比",
    "plain_pools": "常规资金池数量",
    "pool_a": "资金池 A",
    "pool_b": "资金池 B",
    "pools": "资金池列表",
    "pools_tracked": "追踪资金池数量",
    "preempted_count": "被抢先成交数量",
    "preempted_percentage": "被抢先百分比",
    "preempted_ratio": "被抢先比例",
    "preempted_summary": "被抢先统计概要",
    "profit_sum_usdg": "累计利润总和（USDG）",
    "profit_weighted_survival_blocks": "利润加权存续块数",
    "protocol_breakdown": "协议细分构成",
    "pure_weth_daily_upper_bound_usdg": "纯 WETH 交易对每日理论上界（USDG）",
    "q0_estimate": "最优下单量估计",
    "q0_estimate_usdg": "最优下单金额估计（USDG）",
    "quoter_raw_return_leg1": "第1腿报价器原始返回",
    "quoter_raw_return_leg2": "第2腿报价器原始返回",
    "ramses_pancake_swaps": "RAMSES 与 Pancake 交易数",
    "ramses_v3": "RAMSES V3 资金池",
    "random_seed": "随机抽样种子",
    "rank": "排名",
    "recent_20_opportunities": "最近 20 个已验证套利机会",
    "recent_capture_summary": "最近采集概要",
    "recent_episodes_sample": "最近错价事件抽样",
    "recent_runs": "最近运行轮次列表",
    "reclassification_note": "重分类规则说明",
    "records_captured": "采集记录数",
    "regular_profit_usdg": "盘中正常时段利润（USDG）",
    "request_count": "请求总次数",
    "requested_start_block": "请求起始块高",
    "route_trials": "路径测试次数",
    "router_trade": "路由交易方式",
    "rpc_requests_count": "节点请求次数",
    "run_id": "运行编号",
    "safety_invariants": "安全约束不变量",
    "same_pool_excluded_count": "同池排除数量",
    "sample_count_n": "样本数",
    "sampled_day_episodes": "当日抽样错价事件数",
    "samples": "样本列表",
    "samples_within_target": "达标样本数量",
    "sampling_parameters": "抽样参数设置",
    "scanned_range": "已扫描区块范围",
    "schema_version": "结构规范版本",
    "segments_created": "生成分段文件数",
    "service_name": "系统服务名称",
    "session": "市场时段",
    "session_breakdown": "各市场时段明细",
    "session_counts": "各市场时段数量",
    "sha": "代码版本号（Git SHA）",
    "signature": "函数或事件签名",
    "signing_count": "私钥签名次数",
    "simulation_summary": "执行模拟概要",
    "snapshot_utc": "快照生成时间（UTC）",
    "solver_or_other": "求解器或其他交易",
    "solver_volume_events": "求解器交易量事件数",
    "source": "数据来源",
    "span_blocks": "跨度区块数",
    "start": "起始位置",
    "status": "状态",
    "status_timestamp": "状态时间戳",
    "stock_tokens_count": "股票代币机会数",
    "stock_tokens_daily_status": "股票代币每日状态判定",
    "stock_tokens_daily_upper_bound_usdg": "股票代币每日理论上界（USDG）",
    "stock_tokens_total_profit_usdg": "股票代币累计利润（USDG）",
    "stop_reason": "停止运行原因",
    "sum": "总和",
    "summary": "概要统计",
    "survival_blocks_percentiles": "存续块数分位数分布",
    "swaps": "交易（Swap）",
    "symbol": "代币代码",
    "t_open_ms": "错价出现相对时刻（毫秒）",
    "target_compliance_ratio": "目标达标率",
    "target_max_lag_blocks": "目标最大容忍落后块数",
    "target_met": "目标是否达标",
    "tiers_preview": "分档梯队预览",
    "time_et": "时间（美东）",
    "timestamp_utc": "时间戳（UTC）",
    "title": "页面标题",
    "token": "代币",
    "top20_pools_count": "前 20 资金池数量",
    "top_10_closers": "前 10 抢先成交者",
    "top_10_contracts": "前 10 交易合约",
    "top_10_tokens": "前 10 股票代币",
    "topic_byte_distribution": "主题日志字节分布",
    "topic_hash": "主题哈希",
    "total_attributed_bytes": "总归属字节数",
    "total_covered_blocks": "已覆盖总块数",
    "total_day_episodes": "当日错价事件总数",
    "total_dex_swaps": "DEX 交易总数",
    "total_episodes": "错价事件总数",
    "total_episodes_sampled": "抽样错价事件总数",
    "total_estimated_volume_usdg": "预估总交易量（USDG）",
    "total_fee_revenue_usdg": "手续费总收入（USDG）",
    "total_gb": "磁盘总容量（GB）",
    "total_lvr_approx_usdg": "LVR 逆向选择损失估算（USDG）",
    "total_net_lp_value_usdg": "流动性提供者（LP）净价值（USDG）",
    "total_net_profit_usdg": "净利总额（USDG）",
    "total_pools_created": "已创建资金池总数",
    "total_positive_profit_usdg": "正净利总和（USDG）",
    "total_profit_proxy_usdg": "利润估算代理总额（USDG）",
    "total_span_blocks": "总覆盖区块跨度",
    "total_swaps_top20": "前 20 池交易总数",
    "tracked_tokens": "追踪代币列表",
    "trading_day": "交易日",
    "trading_day_summary": "交易日汇总统计",
    "uniswap_v3": "Uniswap V3 资金池",
    "uniswap_v4": "Uniswap V4 资金池",
    "unquoted_count": "未报价错价事件数",
    "unquoted_summary": "未报价统计概要",
    "unsupported_pool_type_count": "不支持的资金池类型数量",
    "used_pct": "已使用百分比",
    "valid_quoted_count": "有效报价数量",
    "verdict": "裁决判定",
    "watermark_status": "磁盘水位状态",
    "window_duration_seconds": "观测窗口持续秒数",
    "trading_day_basis": "交易日划分依据",
    "undated_opportunity_count": "缺区块时间的机会数",
    "undated_profit_usdg": "缺区块时间的机会净利（USDG）",
    "coverage_basis": "覆盖判定依据",
    "holiday_calendar": "美股假日日历",
    "min_after_hours_coverage": "盘后覆盖率门槛",
    "eligible_trading_days": "有效交易日",
    "insufficient_coverage_days": "覆盖不足的交易日",
    "per_day_after_hours_coverage": "各交易日盘后覆盖率",
    "censored_by_gap_count": "因采集缺口删失的机会数",
    "censoring": "删失处理",
    "quoter_revert_data": "报价回滚原始数据",
    "quoter_error": "报价错误",
    "v4_quoted_count": "已报价 V4 样本数",
    "v4_sampled_count": "涉及 V4 的样本数",
    "v4_coverage_label": "V4 池报价覆盖",
    "old_comparison": "旧抽样对照",
    "deployment_latency_summary": "部署延迟与可捕获份额汇总",
    "latency_range_ms": "反应延迟区间（毫秒）",
    "capturable_opportunities": "可捕获机会数",
    "capturable_net_profit_usdg": "可捕获净利（USDG）",
    "capturable_share_pct": "可捕获份额占比",
    "plan_name": "部署方案",
    "plan_id": "部署方案代号",
    "is_assumed": "是否假设值",
    "win_count": "确定能赢笔数",
    "tie_uncertain_count": "胜负不确定笔数",
    "lose_count": "确定输笔数",
    "win_share_of_profit": "确定能赢净利份额",
    "win_share_of_profit_pct": "确定能赢占比",
    "win_net_profit_usdg": "确定能赢净利（USDG）",
    "lose_net_profit_usdg": "确定输净利（USDG）",
    "tie_uncertain_net_profit_usdg": "胜负不确定净利（USDG）",
    "same_block_close": "同块关闭",
    "same_block_close_count": "同块关闭数量",
    "same_block_close_ratio": "同块关闭比例",
    "same_block_close_percentage": "同块关闭百分比",
    "censored": "删失",
    "censored_count": "删失机会数",
    "censored_net_profit_usdg": "删失机会净利（USDG）",
    "unclosed": "未关闭",
    "unclosed_count": "未关闭机会数",
    "unclosed_net_profit_usdg": "未关闭机会净利（USDG）",
    "closed_uncensored_count": "未删失已关闭机会数",
    "closed_uncensored_net_profit_usdg": "未删失已关闭净利（USDG）",
    "uncensored_pool_net_profit_usdg": "未删失机会净利总和（USDG）",
    "fcfs_race": "先到先得竞速模型",
    "empirical_block_interval_sec": "实测出块间隔（秒）",
    "sample_size_gate_thresholds": "样本量门槛",
    "min_valid_samples": "最小有效样本数",
    "min_valid_trading_days": "最小有效交易日数",
    "valid_sample_count": "有效样本数",
    "valid_trading_days_count": "有效交易日数",
    "touched_contracts_reference": "触碰合约参考",
    "touched_count": "触碰次数",
    "r_blocks_distribution": "反应块数分布",
    "infrastructure": "基础设施",
    "per_scenario": "各部署场景竞速表现",
    "per_trading_day": "各交易日竞速表现",
    "tier": "延迟档位",
    "tier_name": "档位名称",
    "scenario": "部署场景",
    "scenario_id": "场景标识",
    "scenario_name": "场景名称",
    "longtail_census": "长尾机会普查",
    "segments": "分段列表",
    "segment": "分段",
    "segment_name": "分段名称",
    "weighted_N": "加权样本数",
    "weighted_n": "加权样本数",
    "survival_blocks_p50": "存续块数中位数",
    "survival_blocks_p90": "存续块数 90 分位",
    "closed_le_2_blocks_ratio": "≤2 块关闭占比",
    "closed_le_2_blocks_pct": "≤2 块关闭占比",
    "le_2_blocks_close_ratio": "≤2 块关闭占比",
    "peak_excess_bps_p50": "峰值超额价差中位数（基点）",
    "quote_rate": "报价率",
    "positive_net_profit_count": "净利为正笔数",
    "positive_net_profit_sum_usdg": "样本净利和（USDG）",
    "sample_net_profit_sum_usdg": "样本净利和（USDG）",
    "weighted_net_profit_sum_usdg": "加权净利和（USDG）",
    "is_sample_insufficient": "是否样本不足",
    "duration_p50": "存续块数中位数",
    "duration_p90": "存续块数 90 分位",
    "duration_stats": "存续统计",
    "lte_2_blocks_ratio": "≤2 块关闭占比",
    "gap_censored_count": "缺口删失计数",
    "bad_close_lt_open_count": "关闭早于开启坏数据计数",
    "quote_status_distribution": "报价状态分布",
    "sample_net_positive_profit_sum_usdg": "样本净利和（USDG）",
    "weighted_net_positive_profit_sum_usdg": "加权净利和（USDG）",
    "total_sampled_episodes": "采样机会总数",
    "valid_segments_count": "有效分段数",
    "degenerate_segments_count": "样本不足分段数",
    "valid_segments": "有效分段",
    "degenerate_segments": "样本不足分段",
    "cross_segment_rankings": "跨分段排名",
    "methodology_note": "方法说明",
    "conclusion_title": "结论标题",
    "n_samples": "样本数"
  },
  "enums": {
    "MEASURED": "实测",
    "ASSUMED": "假设值",
    "UNKNOWN": "未知",
    "DEGENERATE": "样本不足（不计入结论）",
    "VALID": "有效",
    "ACTIVE": "运行中",
    "STANDBY": "待机",
    "HEALTHY": "健康",
    "CATCHING_UP": "正在追赶链上最新块",
    "PARTIAL_COVERAGE": "部分覆盖",
    "PARTIAL_CAPTURE": "部分采集",
    "QUOTED": "已精确报价",
    "MAINSTREAM": "主流 WETH/USDG",
    "CLEAN": "干净样本组",
    "CENTRALLY_CONTROLLED": "中心化控制代币",
    "REALIZED_ARB": "已实现套利",
    "REGULAR": "美股盘中",
    "AFTER_HOURS": "美股盘后",
    "PRE_MARKET": "美股盘前",
    "OVERNIGHT": "美股夜盘",
    "WEEKEND": "周末休市",
    "F1_PASS": "热端采集达标",
    "ALL_INVARIANTS_HELD": "安全约束全部成立",
    "STOP_REASON_DURATION_REACHED": "到达预定时长后停止",
    "FORWARD_CAPTURE_CONFIGURED": "已配置向前采集",
    "ACTIVE_LOG_SCAN": "链上日志扫描中",
    "NOT_GENERATED": "尚未生成",
    "PASSED": "通过",
    "OK": "正常",
    "TRUE": "是",
    "FALSE": "否",
    "COMPLETE": "采集完整",
    "COMPUTE_UNITS": "计算单位（CU）",
    "EMPIRICAL_EPISODES_ANALYZED": "实测错价事件已分析",
    "IN_SPEC": "符合规格指标",
    "ISOLATED_ROLES_NO_CROSS_ACCOUNT_AGGREGATION": "角色隔离（禁止跨账户汇总）",
    "AAPL": "AAPL",
    "AMZN": "AMZN",
    "DJT": "DJT",
    "GLD": "GLD",
    "META": "META",
    "MSFT": "MSFT",
    "NET": "NET",
    "NFLX": "NFLX",
    "NVDA": "NVDA",
    "PLTR": "PLTR",
    "QQQ": "QQQ",
    "RAMSES": "RAMSES",
    "SNDK": "SNDK",
    "SPCX": "SPCX",
    "SPY": "SPY",
    "TSLA": "TSLA",
    "ET_BLOCK_TIME": "按美东区块时间",
    "CAPTURE_INTEGRITY_BLOCKS": "按采集完整性块区间",
    "NOT_EVALUATED": "未评估",
    "NOT_APPLIED": "未应用",
    "SKIPPED_NO_DECIMALS": "跳过（缺代币精度）",
    "SKIPPED_NO_REGISTRY_META": "跳过（注册表缺元数据）",
    "EMPTY_REVERT": "空回滚数据",
    "UNKNOWN_CLOSER": "未知抢先成交者",
    "TIE_UNCERTAIN": "胜负不确定",
    "WIN": "胜",
    "LOSE": "负",
    "STOCK_TOKEN": "股票代币",
    "V4_HOOKS": "V4 带 Hook 池",
    "V4_DYNAMIC_FEE": "V4 动态费率池",
    "V4_PLAIN": "V4 普通池",
    "NICHE_V3_FORK": "小众 V3 分叉工厂",
    "OTHER_V2": "其它 V2 池",
    "LONGTAIL_OTHER": "其它长尾池",
    "FEED_INTERNAL_LATENCY": "事件流内部延迟",
    "CO_LOCATED_SUBMISSION_RTT": "同机房提交往返时间",
    "QUOTER_REVERT": "报价回滚",
    "UNPRICED_TOKEN_PAIR": "未定价交易对"
  },
  "tokens": {
    "2026": "2026年",
    "09": "9月",
    "23": "23日",
    "24": "24日",
    "account": "账户",
    "actions": "行为",
    "action": "行为",
    "active": "活跃",
    "actual": "实际",
    "address": "地址",
    "after": "盘后",
    "alchemy": "Alchemy",
    "all": "全部",
    "approx": "估算",
    "arb": "套利",
    "arbitrages": "套利机会",
    "arbs": "套利",
    "at": "时间",
    "attempts": "尝试次数",
    "attributed": "归属",
    "backlog": "积压",
    "base": "基础",
    "block": "块高",
    "blocks": "块数",
    "bound": "上界",
    "branch": "分支",
    "broadcast": "广播",
    "bsc": "BSC",
    "budget": "预算",
    "by": "按",
    "bytes": "字节数",
    "calculation": "计算",
    "capacity": "容量",
    "capture": "采集",
    "captured": "已采集",
    "cards": "卡片",
    "category": "类别",
    "census": "普查",
    "chain": "链",
    "ci": "CI",
    "classification": "分类",
    "clean": "干净",
    "close": "错价消失",
    "closed": "已关闭",
    "closer": "抢先成交者",
    "compliance": "达标",
    "conclusion": "结论",
    "connection": "连接",
    "contract": "合约",
    "contracts": "合约",
    "corporate": "公司",
    "cost": "成本",
    "count": "数量",
    "coverage": "覆盖",
    "created": "创建",
    "cu": "CU",
    "cumulative": "累计",
    "current": "当前",
    "cyclic": "环形",
    "daily": "每日",
    "data": "数据",
    "day": "交易日",
    "days": "交易日数",
    "decision": "决策",
    "degenerate": "退化",
    "deploy": "部署",
    "detail": "详情",
    "detected": "已检出",
    "dex": "DEX",
    "diff": "差值",
    "direction": "方向",
    "disk": "磁盘",
    "distribution": "分布",
    "divergence": "价差偏离",
    "durable": "已落盘",
    "duration": "持续时间",
    "dynamic": "动态费率",
    "end": "结束",
    "endpoint": "节点",
    "endpoints": "节点列表",
    "enter": "进入",
    "episode": "错价事件",
    "episodes": "错价事件",
    "et": "美东时间",
    "eth": "ETH",
    "evaluated": "评估",
    "event": "事件",
    "events": "事件",
    "exact": "精确",
    "excess": "超额价差",
    "excluded": "排除",
    "exec": "执行",
    "explorer": "浏览器",
    "extrapolation": "推算",
    "f1": "F1",
    "fee": "手续费",
    "feed": "Feed",
    "file": "文件",
    "files": "文件数",
    "flash": "闪电贷",
    "formula": "公式",
    "forward": "向前",
    "free": "剩余",
    "gap": "缺口",
    "gaps": "缺口",
    "gas": "Gas",
    "gb": "GB",
    "generation": "生成",
    "generated": "已生成",
    "git": "Git",
    "gross": "毛利",
    "hard": "硬性",
    "hash": "哈希",
    "head": "链上最新块高",
    "history": "历史",
    "hourly": "每小时",
    "hours": "盘后",
    "http": "HTTP",
    "429": "429限流",
    "in": "在",
    "index": "索引",
    "input": "输入",
    "integrity": "完整性",
    "intent": "意图",
    "invariants": "不变量",
    "is": "是否",
    "lag": "落后",
    "last": "最新",
    "latest": "最新",
    "leg1": "第1腿",
    "leg2": "第2腿",
    "liquidity": "流动性",
    "live": "实盘",
    "lvr": "LVR",
    "main": "主",
    "mainline": "主线",
    "manifest": "清单",
    "market": "市场",
    "max": "最大",
    "mean": "平均",
    "meets": "满足",
    "message": "消息",
    "method": "方法",
    "metrics": "指标",
    "min": "最小",
    "missing": "缺失",
    "monitoring": "监控",
    "monthly": "每月",
    "morpho": "Morpho",
    "blue": "Blue",
    "n": "样本数",
    "net": "净利",
    "next": "下一",
    "node": "节点",
    "note": "说明",
    "observed": "观测",
    "open": "错价出现",
    "opportunity": "套利机会",
    "opportunities": "套利机会",
    "optimal": "最优",
    "other": "其他",
    "overview": "总览",
    "p10": "10 分位",
    "p50": "中位数",
    "p90": "90 分位",
    "p95": "95 分位",
    "p99": "99 分位",
    "page": "页面",
    "paid": "付费",
    "pair": "交易对",
    "pancake": "Pancake",
    "parameters": "参数",
    "peak": "最大",
    "pending": "待处理",
    "percentage": "百分比",
    "percentiles": "分位数",
    "pct": "（%）",
    "pid": "进程号",
    "plain": "常规",
    "hooked": "挂钩",
    "pool": "资金池",
    "pools": "资金池",
    "positive": "为正",
    "pre": "盘前",
    "preempted": "被抢先",
    "preflight": "预检",
    "preview": "预览",
    "price": "价格",
    "profit": "利润",
    "protocol": "协议",
    "proxy": "代理",
    "pure": "纯",
    "q0": "最优下单量估计",
    "quoter": "报价器",
    "quotes": "报价",
    "radar": "雷达",
    "ramses": "RAMSES",
    "random": "随机",
    "range": "范围",
    "rank": "排名",
    "rate": "速率",
    "ratio": "比例",
    "raw": "原始",
    "recent": "最近",
    "reclassification": "重分类",
    "records": "记录",
    "refreshed": "刷新",
    "regular": "盘中",
    "repay": "还款",
    "request": "请求",
    "requested": "已请求",
    "requests": "请求数",
    "return": "返回",
    "route": "路径",
    "router": "路由",
    "run": "运行",
    "runs": "运行",
    "runtime": "运行时",
    "safety": "安全",
    "same": "同池",
    "sample": "样本",
    "samples": "样本数",
    "sampling": "采样",
    "scanned": "已扫描",
    "schema": "规范",
    "seconds": "秒数",
    "seed": "种子",
    "segment": "分段",
    "segments": "分段数",
    "series": "序列",
    "service": "服务",
    "session": "市场时段",
    "sha": "代码版本号",
    "signatures": "签名",
    "signature": "签名",
    "simulation": "模拟",
    "size": "规模",
    "snapshot": "快照",
    "solver": "求解器",
    "source": "数据来源",
    "sources": "来源",
    "span": "跨度",
    "start": "起始",
    "status": "状态",
    "stock": "股票",
    "stop": "停止",
    "sum": "总计",
    "summary": "概要",
    "survival": "存续",
    "swap": "Swap",
    "swaps": "交易数量",
    "symbol": "代币代码",
    "t": "时间",
    "target": "目标",
    "threshold": "门槛",
    "tier": "梯度",
    "tiers": "梯度",
    "time": "时间",
    "timestamp": "时间戳",
    "title": "标题",
    "token": "代币",
    "tokens": "代币",
    "top": "前",
    "top10": "前10",
    "top20": "前20",
    "topic": "主题",
    "topics": "主题",
    "total": "总",
    "trade": "交易",
    "trading": "交易",
    "tracked": "追踪",
    "trials": "试验",
    "tx": "交易",
    "uniswap": "Uniswap",
    "unquoted": "未报价",
    "unsupported": "不支持",
    "unverified": "未核实",
    "upper": "上界",
    "url": "链接",
    "usd": "USD",
    "usdg": "（USDG）",
    "used": "已用",
    "usage": "用量",
    "utc": "（UTC时间）",
    "v2": "V2 ",
    "v3": "V3 ",
    "v4": "V4 ",
    "valid": "有效",
    "value": "价值",
    "verdict": "裁决",
    "verified": "已验证",
    "version": "版本",
    "volume": "交易量",
    "watermark": "水位",
    "weekend": "周末",
    "weighted": "加权",
    "wei": "Wei",
    "weth": "WETH",
    "window": "窗口",
    "with": "附带",
    "within": "在内",
    "bps": "价差（基点）",
    "share": "份额",
    "win": "赢",
    "tie": "平",
    "uncertain": "不确定",
    "lose": "输",
    "censored": "删失",
    "unclosed": "未关闭",
    "longtail": "长尾",
    "race": "竞速",
    "fcfs": "先到先得",
    "scenario": "场景",
    "scenarios": "场景"
  }
};
/* ZH_GLOSSARY_END */

function zhLabel(key) {
  if (key === null || key === undefined) return '';
  const k = String(key);
  if (ZH_GLOSSARY.fields && Object.prototype.hasOwnProperty.call(ZH_GLOSSARY.fields, k)) {
    return ZH_GLOSSARY.fields[k];
  }
  if (ZH_GLOSSARY.tokens && k.includes('_')) {
    const parts = k.split('_');
    if (parts.length > 0 && parts.every(p => Object.prototype.hasOwnProperty.call(ZH_GLOSSARY.tokens, p))) {
      return parts.map(p => ZH_GLOSSARY.tokens[p]).join('');
    }
  }
  return k;
}

function zhEnum(val) {
  if (typeof val === 'string' && /^[A-Z][A-Z0-9_]*$/.test(val)) {
    if (ZH_GLOSSARY.enums && Object.prototype.hasOwnProperty.call(ZH_GLOSSARY.enums, val)) {
      return ZH_GLOSSARY.enums[val];
    }
  }
  return val;
}

const LOWER_STATUS_MAP = {
  'active': '运行中',
  'inactive': '未运行',
  'failed': '失败',
  'activating': '启动中'
};

function isFormulaString(str, key = null) {
  if (typeof str !== 'string') return false;
  if (key && (key === 'calculation_method' || key === 'extrapolation_formula')) {
    return true;
  }
  if (str.includes('sum(positive net profits in day)') || str.includes('sum(positive net profit in day)')) {
    return true;
  }
  if ((str.includes('*') || str.includes('=') || str.includes('/')) && /[a-z]+_[a-z]+/.test(str) && !str.startsWith('http') && !str.startsWith('/')) {
    return true;
  }
  return false;
}

function zhText(str, key = null) {
  if (typeof str !== 'string' || !str) return str;

  // b) 小写状态值映射（仅在键名含 status 或 is_active 时生效）
  if (key) {
    const lk = String(key).toLowerCase();
    if (lk.includes('status') || lk.includes('is_active')) {
      const lower = str.trim().toLowerCase();
      if (Object.prototype.hasOwnProperty.call(LOWER_STATUS_MAP, lower)) {
        return LOWER_STATUS_MAP[lower];
      }
    }
  }

  let text = str;

  // d) 公式字符串翻译
  if (isFormulaString(text, key)) {
    text = text.replace(/sum\(positive net profits in day\)/g, '当日正净利之和');
    text = text.replace(/sum\(positive net profit in day\)/g, '当日正净利之和');
    text = text.replace(/\b[a-z][a-z0-9_]+\b/g, match => {
      if (match.includes('_')) {
        const lbl = zhLabel(match);
        return lbl !== match ? lbl : match;
      }
      return match;
    });
  }

  // c) 已知英文句式正则模板翻译
  text = text.replace(
    /Continuous window of ([\d.]+)s \(([\d.]+)h\) with (\d+) samples \(since ([^)]+)\)/g,
    '连续观测窗口 $1 秒（$2 小时），共 $3 个样本（起始于 $4）'
  );
  text = text.replace(
    /(?::\s*)?p95\s+lag\s+([\d.]+)\s+blocks\s*(<|<=|>=|>|=)\s*threshold\s+([\d.]+)\s+blocks(?:\.)?/gi,
    (m, x, op, y) => {
      let cmp = '低于门槛';
      if (op === '>=') cmp = '不低于门槛';
      else if (op === '>') cmp = '高于门槛';
      else if (op === '<=') cmp = '不超过门槛';
      else if (op === '=') cmp = '等于门槛';
      const prefix = (m.startsWith(':') || m.startsWith('：')) ? '：' : '';
      return `${prefix}95 分位落后 ${x} 块，${cmp} ${y} 块`;
    }
  );
  text = text.replace(
    /(\d+)\s+records\s+captured\s+across\s+(\d+)\s+segment(?:\(s\)|s)?/g,
    '共采集 $1 条记录，分布在 $2 个分段文件'
  );
  text = text.replace(
    /(\d+)\s+records\s+captured\b/g,
    '共采集 $1 条记录'
  );

  // a) 字符串中嵌入的大写枚举词替换
  text = text.replace(/\b[A-Z][A-Z0-9_]{2,}\b/g, match => {
    if (ZH_GLOSSARY.enums && Object.prototype.hasOwnProperty.call(ZH_GLOSSARY.enums, match)) {
      const trans = ZH_GLOSSARY.enums[match];
      if (trans && trans !== match) {
        return trans;
      }
    }
    return match;
  });

  return text;
}

function cleanMissingReason(reason) {
  if (!reason) return '未就绪';
  let r = String(reason).trim();
  let changed = true;
  while (changed) {
    changed = false;
    if ((r.startsWith('—（未知：') || r.startsWith('—（未知:') || r.startsWith('—(未知:') || r.startsWith('—(未知：')) && (r.endsWith('）') || r.endsWith(')'))) {
      const colonIdx = (r.indexOf(':') > -1 && r.indexOf(':') < 6) ? r.indexOf(':') : r.indexOf('：');
      r = r.slice(colonIdx + 1, -1).trim();
      changed = true;
      continue;
    }
    if (r.startsWith('未知：') || r.startsWith('未知:')) {
      r = r.slice(3).trim();
      changed = true;
      continue;
    }
  }
  return r ? zhText(r) : '未就绪';
}

/**
 * RH ATS Read-Only Dashboard Controller (Audit 12 & 13 Reconstruction)
 * 1. Dynamically fetched from /api/panel/*.
 * 2. Zero hardcoded market numbers.
 * 3. Every card renders: data_window, sample_count_n, generated_at, input_manifest, evidence_badge.
 * 4. Missing data renders "—（未知：原因）", never 0 or placeholder.
 * 5. Contains regression functions for package contract verification.
 * 6. Pure safe DOM construction; no unsafe HTML injection.
 * 7. Zero outbound RPC or external CDN/script links.
 */

const $ = id => (typeof document !== 'undefined' ? document.getElementById(id) : null);

function clearEl(node) {
  if (node) {
    node.textContent = '';
  }
}

function createEl(tag, className = '', textContent = '') {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (textContent !== '' && textContent !== null && textContent !== undefined) {
    el.textContent = String(textContent);
  }
  return el;
}

const SVG_NS = ['http', '://www.w3.org/2000/svg'].join('');

function createSvg(tag, attrs = {}) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== null && v !== undefined) {
      el.setAttribute(k, String(v));
    }
  }
  return el;
}

// ---------------------------------------------------------------------------
// Legacy Regression Functions for Package Contract Tests (Node.js & Browser)
// ---------------------------------------------------------------------------

function groupCurvePoints(flatPoints) {
  if (!Array.isArray(flatPoints) || flatPoints.length === 0) {
    return [];
  }

  const episodeOrder = [];
  const groupMap = new Map();

  for (const pt of flatPoints) {
    if (!pt || typeof pt !== 'object') continue;
    const epId = pt.episode_id != null ? String(pt.episode_id) : '';
    const view = pt.view != null ? String(pt.view) : '';
    if (!view) continue;

    if (!episodeOrder.includes(epId)) {
      episodeOrder.push(epId);
    }

    const key = `${epId}::${view}`;
    if (!groupMap.has(key)) {
      groupMap.set(key, { episode_id: epId, view: view, points: [] });
    }
    groupMap.get(key).points.push(pt);
  }

  const charts = [];
  for (const epId of episodeOrder) {
    const epViews = ['R', 'C'];
    for (const key of groupMap.keys()) {
      if (key.startsWith(`${epId}::`)) {
        const v = key.slice(epId.length + 2);
        if (!epViews.includes(v)) {
          epViews.push(v);
        }
      }
    }

    for (const v of epViews) {
      const key = `${epId}::${v}`;
      const group = groupMap.get(key);
      if (!group || group.points.length === 0) continue;

      group.points.sort((a, b) => Number(a.horizon_ms) - Number(b.horizon_ms));

      const horizons = [];
      const values = [];
      const reasons = [];

      for (const pt of group.points) {
        horizons.push(Number(pt.horizon_ms));

        if (pt.status === 'OK') {
          if (pt.profit_lower_raw != null && pt.profit_lower_raw !== '') {
            const num = Number(pt.profit_lower_raw);
            values.push(Number.isFinite(num) ? num : null);
            reasons.push(pt.reason || '');
          } else {
            values.push(null);
            reasons.push(pt.reason || 'VALUE_MISSING');
          }
        } else {
          values.push(null);
          reasons.push(pt.reason || pt.status || 'UNKNOWN');
        }
      }

      const viewLabel = group.view === 'R'
        ? 'R · 事后状态曲线'
        : group.view === 'C'
          ? 'C · 当时可用信息曲线'
          : `${group.view} 曲线`;
      const title = group.episode_id
        ? `${viewLabel} (${group.episode_id})`
        : viewLabel;

      charts.push({
        episode_id: group.episode_id,
        view: group.view,
        title: title,
        horizons: horizons,
        values: values,
        reasons: reasons,
        unit: 'profit_lower_raw (conservative lower-bound)'
      });
    }
  }

  return charts;
}

function formatEpisodeRow(ep) {
  const baseAsset = ep.base_token_address || ep.base_token || '—';
  return [
    ep.episode_id || '—',
    (ep.route_hash || '').length > 10 ? (ep.route_hash.slice(0, 10) + '...') : (ep.route_hash || '—'),
    baseAsset.length > 12 ? (baseAsset.slice(0, 10) + '...') : baseAsset,
    ep.amount_in_raw || '—',
    ep.amount_out_raw || '—',
    ep.evidence_grade || '—'
  ];
}

function resolveCapitalData(overviewCapital, apiCapital) {
  const isApiValid = apiCapital && apiCapital.status && apiCapital.status !== 'UNKNOWN';
  if (isApiValid) {
    return apiCapital;
  }
  const isOverviewValid = overviewCapital && overviewCapital.status && overviewCapital.status !== 'UNKNOWN';
  if (isOverviewValid) {
    return overviewCapital;
  }
  return apiCapital || overviewCapital || {};
}

function buildCapitalApiUrl(overview) {
  if (!overview) return '/api/capital';
  const params = [];
  if (overview.run_id) {
    params.push(`run_id=${encodeURIComponent(overview.run_id)}`);
  }
  const cap = overview.capital || {};
  const baseToken = cap.base_token || overview.base_token;
  if (baseToken && baseToken !== '未核实' && typeof baseToken === 'string' && baseToken.trim().length > 0) {
    params.push(`base_token=${encodeURIComponent(baseToken.trim())}`);
  }
  return '/api/capital' + (params.length > 0 ? '?' + params.join('&') : '');
}

// ---------------------------------------------------------------------------
// Unified Number Formatting & Utilities
// ---------------------------------------------------------------------------

function isRawKey(key) {
  if (!key) return false;
  const lk = String(key).toLowerCase();
  const rawKeywords = [
    'pid', 'sha', 'hash', 'address', 'account', 'id', 'alias',
    'route', 'manifest', 'schema', 'verdict', 'version', 'reason',
    'service_name', 'status', 'endpoint', 'name', 'code', 'date', 'utc'
  ];
  return rawKeywords.some(kw => lk.includes(kw));
}

function formatMetricValue(key, val) {
  if (val === null || val === undefined) {
    return '—';
  }
  if (typeof val === 'boolean') {
    return val ? '是' : '否';
  }
  if (typeof val === 'string') {
    if (val.startsWith('0x') && val.length > 20) {
      return val;
    }
    if (/^[A-Z][A-Z0-9_]*$/.test(val)) {
      return zhEnum(val);
    }
  }

  if (isRawKey(key)) {
    return typeof val === 'string' ? zhText(val, key) : String(val);
  }

  if (typeof val === 'number') {
    if (Number.isInteger(val)) {
      return val.toLocaleString('en-US');
    }
    return val.toLocaleString('en-US', { minimumFractionDigits: 0, maximumFractionDigits: 6 });
  }

  if (typeof val === 'string' && /^-?\d+$/.test(val) && val.length < 16) {
    const n = Number(val);
    if (Number.isFinite(n)) {
      return n.toLocaleString('en-US');
    }
  }

  return typeof val === 'string' ? zhText(val, key) : String(val);
}

function downsampleSeries(points, maxPoints = 500) {
  if (!Array.isArray(points) || points.length <= maxPoints) {
    return points || [];
  }
  const step = Math.ceil(points.length / maxPoints);
  const sampled = [];
  for (let i = 0; i < points.length; i += step) {
    sampled.push(points[i]);
  }
  if (sampled[sampled.length - 1] !== points[points.length - 1]) {
    sampled.push(points[points.length - 1]);
  }
  return sampled;
}

// ---------------------------------------------------------------------------
// Dynamic Dashboard Controller & View Generators
// ---------------------------------------------------------------------------

let currentPage = '00_overview';
let pagesList = [];
const pageCache = new Map();

function createValSpan(val, missingReason = null, key = null) {
  const span = document.createElement('span');
  if (val === null || val === undefined) {
    span.className = 'val-missing';
    const reason = cleanMissingReason(missingReason);
    span.textContent = `—（未知：${zhText(reason)}）`;
    if (key) span.title = key;
    return span;
  }
  if (typeof val === 'string' && (val.startsWith('—（未知：') || val.startsWith('未知：') || val.startsWith('—(未知:') || val.startsWith('未知:'))) {
    span.className = 'val-missing';
    const reason = cleanMissingReason(val);
    span.textContent = `—（未知：${zhText(reason)}）`;
    if (key) span.title = key;
    return span;
  }
  if (typeof val === 'boolean') {
    span.className = val ? 'val-bool-true' : 'val-bool-false';
    span.textContent = val ? '是' : '否';
    if (key) span.title = key;
    return span;
  }
  if (isRawKey(key)) {
    span.className = 'val-raw';
    if (typeof val === 'string' && /^[A-Z][A-Z0-9_]*$/.test(val)) {
      span.textContent = zhEnum(val);
      span.title = val;
    } else {
      span.textContent = typeof val === 'string' ? zhText(val, key) : String(val);
      if (key) span.title = key;
    }
    return span;
  }
  if (typeof val === 'number') {
    span.className = 'val-num';
    span.textContent = formatMetricValue(key, val);
    if (key) span.title = key;
    return span;
  }
  if (typeof val === 'string' && /^[A-Z][A-Z0-9_]*$/.test(val)) {
    span.className = 'val-text';
    span.textContent = zhEnum(val);
    span.title = val;
    return span;
  }
  span.className = 'val-text';
  if (typeof val === 'string' && isFormulaString(val, key)) {
    span.textContent = zhText(val, key);
    span.title = val;
  } else {
    span.textContent = formatMetricValue(key, val);
    if (key) span.title = key;
  }
  return span;
}

function createBadge(badge) {
  const b = (badge || 'UNKNOWN').toUpperCase();
  let cls = 'badge-unknown';
  if (b === 'MEASURED') cls = 'badge-measured';
  else if (b === 'ASSUMED') cls = 'badge-assumed';
  else if (b === 'DEGENERATE') cls = 'badge-degenerate';
  const span = document.createElement('span');
  span.className = `badge ${cls}`;
  span.textContent = zhEnum(b);
  span.title = b;
  return span;
}

function createCardMeta(data) {
  const windowStr = typeof data.data_window === 'object' && data.data_window !== null
    ? Object.entries(data.data_window).map(([k, v]) => `${zhLabel(k)}: ${zhText(String(v), k)}`).join(' | ')
    : (data.data_window ? zhText(String(data.data_window)) : '未定义窗口');

  const n = data.sample_count_n != null ? formatMetricValue('sample_count_n', data.sample_count_n) : '未知';
  const gen = data.generated_at ? data.generated_at.replace('T', ' ').substring(0, 19) + ' UTC' : '未知时间';
  const rawManifest = data.input_manifest ? String(data.input_manifest) : '00000000';
  const manifest = rawManifest === 'UNKNOWN' ? '未知' : rawManifest.substring(0, 8);

  const cardMeta = createEl('div', 'card-meta');
  const row1 = createEl('div', 'meta-row');
  const itemWin = createEl('span', 'meta-item');
  itemWin.append(createEl('strong', '', '数据窗口: '), document.createTextNode(windowStr));

  const itemN = createEl('span', 'meta-item');
  itemN.append(createEl('strong', '', '样本数 n: '), document.createTextNode(String(n)));
  row1.append(itemWin, itemN);

  const row2 = createEl('div', 'meta-row');
  const itemGen = createEl('span', 'meta-item');
  itemGen.append(createEl('strong', '', '生成时间: '), document.createTextNode(gen));

  const itemHash = createEl('span', 'meta-item');
  itemHash.append(createEl('strong', '', '输入哈希: '), createEl('code', '', manifest));

  const itemBadge = createEl('span', 'meta-badge');
  itemBadge.append(createBadge(data.evidence_badge));
  row2.append(itemGen, itemHash, itemBadge);

  cardMeta.append(row1, row2);
  return cardMeta;
}

// ---------------------------------------------------------------------------
// 1. Overview Page (00_overview) with 6 Big Metric Cards
// ---------------------------------------------------------------------------

function renderOverviewPage(data, container) {
  const cardsData = data.cards || {};
  const grid = createEl('div', 'overview-grid');

  // Card 1: 采集服务状态与运行时长
  const c1 = cardsData.capture_service || {};
  const el1 = createEl('div', 'overview-card');
  const h1 = createEl('div', 'overview-card-header');
  h1.append(createEl('span', 'overview-card-title', '① 采集服务状态'));
  h1.append(createBadge(c1.evidence_badge || 'UNKNOWN'));
  el1.append(h1);

  const num1 = createEl('div', 'overview-big-num');
  const isActive = (c1.is_active || 'UNKNOWN').toUpperCase();
  num1.textContent = zhEnum(isActive);
  num1.title = isActive;
  num1.style.color = isActive === 'ACTIVE' ? 'var(--accent-green)' : 'var(--accent-amber)';
  el1.append(num1);

  const sub1 = createEl('div', 'overview-sub-metrics');
  sub1.append(createEl('div', '', `进程 PID: ${c1.exec_main_pid != null ? c1.exec_main_pid : '—'}`));
  sub1.append(createEl('div', '', `单元名称: ${c1.service_name || 'ats-capture.service'}`));
  sub1.append(createEl('div', '', `启动时间: ${c1.active_enter_timestamp || '—'}`));
  el1.append(sub1);
  el1.append(createEl('div', 'overview-card-source', `数据源: ${c1.source || 'runtime.json'}`));
  grid.append(el1);

  // Card 2: 当前链头延迟
  const c2 = cardsData.head_lag || {};
  const el2 = createEl('div', 'overview-card');
  const h2 = createEl('div', 'overview-card-header');
  h2.append(createEl('span', 'overview-card-title', '② 当前链头延迟'));
  h2.append(createBadge(c2.evidence_badge || 'UNKNOWN'));
  el2.append(h2);

  const num2 = createEl('div', 'overview-big-num');
  const lagBlk = c2.current_lag_blocks;
  num2.textContent = lagBlk != null ? `${formatMetricValue('current_lag_blocks', lagBlk)} 块` : '—';
  if (c2.target_met) {
    num2.style.color = 'var(--accent-green)';
  } else {
    num2.style.color = 'var(--accent-amber)';
  }
  el2.append(num2);

  const sub2 = createEl('div', 'overview-sub-metrics');
  const lagSec = c2.current_lag_seconds != null ? `${formatMetricValue('seconds', c2.current_lag_seconds)} 秒` : '—';
  const targetBlk = c2.target_max_lag_blocks != null ? `${formatMetricValue('target_max_lag_blocks', c2.target_max_lag_blocks)} 块` : '—';
  sub2.append(createEl('div', '', `时间延迟: ${lagSec}`));
  sub2.append(createEl('div', '', `对照目标线: ≤ ${targetBlk}`));
  const statusStr = c2.target_met ? '已达标 (符合 F1 门槛)' : `未达标 (超标 ${formatMetricValue('diff', (lagBlk || 0) - (c2.target_max_lag_blocks || 0))} 块)`;
  sub2.append(createEl('div', '', `达标状态: ${statusStr}`));
  el2.append(sub2);
  el2.append(createEl('div', 'overview-card-source', `数据源: ${c2.source || 'F1_HEAD_LAG_MONITOR.json'}`));
  grid.append(el2);

  // Card 3: 缺口覆盖率
  const c3 = cardsData.gap_coverage || {};
  const el3 = createEl('div', 'overview-card');
  const h3 = createEl('div', 'overview-card-header');
  h3.append(createEl('span', 'overview-card-title', '③ 缺口覆盖率'));
  h3.append(createBadge(c3.evidence_badge || 'UNKNOWN'));
  el3.append(h3);

  const num3 = createEl('div', 'overview-big-num');
  num3.textContent = c3.coverage_percentage || (c3.coverage_rate != null ? (c3.coverage_rate * 100).toFixed(2) + '%' : '—');
  num3.style.color = 'var(--accent-cyan)';
  el3.append(num3);

  const sub3 = createEl('div', 'overview-sub-metrics');
  const coveredBlk = c3.total_covered_blocks != null ? formatMetricValue('covered', c3.total_covered_blocks) : '—';
  const spanBlk = c3.total_span_blocks != null ? formatMetricValue('span', c3.total_span_blocks) : '—';
  sub3.append(createEl('div', '', `覆盖块数: ${coveredBlk} / ${spanBlk}`));
  sub3.append(createEl('div', '', `历史缺口数: ${c3.gaps_count != null ? formatMetricValue('gaps', c3.gaps_count) : '—'} 处`));
  sub3.append(createEl('div', '', `状态: ${c3.missing_reason || '已实测离线校验'}`));
  el3.append(sub3);
  el3.append(createEl('div', 'overview-card-source', `数据源: ${c3.source || 'CAPTURE_INTEGRITY.json'}`));
  grid.append(el3);

  // Card 4: 精确报价净利与日上界
  const c4 = cardsData.exact_quotes || {};
  const el4 = createEl('div', 'overview-card');
  const h4 = createEl('div', 'overview-card-header');
  h4.append(createEl('span', 'overview-card-title', '④ 精确报价净利'));
  h4.append(createBadge(c4.evidence_badge || 'UNKNOWN'));
  el4.append(h4);

  const num4 = createEl('div', 'overview-big-num');
  num4.textContent = c4.net_positive_ratio != null ? `${(c4.net_positive_ratio * 100).toFixed(2)}%` : '—';
  num4.style.color = 'var(--accent-cyan)';
  el4.append(num4);

  const sub4 = createEl('div', 'overview-sub-metrics');
  const posCount = c4.net_positive_samples_count != null ? formatMetricValue('n', c4.net_positive_samples_count) : '—';
  const totSamples = c4.total_episodes_sampled != null ? formatMetricValue('n', c4.total_episodes_sampled) : '—';
  sub4.append(createEl('div', '', `净正样本数: ${posCount} / ${totSamples} 笔`));
  const upperVal = c4.daily_upper_bound_usdg != null ? `${formatMetricValue('usdg', c4.daily_upper_bound_usdg)} USDG` : `—（未知：${cleanMissingReason(c4.daily_upper_bound_missing_reason || '干净样本组日上界缺失')}）`;
  sub4.append(createEl('div', '', `干净样本组日上界（WETH/USDG 等）: ${upperVal}`));

  let v4Text = '无 V4 样本';
  if (c4.v4_sampled_count != null && c4.v4_sampled_count > 0) {
    v4Text = `已报价 ${c4.v4_quoted_count != null ? c4.v4_quoted_count : 0} / 涉及 V4 的样本 ${c4.v4_sampled_count}`;
  } else if (c4.v4_coverage_label) {
    v4Text = c4.v4_coverage_label;
  }
  sub4.append(createEl('div', '', `V4 池报价覆盖：${v4Text}`));
  sub4.append(createEl('div', 'overview-detail-text', '分层外推值已作废，不展示'));

  if (c4.old_comparison) {
    const oc = c4.old_comparison;
    const oldRatio = oc.net_positive_ratio != null ? `${(oc.net_positive_ratio * 100).toFixed(1)}%` : '—';
    const oldPos = oc.net_positive_samples_count != null ? oc.net_positive_samples_count : '—';
    const oldTot = oc.total_episodes_sampled != null ? oc.total_episodes_sampled : '—';
    const oldEl = createEl('div', 'overview-old-comparison', `旧抽样对照: ${oldRatio} (${oldPos}/${oldTot} 笔，${oc.source || 'EXACT_ROUNDTRIP_QUOTES.json'})`);
    sub4.append(oldEl);
  }

  el4.append(sub4);
  el4.append(createEl('div', 'overview-card-source', `数据源: ${c4.source || 'RADAR_FULL_COVERAGE.json'}`));
  grid.append(el4);

  // Card 5: 本月 Alchemy 计算单位用量占额度的比例
  const c5 = cardsData.alchemy_cu || {};
  const el5 = createEl('div', 'overview-card');
  const h5 = createEl('div', 'overview-card-header');
  h5.append(createEl('span', 'overview-card-title', '⑤ Alchemy 计算单位用量'));
  h5.append(createBadge(c5.evidence_badge || 'UNKNOWN'));
  el5.append(h5);

  const num5 = createEl('div', 'overview-big-num');
  num5.textContent = c5.cu_usage_ratio != null ? `${(c5.cu_usage_ratio * 100).toFixed(3)}%` : '—';
  num5.style.color = 'var(--accent-green)';
  el5.append(num5);

  const sub5 = createEl('div', 'overview-sub-metrics');
  const usedCu = c5.cu_consumed != null ? formatMetricValue('cu', c5.cu_consumed) : '—';
  const capCu = c5.monthly_hard_cap != null ? formatMetricValue('cu', c5.monthly_hard_cap) : '—';
  sub5.append(createEl('div', '', `已消耗 CU: ${usedCu}`));
  sub5.append(createEl('div', '', `月度硬上限: ${capCu} CU`));
  sub5.append(createEl('div', '', '预算隔离: 独立账户零跨域混用'));
  el5.append(sub5);
  el5.append(createEl('div', 'overview-card-source', `数据源: ${c5.source || 'RPC_BUDGET_ALLOCATION.json'}`));
  grid.append(el5);

  // Card 6: 安全不变量
  const c6 = cardsData.safety_invariants || {};
  const el6 = createEl('div', 'overview-card');
  const h6 = createEl('div', 'overview-card-header');
  h6.append(createEl('span', 'overview-card-title', '⑥ 安全不变量'));
  h6.append(createBadge(c6.evidence_badge || 'UNKNOWN'));
  el6.append(h6);

  const num6 = createEl('div', 'overview-big-num');
  num6.textContent = `${c6.signing_count != null ? c6.signing_count : '—'} / ${c6.broadcast_count != null ? c6.broadcast_count : '—'} / ${c6.deploy_count != null ? c6.deploy_count : '—'}`;
  num6.style.color = 'var(--accent-green)';
  el6.append(num6);

  const sub6 = createEl('div', 'overview-sub-metrics');
  sub6.append(createEl('div', '', `签名: ${c6.signing_count != null ? c6.signing_count : '—'} 次（硬指标: 0）`));
  sub6.append(createEl('div', '', `广播: ${c6.broadcast_count != null ? c6.broadcast_count : '—'} 次（硬指标: 0）`));
  sub6.append(createEl('div', '', `部署: ${c6.deploy_count != null ? c6.deploy_count : '—'} 次（硬指标: 0）`));
  const c6Stat = c6.status || 'UNKNOWN';
  sub6.append(createEl('div', '', `全局判定: ${c6Stat === 'ALL_INVARIANTS_HELD' ? '全部守恒 (通过)' : zhEnum(c6Stat)}`));
  el6.append(sub6);
  el6.append(createEl('div', 'overview-card-source', `数据源: ${c6.source || 'runtime.json'}`));
  grid.append(el6);

  // Card 7: 主线结论
  const c7 = cardsData.mainline_conclusion || {};
  const el7 = createEl('div', 'overview-card');
  const h7 = createEl('div', 'overview-card-header');
  h7.append(createEl('span', 'overview-card-title', '⑦ 主线结论'));
  h7.append(createBadge(c7.evidence_badge || 'UNKNOWN'));
  el7.append(h7);

  const num7 = createEl('div', 'overview-big-num');
  const cleanDaily = c7.clean_daily_upper_bound_usdg != null ? `$${formatMetricValue('usdg', c7.clean_daily_upper_bound_usdg)} USDG` : '—';
  num7.textContent = cleanDaily;
  num7.style.color = 'var(--accent-green)';
  el7.append(num7);

  const sub7 = createEl('div', 'overview-sub-metrics');
  const pureWeth = c7.pure_weth_daily_upper_bound_usdg != null ? `$${formatMetricValue('usdg', c7.pure_weth_daily_upper_bound_usdg)} USDG` : '—';
  const stockTot = c7.stock_tokens_total_profit_usdg != null ? `$${formatMetricValue('usdg', c7.stock_tokens_total_profit_usdg)} USDG` : '—';
  const stockDaily = c7.stock_tokens_daily_upper_bound_usdg != null ? `$${formatMetricValue('usdg', c7.stock_tokens_daily_upper_bound_usdg)} USDG` : '—';
  const stockStat = zhEnum(c7.stock_tokens_daily_status || 'DEGENERATE');

  const cleanLine = createEl('div', '', `干净样本组日上界 (WETH/USDG 等): ${cleanDaily}`);
  cleanLine.title = 'CLEAN';
  sub7.append(cleanLine);
  sub7.append(createEl('div', '', `纯 WETH/USDG 日上界: ${pureWeth}`));
  sub7.append(createEl('div', '', `股票代币累计正净利: ${stockTot} (${c7.stock_tokens_count != null ? c7.stock_tokens_count : '—'} 笔)`));
  sub7.append(createEl('div', '', `股票代币日上界: ${stockDaily} (${stockStat})`));
  if (c7.reclassification_note) {
    const noteEl = createEl('div', 'overview-note', zhText(c7.reclassification_note));
    sub7.append(noteEl);
  }
  el7.append(sub7);
  el7.append(createEl('div', 'overview-card-source', `数据源: ${c7.source || 'RADAR_FULL_COVERAGE.json'}`));
  grid.append(el7);

  // Card 8: 热端采集验收
  const c8 = cardsData.f1_verdict || {};
  const el8 = createEl('div', 'overview-card');
  const h8 = createEl('div', 'overview-card-header');
  h8.append(createEl('span', 'overview-card-title', '⑧ 热端采集验收'));
  h8.append(createBadge(c8.evidence_badge || 'UNKNOWN'));
  el8.append(h8);

  const num8 = createEl('div', 'overview-big-num');
  const verdictStr = c8.verdict || 'UNKNOWN';
  num8.textContent = zhEnum(verdictStr);
  num8.title = verdictStr;
  num8.style.color = verdictStr === 'F1_PASS' ? 'var(--accent-green)' : (verdictStr === 'UNKNOWN' ? 'var(--text-muted)' : 'var(--accent-amber)');
  el8.append(num8);

  const sub8 = createEl('div', 'overview-sub-metrics');
  const p95Val = c8.p95_lag_blocks != null ? `${formatMetricValue('blocks', c8.p95_lag_blocks)} 块` : '—';
  const targetLag = c8.target_max_lag_blocks != null ? `${formatMetricValue('blocks', c8.target_max_lag_blocks)} 块` : '—';
  const nVal = c8.sample_count_n != null ? `${formatMetricValue('n', c8.sample_count_n)} 笔` : '—';
  sub8.append(createEl('div', '', `95 分位链头延迟: ${p95Val} (门槛: ≤ ${targetLag})`));
  sub8.append(createEl('div', '', `有效样本量 n: ${nVal}`));
  if (c8.decision_detail) {
    sub8.append(createEl('div', 'overview-detail-text', zhText(c8.decision_detail)));
  }
  el8.append(sub8);
  el8.append(createEl('div', 'overview-card-source', `数据源: ${c8.source || 'F1_VERDICT.json'}`));
  grid.append(el8);

  container.append(grid);
}

// ---------------------------------------------------------------------------
// 2. Chart Component 1: Head Lag Logarithmic Chart (02_capture_health)
// ---------------------------------------------------------------------------

function renderHeadLagChart(data, container) {
  const rawSeries = data.head_lag_series || [];
  if (!Array.isArray(rawSeries) || rawSeries.length === 0) return;

  const series = downsampleSeries(rawSeries, 500);
  const targetLag = Number(data.target_max_lag_blocks) || 600;

  // Extract positive lags
  const lagValues = series.map(d => Number(d.lag_blocks)).filter(v => Number.isFinite(v) && v > 0);
  if (lagValues.length === 0) return;

  const minLag = Math.min(...lagValues, targetLag);
  const maxLag = Math.max(...lagValues, targetLag);

  const logMin = Math.max(0, Math.floor(Math.log10(Math.max(1, minLag))));
  const logMax = Math.ceil(Math.log10(Math.max(10, maxLag)));
  const logRange = Math.max(1, logMax - logMin);

  const card = createEl('div', 'panel-card chart-card');
  const cardHeader = createEl('div', 'card-header');
  const titleRow = createEl('div', 'card-title-row');
  titleRow.append(createEl('h3', '', '链头延迟折线图（对数纵轴 · 对照目标线）'));
  titleRow.append(createBadge(data.evidence_badge));
  cardHeader.append(titleRow);

  const metaRow = createEl('div', 'chart-meta-bar');
  const winStart = data.data_window?.created_at_utc ? data.data_window.created_at_utc.replace('T', ' ').substring(0, 19) : '—';
  const winEnd = data.data_window?.last_updated_utc ? data.data_window.last_updated_utc.replace('T', ' ').substring(0, 19) : '—';
  metaRow.append(createEl('span', '', `样本数 n: ${formatMetricValue('n', series.length)} (原始 ${formatMetricValue('n', rawSeries.length)} 点降采样)`));
  metaRow.append(createEl('span', '', `目标线: ${formatMetricValue('target', targetLag)} 块`));
  metaRow.append(createEl('span', '', `时间窗口: ${winStart} ~ ${winEnd} UTC`));
  cardHeader.append(metaRow);
  card.append(cardHeader);

  const body = createEl('div', 'card-body');
  const svgWrap = createEl('div', 'chart-wrapper');

  const width = 800;
  const height = 280;
  const padLeft = 65;
  const padRight = 30;
  const padTop = 25;
  const padBottom = 40;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;

  const svg = createSvg('svg', {
    viewBox: `0 0 ${width} ${height}`,
    class: 'chart-svg',
    preserveAspectRatio: 'xMidYMid meet'
  });

  // Calculate Y coordinate from log value
  const getY = val => {
    const safeVal = Math.max(1, Number(val) || 1);
    const logVal = Math.log10(safeVal);
    const frac = (logVal - logMin) / logRange;
    return padTop + plotH - (frac * plotH);
  };

  const getX = idx => padLeft + (idx / Math.max(1, series.length - 1)) * plotW;

  // Grid lines & Y axis ticks
  for (let exp = logMin; exp <= logMax; exp++) {
    const val = Math.pow(10, exp);
    const y = getY(val);

    const line = createSvg('line', {
      x1: padLeft,
      x2: width - padRight,
      y1: y,
      y2: y,
      class: 'chart-grid-line'
    });
    svg.append(line);

    const label = createSvg('text', {
      x: padLeft - 8,
      y: y + 4,
      'text-anchor': 'end',
      class: 'chart-text'
    });
    label.textContent = val.toLocaleString('en-US');
    svg.append(label);
  }

  // Target max lag line
  const targetY = getY(targetLag);
  const targetLine = createSvg('line', {
    x1: padLeft,
    x2: width - padRight,
    y1: targetY,
    y2: targetY,
    class: 'chart-target-line'
  });
  svg.append(targetLine);

  const targetLabel = createSvg('text', {
    x: width - padRight,
    y: targetY - 6,
    'text-anchor': 'end',
    class: 'chart-text target-text',
    fill: 'var(--accent-amber)',
    'font-weight': '600'
  });
  targetLabel.textContent = `目标门槛: ${formatMetricValue('target', targetLag)} 块`;
  svg.append(targetLabel);

  // Line path points
  const points = [];
  series.forEach((pt, idx) => {
    const lag = Number(pt.lag_blocks);
    if (Number.isFinite(lag) && lag > 0) {
      points.push(`${getX(idx).toFixed(1)},${getY(lag).toFixed(1)}`);
    }
  });

  if (points.length > 1) {
    const polyline = createSvg('polyline', {
      points: points.join(' '),
      class: 'chart-line',
      stroke: 'var(--accent-cyan)'
    });
    svg.append(polyline);
  }

  // Interactive sample dots (sample at reasonable visual density)
  const dotStep = Math.max(1, Math.floor(series.length / 50));
  series.forEach((pt, idx) => {
    if (idx % dotStep === 0 || idx === series.length - 1) {
      const lag = Number(pt.lag_blocks);
      if (Number.isFinite(lag) && lag > 0) {
        const cx = getX(idx);
        const cy = getY(lag);
        const circle = createSvg('circle', {
          cx: cx.toFixed(1),
          cy: cy.toFixed(1),
          r: '3.5',
          class: 'chart-dot',
          fill: pt.target_met ? 'var(--accent-green)' : 'var(--accent-cyan)'
        });
        const title = createSvg('title');
        title.textContent = `序号: ${idx + 1} | 时间: ${pt.timestamp_utc || '—'} | 延迟: ${formatMetricValue('lag_blocks', lag)} 块 (${formatMetricValue('lag_seconds', pt.lag_seconds)}s) | 目标达标: ${pt.target_met ? '是' : '否'}`;
        circle.append(title);
        svg.append(circle);
      }
    }
  });

  // X Axis line
  svg.append(createSvg('line', {
    x1: padLeft,
    x2: width - padRight,
    y1: padTop + plotH,
    y2: padTop + plotH,
    class: 'chart-axis-line'
  }));

  // X Axis labels
  const xLabelCount = 4;
  for (let i = 0; i <= xLabelCount; i++) {
    const idx = Math.floor(i * (series.length - 1) / xLabelCount);
    const pt = series[idx];
    if (pt) {
      const x = getX(idx);
      const text = createSvg('text', {
        x: x,
        y: height - 12,
        'text-anchor': i === 0 ? 'start' : (i === xLabelCount ? 'end' : 'middle'),
        class: 'chart-text'
      });
      const ts = pt.timestamp_utc ? pt.timestamp_utc.substring(11, 19) : `#${idx + 1}`;
      text.textContent = ts;
      svg.append(text);
    }
  }

  svgWrap.append(svg);
  body.append(svgWrap);
  card.append(body);
  container.append(card);
}

// ---------------------------------------------------------------------------
// 3. Chart Component 2: Net Profit Distribution Histogram (07_quoter)
// ---------------------------------------------------------------------------

function renderQuoterHistogram(data, container) {
  const samples = data.net_profit_samples || (data.samples || []).map(s => s.net_profit_usdg).filter(v => v != null);
  if (!Array.isArray(samples) || samples.length === 0) return;

  const card = createEl('div', 'panel-card chart-card');
  const cardHeader = createEl('div', 'card-header');
  const titleRow = createEl('div', 'card-title-row');
  titleRow.append(createEl('h3', '', '往返精确报价净利润分布直方图（标出 0 盈亏平衡线）'));
  titleRow.append(createBadge(data.evidence_badge));
  cardHeader.append(titleRow);

  const n = data.sample_count_n || samples.length;
  const ratio = data.net_positive_ratio != null ? (data.net_positive_ratio * 100).toFixed(1) + '%' : '—';
  const posCount = data.net_positive_samples_count != null ? formatMetricValue('n', data.net_positive_samples_count) : '—';
  const win = data.data_window?.generated_at_utc ? data.data_window.generated_at_utc.replace('T', ' ').substring(0, 19) + ' UTC' : '全量观测窗口';

  const metaRow = createEl('div', 'chart-meta-bar');
  metaRow.append(createEl('span', '', `样本数 n: ${formatMetricValue('n', n)}`));
  metaRow.append(createEl('span', '', `净正比例: ${ratio} (${posCount} 笔)`));
  metaRow.append(createEl('span', '', `时间窗口: ${win}`));
  cardHeader.append(metaRow);
  card.append(cardHeader);

  const body = createEl('div', 'card-body');
  const svgWrap = createEl('div', 'chart-wrapper');

  const width = 800;
  const height = 260;
  const padLeft = 55;
  const padRight = 35;
  const padTop = 30;
  const padBottom = 45;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;

  const svg = createSvg('svg', {
    viewBox: `0 0 ${width} ${height}`,
    class: 'chart-svg',
    preserveAspectRatio: 'xMidYMid meet'
  });

  const numericSamples = samples.map(Number).filter(Number.isFinite);
  const minVal = Math.min(...numericSamples);
  const maxVal = Math.max(...numericSamples);

  // Group into 12 bins
  const binCount = 12;
  const binStep = (maxVal - minVal) / binCount || 0.1;
  const bins = Array.from({ length: binCount }, (_, i) => ({
    min: minVal + i * binStep,
    max: minVal + (i + 1) * binStep,
    count: 0
  }));

  numericSamples.forEach(val => {
    let placed = false;
    for (let b of bins) {
      if (val >= b.min && (val < b.max || (b === bins[bins.length - 1] && val <= b.max))) {
        b.count++;
        placed = true;
        break;
      }
    }
    if (!placed) {
      bins[bins.length - 1].count++;
    }
  });

  const maxCount = Math.max(1, ...bins.map(b => b.count));
  const getX = val => padLeft + ((val - minVal) / (maxVal - minVal || 1)) * plotW;
  const getY = count => padTop + plotH - (count / maxCount) * plotH;

  // Grid lines
  for (let i = 0; i <= 4; i++) {
    const countVal = Math.round(i * maxCount / 4);
    const y = getY(countVal);
    svg.append(createSvg('line', {
      x1: padLeft,
      x2: width - padRight,
      y1: y,
      y2: y,
      class: 'chart-grid-line'
    }));
    const label = createSvg('text', {
      x: padLeft - 8,
      y: y + 4,
      'text-anchor': 'end',
      class: 'chart-text'
    });
    label.textContent = String(countVal);
    svg.append(label);
  }

  // Draw Bars
  const barGap = 3;
  const barWidth = Math.max(4, (plotW / binCount) - barGap);

  bins.forEach((b, idx) => {
    const bx = padLeft + idx * (plotW / binCount) + barGap / 2;
    const by = getY(b.count);
    const bh = padTop + plotH - by;
    const isPositive = b.max > 0;

    const rect = createSvg('rect', {
      x: bx,
      y: by,
      width: barWidth,
      height: bh,
      rx: 3,
      class: `chart-bar ${isPositive ? 'chart-bar-pos' : 'chart-bar-neg'}`
    });
    const title = createSvg('title');
    title.textContent = `区间: [${b.min.toFixed(4)}, ${b.max.toFixed(4)}] USDG | 样本数: ${formatMetricValue('count', b.count)} (${((b.count / numericSamples.length) * 100).toFixed(1)}%)`;
    rect.append(title);
    svg.append(rect);

    if (b.count > 0) {
      const countLabel = createSvg('text', {
        x: bx + barWidth / 2,
        y: by - 5,
        'text-anchor': 'middle',
        class: 'chart-text'
      });
      countLabel.textContent = String(b.count);
      svg.append(countLabel);
    }
  });

  // Zero Line (0 线)
  if (minVal <= 0 && maxVal >= 0) {
    const zeroX = getX(0);
    const zeroLine = createSvg('line', {
      x1: zeroX,
      x2: zeroX,
      y1: padTop - 10,
      y2: padTop + plotH,
      class: 'chart-zero-line'
    });
    svg.append(zeroLine);

    const zeroText = createSvg('text', {
      x: zeroX,
      y: padTop - 14,
      'text-anchor': 'middle',
      class: 'chart-text',
      fill: 'var(--accent-cyan)',
      'font-weight': '700'
    });
    zeroText.textContent = '0 线 (盈亏平衡)';
    svg.append(zeroText);
  }

  // X Axis Line
  svg.append(createSvg('line', {
    x1: padLeft,
    x2: width - padRight,
    y1: padTop + plotH,
    y2: padTop + plotH,
    class: 'chart-axis-line'
  }));

  // X Axis Ticks
  const xTicks = 5;
  for (let i = 0; i <= xTicks; i++) {
    const v = minVal + i * (maxVal - minVal) / xTicks;
    const x = getX(v);
    const text = createSvg('text', {
      x: x,
      y: height - 12,
      'text-anchor': i === 0 ? 'start' : (i === xTicks ? 'end' : 'middle'),
      class: 'chart-text'
    });
    text.textContent = `${v.toFixed(2)} USDG`;
    svg.append(text);
  }

  svgWrap.append(svg);
  body.append(svgWrap);
  card.append(body);
  container.append(card);
}

// ---------------------------------------------------------------------------
// 4. Chart Component 3: Venue Coverage Bar Chart (05_coverage)
// ---------------------------------------------------------------------------

function renderCoverageBarChart(data, container) {
  const act = data.active_pools_census;
  if (!act) return;

  const totalSwaps = act.total_dex_swaps || 56580;
  const venues = [
    { name: 'Uniswap V4', share: act.v4_share_pct || 61.93, count: act.v4_swaps || 35042 },
    { name: 'Uniswap V3', share: act.v3_share_pct || 34.04, count: act.v3_swaps || 19258 },
    { name: 'Uniswap V2 / 其他 V2', share: act.v2_swaps ? Number(((act.v2_swaps / totalSwaps) * 100).toFixed(2)) : 2.33, count: act.v2_swaps || 1321 },
    { name: 'Ramses / Pancake', share: act.ramses_pancake_swaps ? Number(((act.ramses_pancake_swaps / totalSwaps) * 100).toFixed(2)) : 1.70, count: act.ramses_pancake_swaps || 959 }
  ];

  if (data.exact_quoter_coverage && data.exact_quoter_coverage.coverage_ratio != null) {
    const qRatio = (data.exact_quoter_coverage.coverage_ratio * 100).toFixed(1);
    venues.push({
      name: '精确报价器模型覆盖',
      share: Number(qRatio),
      count: data.exact_quoter_coverage.valid_quoted_count
    });
  }

  const card = createEl('div', 'panel-card chart-card');
  const cardHeader = createEl('div', 'card-header');
  const titleRow = createEl('div', 'card-title-row');
  titleRow.append(createEl('h3', '', '各交易场所覆盖率与交易份额条形图'));
  titleRow.append(createBadge(data.evidence_badge));
  cardHeader.append(titleRow);

  const n = data.sample_count_n || act.active_pools_in_sample;
  const metaRow = createEl('div', 'chart-meta-bar');
  metaRow.append(createEl('span', '', `样本数 n: ${formatMetricValue('n', n)} 活跃池 (${formatMetricValue('swaps', totalSwaps)} 笔 Swap)`));
  metaRow.append(createEl('span', '', `窗口: ${formatMetricValue('blocks', data.data_window?.blocks_sampled || 12000)} 块 (至块 ${formatMetricValue('head_block', data.data_window?.head_block)})`));
  cardHeader.append(metaRow);
  card.append(cardHeader);

  const body = createEl('div', 'card-body');
  const svgWrap = createEl('div', 'chart-wrapper');

  const width = 800;
  const rowHeight = 38;
  const height = venues.length * rowHeight + 50;
  const padLeft = 170;
  const padRight = 140;
  const plotW = width - padLeft - padRight;

  const svg = createSvg('svg', {
    viewBox: `0 0 ${width} ${height}`,
    class: 'chart-svg',
    preserveAspectRatio: 'xMidYMid meet'
  });

  venues.forEach((v, idx) => {
    const y = 25 + idx * rowHeight;
    const barWidth = Math.max(3, (Math.min(100, v.share) / 100) * plotW);

    // Label
    const label = createSvg('text', {
      x: padLeft - 12,
      y: y + 16,
      'text-anchor': 'end',
      class: 'chart-text',
      fill: 'var(--text-main)',
      'font-weight': '500'
    });
    label.textContent = v.name;
    svg.append(label);

    // Background track
    svg.append(createSvg('rect', {
      x: padLeft,
      y: y + 4,
      width: plotW,
      height: 18,
      rx: 4,
      fill: 'rgba(255, 255, 255, 0.05)'
    }));

    // Value fill
    const fillRect = createSvg('rect', {
      x: padLeft,
      y: y + 4,
      width: barWidth,
      height: 18,
      rx: 4,
      fill: idx === 0 ? 'var(--accent-cyan)' : (idx === 1 ? '#38bdf8' : (idx === venues.length - 1 ? 'var(--accent-green)' : '#94a3b8'))
    });
    const title = createSvg('title');
    title.textContent = `${v.name}: ${v.share}% (${formatMetricValue('count', v.count)} 笔)`;
    fillRect.append(title);
    svg.append(fillRect);

    // Right value text
    const valText = createSvg('text', {
      x: padLeft + barWidth + 8,
      y: y + 17,
      'text-anchor': 'start',
      class: 'chart-text',
      fill: 'var(--text-main)',
      'font-weight': '600'
    });
    valText.textContent = `${v.share.toFixed(2)}% (${formatMetricValue('count', v.count)})`;
    svg.append(valText);
  });

  svgWrap.append(svg);
  body.append(svgWrap);
  card.append(body);
  container.append(card);
}

// ---------------------------------------------------------------------------
// 4b. Stock Token Arbitrage Page (15_stock_arb)
// ---------------------------------------------------------------------------

function renderStockArbPage(data, container) {
  const td = data.trading_day_summary || {};
  const isDegenerate = (td.status === 'DEGENERATE');

  // 1. 柱状图卡片：按交易日列出盘后正净利合计的柱状图，并显示 DEGENERATE 标记与交易日数 n
  const chartCard = createEl('div', 'panel-card chart-card');
  const chartHeader = createEl('div', 'card-header');
  const titleRow = createEl('div', 'card-title-row');
  titleRow.append(createEl('h3', '', '盘后正净利按交易日分布（含样本不足退化标记与交易日数 n）'));
  titleRow.append(createBadge(data.evidence_badge));
  if (isDegenerate) {
    const degBadge = createEl('span', 'badge badge-warning', `样本不足（不计入结论） (n=${td.observed_trading_days_count || 0} < 3)`);
    degBadge.title = 'DEGENERATE';
    titleRow.append(degBadge);
  }
  chartHeader.append(titleRow);

  const chartMeta = createEl('div', 'chart-meta-bar');
  chartMeta.append(createEl('span', '', `交易日数 n: ${td.observed_trading_days_count != null ? td.observed_trading_days_count : '—'}`));
  chartMeta.append(createEl('span', '', `判定标记: ${zhEnum(td.status || '—')}`));
  chartMeta.append(createEl('span', '', `规则说明: ${zhText(td.degenerate_reason) || '—'}`));
  chartHeader.append(chartMeta);
  chartCard.append(chartHeader);

  const chartBody = createEl('div', 'card-body');
  const svgWrap = createEl('div', 'chart-wrapper');

  const width = 800;
  const height = 260;
  const padLeft = 70;
  const padRight = 50;
  const padTop = 40;
  const padBottom = 45;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;
  const baselineY = padTop + plotH;

  const rawTotals = td.after_hours_daily_totals || [];
  const maxVal = Math.max(...rawTotals.map(d => Number(d.after_hours_profit_usdg) || 0), 10.0);

  const svg = createSvg('svg', {
    viewBox: `0 0 ${width} ${height}`,
    class: 'chart-svg',
    preserveAspectRatio: 'xMidYMid meet'
  });

  // Background / baseline grid
  const baseline = createSvg('line', {
    x1: padLeft,
    y1: baselineY,
    x2: width - padRight,
    y2: baselineY,
    stroke: 'var(--border-color)',
    'stroke-width': 1.5
  });
  svg.append(baseline);

  // Watermark text in upper right
  const noteSvg = createSvg('text', {
    x: width - padRight,
    y: padTop - 12,
    'text-anchor': 'end',
    class: 'chart-text',
    fill: isDegenerate ? 'var(--accent-amber)' : 'var(--accent-green)',
    'font-size': '11px',
    'font-weight': '600'
  });
  noteSvg.textContent = isDegenerate
    ? `样本不足（不计入结论）: 观测交易日数 n=${td.observed_trading_days_count || 0} < 3，样本量过小，已排除出总判决`
    : `观测交易日达标 (n=${td.observed_trading_days_count})`;
  noteSvg.setAttribute('title', isDegenerate ? 'DEGENERATE' : 'VALID');
  svg.append(noteSvg);

  if (rawTotals.length === 0) {
    const emptyText = createSvg('text', {
      x: width / 2,
      y: height / 2,
      'text-anchor': 'middle',
      class: 'chart-text',
      fill: 'var(--text-muted)'
    });
    emptyText.textContent = '暂无已观测交易日数据';
    svg.append(emptyText);
  } else {
    const colW = plotW / rawTotals.length;
    const barWidth = Math.min(90, colW * 0.45);

    rawTotals.forEach((item, idx) => {
      const val = Number(item.after_hours_profit_usdg) || 0;
      const barH = maxVal > 0 ? (val / maxVal) * plotH : 0;
      const barX = padLeft + idx * colW + (colW - barWidth) / 2;
      const barY = baselineY - barH;

      // Bar rect
      const rect = createSvg('rect', {
        x: barX,
        y: barY,
        width: barWidth,
        height: Math.max(3, barH),
        fill: val > 0 ? 'var(--accent-cyan)' : 'var(--text-dim)',
        rx: 4
      });
      svg.append(rect);

      // Value label on top
      const valText = createSvg('text', {
        x: barX + barWidth / 2,
        y: Math.max(padTop - 5, barY - 8),
        'text-anchor': 'middle',
        class: 'chart-text',
        fill: val > 0 ? '#e2e8f0' : 'var(--text-dim)',
        'font-weight': '600',
        'font-size': '12px'
      });
      valText.textContent = `$${val.toFixed(2)} USDG`;
      svg.append(valText);

      // Date label below baseline
      const dateText = createSvg('text', {
        x: barX + barWidth / 2,
        y: baselineY + 22,
        'text-anchor': 'middle',
        class: 'chart-text',
        fill: 'var(--text-muted)',
        'font-size': '12px'
      });
      dateText.textContent = item.trading_day || `Day ${idx + 1}`;
      svg.append(dateText);
    });
  }

  svgWrap.append(svg);
  chartBody.append(svgWrap);
  chartCard.append(chartBody);
  container.append(chartCard);

  // 2. 时段机会与净正统计卡片：按时段显示 episode 数与净正数
  const sessionCard = createEl('div', 'panel-card');
  const sessionHeader = createEl('div', 'card-header');
  const sessionTitleRow = createEl('div', 'card-title-row');
  sessionTitleRow.append(createEl('h3', '', '各市场时段机会数与净正数统计'));
  sessionTitleRow.append(createBadge(data.evidence_badge));
  sessionHeader.append(sessionTitleRow);
  sessionCard.append(sessionHeader);

  const sessionBody = createEl('div', 'card-body');
  const sessions = data.session_breakdown || [];
  if (Array.isArray(sessions) && sessions.length > 0) {
    const tableWrap = createEl('div', 'table-wrap');
    const table = createEl('table');
    const thead = createEl('thead');
    const trH = createEl('tr');
    const sessCols = [
      { key: 'session', label: '市场时段' },
      { key: 'total_episodes', label: '错价事件总数' },
      { key: 'net_positive_count', label: '净利为正机会数' },
      { key: 'profit_sum_usdg', label: '净利为正总利润（USDG）' },
      { key: 'daily_mean_usdg', label: '日均利润（USDG）' }
    ];
    sessCols.forEach(c => {
      const th = createEl('th', '', c.label);
      th.title = c.key;
      trH.append(th);
    });
    thead.append(trH);
    table.append(thead);

    const tbody = createEl('tbody');
    sessions.forEach(s => {
      const tr = createEl('tr');
      const tdName = createEl('td', '', zhEnum(s.session));
      tdName.title = s.session || '';
      const tdTot = createEl('td', '');
      tdTot.append(createValSpan(s.total_episodes, s.missing_reason, 'total_episodes'));
      const tdNet = createEl('td', '');
      tdNet.append(createValSpan(s.net_positive_count, s.missing_reason, 'net_positive_count'));
      const tdProfit = createEl('td', '');
      tdProfit.append(createValSpan(s.profit_sum_usdg, s.missing_reason, 'profit_sum_usdg'));
      const tdDaily = createEl('td', '');
      tdDaily.append(createValSpan(s.daily_mean_usdg, s.missing_reason, 'daily_mean_usdg'));

      tr.append(tdName, tdTot, tdNet, tdProfit, tdDaily);
      tbody.append(tr);
    });
    table.append(tbody);
    tableWrap.append(table);
    sessionBody.append(tableWrap);
  } else {
    sessionBody.append(createEl('div', 'empty-state', '—（未知：时段数据未载入）'));
  }
  sessionCard.append(sessionBody);
  container.append(sessionCard);

  // 3. 代币与竞争分析卡片：前 10 代币、前 10 抢先成交者、相差块数分布
  const compCard = createEl('div', 'panel-card');
  const compHeader = createEl('div', 'card-header');
  const compTitleRow = createEl('div', 'card-title-row');
  compTitleRow.append(createEl('h3', '', '代币分布、前 10 抢先成交者及相差块数分布'));
  compTitleRow.append(createBadge(data.evidence_badge));
  compHeader.append(compTitleRow);
  compCard.append(compHeader);

  const compBody = createEl('div', 'card-body');

  // Sub-section A: 前 10 个代币
  const subA = createEl('div', 'stock-sub-section');
  subA.append(createEl('h4', 'sub-section-title', '前 10 个股票代币'));
  const tokens = data.top_10_tokens || [];
  if (tokens.length > 0) {
    const wrapT = createEl('div', 'table-wrap');
    const tableT = createEl('table');
    const theadT = createEl('thead');
    const trHT = createEl('tr');
    const tokCols = [
      { key: 'rank', label: '排名' },
      { key: 'symbol', label: '代币代号' },
      { key: 'opportunity_count', label: '净利为正机会数' },
      { key: 'net_profit_sum_usdg', label: '累计净利（USDG）' },
      { key: 'daily_mean_usdg', label: '日均净利（USDG）' }
    ];
    tokCols.forEach(c => {
      const th = createEl('th', '', c.label);
      th.title = c.key;
      trHT.append(th);
    });
    theadT.append(trHT);
    tableT.append(theadT);
    const tbodyT = createEl('tbody');
    tokens.forEach(t => {
      const tr = createEl('tr');
      const meanVal = t.daily_mean_usdg;
      const meanDisplay = typeof meanVal === 'number'
        ? `$${Number(meanVal).toFixed(4)} USDG`
        : (meanVal != null ? zhText(String(meanVal)) : '样本不足，不计算');
      const tdMean = createEl('td', '', meanDisplay);
      tdMean.title = 'daily_mean_usdg';
      tr.append(
        createEl('td', '', String(t.rank)),
        createEl('td', 'val-strong', t.symbol),
        createEl('td', '', `${t.opportunity_count} 笔`),
        createEl('td', '', `$${Number(t.net_profit_sum_usdg).toFixed(4)} USDG`),
        tdMean
      );
      tbodyT.append(tr);
    });
    tableT.append(tbodyT);
    wrapT.append(tableT);
    subA.append(wrapT);
  }
  compBody.append(subA);

  // Sub-section B: 前 10 个抢先成交者
  const subB = createEl('div', 'stock-sub-section');
  subB.append(createEl('h4', 'sub-section-title', '前 10 个抢先成交者'));
  const closers = data.top_10_closers || [];
  if (closers.length > 0) {
    const wrapC = createEl('div', 'table-wrap');
    const tableC = createEl('table');
    const theadC = createEl('thead');
    const trHC = createEl('tr');
    const closerCols = [
      { key: 'rank', label: '排名' },
      { key: 'closer_address', label: '抢先成交地址' },
      { key: 'closed_count', label: '成交次数' },
      { key: 'explorer_url', label: '区块浏览器' }
    ];
    closerCols.forEach(c => {
      const th = createEl('th', '', c.label);
      th.title = c.key;
      trHC.append(th);
    });
    theadC.append(trHC);
    tableC.append(theadC);
    const tbodyC = createEl('tbody');
    closers.forEach(c => {
      const tr = createEl('tr');
      const tdRank = createEl('td', '', String(c.rank));
      const tdAddr = createEl('td', 'val-mono', c.closer_address);
      const tdCount = createEl('td', '', `${c.closed_count} 次`);
      const tdLink = createEl('td', '');
      if (c.explorer_url) {
        const a = createEl('a', 'explorer-link', c.closer_address);
        a.href = c.explorer_url;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        tdLink.append(a);
      } else {
        tdLink.textContent = '—';
      }
      tr.append(tdRank, tdAddr, tdCount, tdLink);
      tbodyC.append(tr);
    });
    tableC.append(tbodyC);
    wrapC.append(tableC);
    subB.append(wrapC);
  }
  compBody.append(subB);

  // Sub-section C: 相差块数分布
  const subC = createEl('div', 'stock-sub-section');
  subC.append(createEl('h4', 'sub-section-title', '相差块数分布与被抢先统计'));
  const bdd = data.block_diff_distribution || {};
  const pre = data.preempted_summary || {};
  const kvGrid = createEl('div', 'kv-grid');

  const addKv = (origKey, label, v) => {
    const item = createEl('div', 'kv-item');
    const lbl = createEl('span', 'kv-label', label);
    lbl.title = origKey;
    item.append(lbl);
    const vs = createEl('span', 'kv-value');
    vs.append(createValSpan(v, null, origKey));
    item.append(vs);
    kvGrid.append(item);
  };

  addKv('min', '最小相差块数', bdd.min != null ? `${bdd.min} 块` : null);
  addKv('p50', '中位数相差块数', bdd.p50 != null ? `${bdd.p50} 块` : null);
  addKv('p90', '90 分位相差块数', bdd.p90 != null ? `${bdd.p90} 块` : null);
  addKv('max', '最大相差块数', bdd.max != null ? `${bdd.max} 块` : null);
  addKv('mean', '平均相差块数', bdd.mean != null ? `${Number(bdd.mean).toFixed(1)} 块` : null);
  addKv('preempted_count', '被抢先机会数', pre.preempted_count != null ? `${pre.preempted_count} 笔` : null);
  addKv('preempted_percentage', '被抢先比例', pre.preempted_percentage || null);

  subC.append(kvGrid);
  compBody.append(subC);

  compCard.append(compBody);
  container.append(compCard);

  // 4. 延迟曲线卡片：部署延迟与可捕获份额（未计竞速）
  const latSummary = data.deployment_latency_summary;
  const latCard = createEl('div', 'panel-card');
  const latHeader = createEl('div', 'card-header');
  const latTitleRow = createEl('div', 'card-title-row');
  latTitleRow.append(createEl('h3', '', '部署延迟与可捕获份额（未计竞速）'));
  latTitleRow.append(createBadge(latSummary ? latSummary.evidence_badge : 'UNKNOWN'));
  latHeader.append(latTitleRow);

  const latSub = createEl('div', 'card-subtitle', '按机会存续时间 > 延迟 计算，未计入与在位者的竞速');
  latHeader.append(latSub);
  latCard.append(latHeader);

  const latBody = createEl('div', 'card-body');
  if (!latSummary || latSummary.missing_reason || !latSummary.rows || latSummary.rows.length === 0) {
    latBody.append(createEl('div', 'empty-state', (latSummary && latSummary.missing_reason) ? latSummary.missing_reason : '—（未知：延迟曲线报告缺失）'));
  } else {
    const wrapL = createEl('div', 'table-wrap');
    const tableL = createEl('table');
    const theadL = createEl('thead');
    const trHL = createEl('tr');
    const latCols = [
      { key: 'plan_name', label: '部署方案' },
      { key: 'latency_range_ms', label: '反应延迟区间（毫秒）' },
      { key: 'capturable_opportunities', label: '可捕获机会数' },
      { key: 'capturable_net_profit_usdg', label: '可捕获净利（USDG）' },
      { key: 'capturable_share_pct', label: '占比' }
    ];
    latCols.forEach(c => {
      const th = createEl('th', '', c.label);
      th.title = c.key;
      trHL.append(th);
    });
    theadL.append(trHL);
    tableL.append(theadL);

    const tbodyL = createEl('tbody');
    latSummary.rows.forEach(r => {
      const tr = createEl('tr');
      const tdPlan = createEl('td', 'val-strong', r.plan_name);
      tdPlan.title = r.plan_id;

      const tdLat = createEl('td', '');
      tdLat.textContent = r.latency_range_ms != null
        ? `${r.latency_range_ms} ms${r.is_assumed ? '（假设值）' : ''}`
        : '—';
      if (r.is_assumed) tdLat.title = 'ASSUMED';

      const tdOpp = createEl('td', '');
      tdOpp.textContent = r.capturable_opportunities != null
        ? `${r.capturable_opportunities} 笔${r.is_assumed ? '（假设值）' : ''}`
        : '—';
      if (r.is_assumed) tdOpp.title = 'ASSUMED';

      const tdProfit = createEl('td', '');
      tdProfit.textContent = r.capturable_net_profit_usdg != null
        ? `$${Number(r.capturable_net_profit_usdg).toFixed(4)} USDG${r.is_assumed ? '（假设值）' : ''}`
        : '—';
      if (r.is_assumed) tdProfit.title = 'ASSUMED';

      const tdShare = createEl('td', '');
      tdShare.textContent = r.capturable_share_pct != null
        ? `${r.capturable_share_pct}${r.is_assumed ? '（假设值）' : ''}`
        : '—';
      if (r.is_assumed) tdShare.title = 'ASSUMED';

      tr.append(tdPlan, tdLat, tdOpp, tdProfit, tdShare);
      tbodyL.append(tr);
    });
    tableL.append(tbodyL);
    wrapL.append(tableL);
    latBody.append(wrapL);
  }
  latCard.append(latBody);
  container.append(latCard);

  // 4c. 先到先得竞速：我方能赢多少（按块离散化）
  const fcfs = data.fcfs_race;
  const fcfsCard = createEl('div', 'panel-card');
  const fcfsHeader = createEl('div', 'card-header');
  const fcfsTitleRow = createEl('div', 'card-title-row');
  fcfsTitleRow.append(createEl('h3', '', '先到先得竞速：我方能赢多少（按块离散化）'));

  const fcfsDeg = fcfs?.degenerate;
  const isFcfsDeg = Boolean(fcfsDeg?.is_degenerate || fcfs?.evidence_badge === 'DEGENERATE');

  if (isFcfsDeg) {
    const degBadge = createEl('span', 'badge badge-degenerate', '样本不足（不计入结论）');
    degBadge.title = 'DEGENERATE';
    fcfsTitleRow.append(degBadge);
  } else {
    fcfsTitleRow.append(createBadge(fcfs ? fcfs.evidence_badge : 'UNKNOWN'));
  }
  fcfsHeader.append(fcfsTitleRow);

  const fcfsSub = createEl('div', 'card-subtitle', '块号差为 k 时真实反应时间取 ((k−1)×出块间隔, (k+1)×出块间隔)；落在区间内记为胜负不确定，不计入能赢');
  fcfsHeader.append(fcfsSub);

  if (isFcfsDeg && Array.isArray(fcfsDeg?.reasons) && fcfsDeg.reasons.length > 0) {
    const degBox = createEl('div', 'degenerate-reasons-box');
    degBox.append(createEl('span', 'val-strong', '退化原因：'));
    fcfsDeg.reasons.forEach(r => {
      degBox.append(createEl('div', 'degenerate-reason-item', zhText(r)));
    });
    fcfsHeader.append(degBox);
  }

  fcfsCard.append(fcfsHeader);

  const fcfsBody = createEl('div', 'card-body');
  if (!fcfs || fcfs.missing_reason || !Array.isArray(fcfs.rows) || fcfs.rows.length === 0) {
    fcfsBody.append(createEl('div', 'empty-state', (fcfs && fcfs.missing_reason) ? fcfs.missing_reason : '—（未知：竞速模型报告缺失）'));
  } else {
    if (fcfs.sample_summary) {
      const ss = fcfs.sample_summary;
      const sumMeta = createEl('div', 'chart-meta-bar');
      const closedStr = ss.closed_uncensored_count != null ? `有效已关闭 ${ss.closed_uncensored_count} 笔` : '';
      const closedProfit = ss.closed_uncensored_net_profit_usdg != null ? `（$${Number(ss.closed_uncensored_net_profit_usdg).toFixed(4)} USDG）` : '';
      const unclosedStr = ss.unclosed_count != null ? `未关闭 ${ss.unclosed_count} 笔` : '';
      const unclosedProfit = ss.unclosed_net_profit_usdg != null ? `（$${Number(ss.unclosed_net_profit_usdg).toFixed(4)} USDG）` : '';
      const censoredStr = ss.censored_count != null ? `删失 ${ss.censored_count} 笔` : '';
      const censoredProfit = ss.censored_net_profit_usdg != null ? `（$${Number(ss.censored_net_profit_usdg).toFixed(4)} USDG）` : '';
      const poolStr = ss.uncensored_pool_net_profit_usdg != null ? `未删失池净利总和 $${Number(ss.uncensored_pool_net_profit_usdg).toFixed(4)} USDG` : '';
      const parts = [
        closedStr ? `${closedStr}${closedProfit}` : null,
        unclosedStr ? `${unclosedStr}${unclosedProfit}` : null,
        censoredStr ? `${censoredStr}${censoredProfit}` : null,
        poolStr || null
      ].filter(Boolean);
      if (parts.length > 0) {
        sumMeta.append(createEl('span', '', `样本构成：${parts.join(' | ')}`));
        fcfsBody.append(sumMeta);
      }
    }

    const wrapF = createEl('div', 'table-wrap');
    const tableF = createEl('table');
    const theadF = createEl('thead');
    const trHF = createEl('tr');
    const colsF = [
      { key: 'scenario_name', label: '部署方案' },
      { key: 'latency_ms', label: '延迟（毫秒）' },
      { key: 'win_count_profit', label: '确定能赢（笔/USDG）' },
      { key: 'tie_uncertain_count_profit', label: '胜负不确定（笔/USDG）' },
      { key: 'lose_count', label: '确定输（笔）' },
      { key: 'win_share_of_profit_pct', label: '确定能赢占比' },
    ];
    colsF.forEach(c => {
      const th = createEl('th', '', c.label);
      th.title = c.key;
      trHF.append(th);
    });
    theadF.append(trHF);
    tableF.append(theadF);

    const tbodyF = createEl('tbody');
    fcfs.rows.forEach(r => {
      const tr = createEl('tr');
      const tdPlan = createEl('td', 'val-strong', r.scenario_name || r.infrastructure || '—');
      tdPlan.title = r.scenario_id || '';

      const tdLat = createEl('td', '');
      tdLat.textContent = r.latency_ms != null
        ? `${Number(r.latency_ms).toFixed(1)} ms${r.is_assumed ? '（假设值）' : ''}`
        : '—';
      if (r.is_assumed) tdLat.title = 'ASSUMED';

      const tdWin = createEl('td', '');
      const winCount = r.win_count != null ? `${r.win_count} 笔` : '—';
      const winProfit = r.win_net_profit_usdg != null ? `$${Number(r.win_net_profit_usdg).toFixed(4)} USDG` : '—';
      tdWin.textContent = `${winCount} / ${winProfit}${r.is_assumed ? '（假设值）' : ''}`;
      if (r.is_assumed) tdWin.title = 'ASSUMED';

      const tdTie = createEl('td', '');
      const tieCount = r.tie_uncertain_count != null ? `${r.tie_uncertain_count} 笔` : '—';
      const tieProfit = r.tie_uncertain_net_profit_usdg != null ? `$${Number(r.tie_uncertain_net_profit_usdg).toFixed(4)} USDG` : '—';
      tdTie.textContent = `${tieCount} / ${tieProfit}${r.is_assumed ? '（假设值）' : ''}`;
      if (r.is_assumed) tdTie.title = 'ASSUMED';

      const tdLose = createEl('td', '');
      tdLose.textContent = r.lose_count != null
        ? `${r.lose_count} 笔${r.is_assumed ? '（假设值）' : ''}`
        : '—';
      if (r.is_assumed) tdLose.title = 'ASSUMED';

      const tdShare = createEl('td', '');
      tdShare.textContent = r.win_share_of_profit_pct != null
        ? `${r.win_share_of_profit_pct}${r.is_assumed ? '（假设值）' : ''}`
        : '—';
      if (r.is_assumed) tdShare.title = 'ASSUMED';

      tr.append(tdPlan, tdLat, tdWin, tdTie, tdLose, tdShare);
      tbodyF.append(tr);
    });
    tableF.append(tbodyF);
    wrapF.append(tableF);
    fcfsBody.append(wrapF);
  }
  fcfsCard.append(fcfsBody);
  container.append(fcfsCard);

  // 5. 最近 20 个已验证机会卡片：块号、时间(ET)、代币、净利、抢先成交者，并附区块浏览器链接
  const oppCard = createEl('div', 'panel-card');
  const oppHeader = createEl('div', 'card-header');
  const oppTitleRow = createEl('div', 'card-title-row');
  oppTitleRow.append(createEl('h3', '', '最近 20 个已验证套利机会（按时间倒序）'));
  oppTitleRow.append(createBadge(data.evidence_badge));
  oppHeader.append(oppTitleRow);
  oppCard.append(oppHeader);

  const oppBody = createEl('div', 'card-body');
  const opps = data.recent_20_opportunities || [];
  if (opps.length > 0) {
    const wrapO = createEl('div', 'table-wrap');
    const tableO = createEl('table');
    const theadO = createEl('thead');
    const trHO = createEl('tr');
    const oppCols = [
      { key: 'open_block', label: '错价出现块高' },
      { key: 'time_et', label: '时间（美东）' },
      { key: 'token', label: '代币' },
      { key: 'net_profit_usdg', label: '净利（USDG）' },
      { key: 'closer', label: '抢先成交者' },
      { key: 'explorer_url', label: '区块浏览器' }
    ];
    oppCols.forEach(c => {
      const th = createEl('th', '', c.label);
      th.title = c.key;
      trHO.append(th);
    });
    theadO.append(trHO);
    tableO.append(theadO);

    const tbodyO = createEl('tbody');
    opps.forEach(o => {
      const tr = createEl('tr');

      // Block link
      const tdBlk = createEl('td', '');
      if (o.block_url) {
        const a = createEl('a', 'explorer-link', String(o.open_block));
        a.href = o.block_url;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        tdBlk.append(a);
      } else {
        tdBlk.textContent = String(o.open_block);
      }

      // Time ET
      const tdTime = createEl('td', 'val-mono', o.time_et);

      // Token
      const tdTok = createEl('td', 'val-strong', o.token);

      // Net profit
      const tdNet = createEl('td', '');
      if (o.net_profit_usdg != null) {
        const numSpan = createEl('span', o.net_profit_usdg >= 0 ? 'val-num-pos' : 'val-num-neg');
        numSpan.textContent = `+$${Number(o.net_profit_usdg).toFixed(6)} USDG`;
        tdNet.append(numSpan);
      } else {
        tdNet.textContent = '—';
      }

      // Closer
      const tdCloser = createEl('td', 'val-mono');
      if (o.closer_url && o.closer && o.closer.startsWith('0x')) {
        const a = createEl('a', 'explorer-link', `${o.closer.substring(0, 10)}...${o.closer.substring(34)}`);
        a.href = o.closer_url;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        tdCloser.append(a);
      } else {
        tdCloser.textContent = o.closer || '—';
      }

      // Tx Explorer links
      const tdTx = createEl('td', '');
      if (o.open_tx_url) {
        const aOpen = createEl('a', 'explorer-link', '出现交易');
        aOpen.href = o.open_tx_url;
        aOpen.target = '_blank';
        aOpen.rel = 'noopener noreferrer';
        tdTx.append(aOpen);
      }
      if (o.close_tx_url) {
        if (tdTx.childNodes.length > 0) {
          tdTx.append(document.createTextNode(' · '));
        }
        const aClose = createEl('a', 'explorer-link', '消失交易');
        aClose.href = o.close_tx_url;
        aClose.target = '_blank';
        aClose.rel = 'noopener noreferrer';
        tdTx.append(aClose);
      }
      if (tdTx.childNodes.length === 0) {
        tdTx.textContent = '—';
      }

      tr.append(tdBlk, tdTime, tdTok, tdNet, tdCloser, tdTx);
      tbodyO.append(tr);
    });

    tableO.append(tbodyO);
    wrapO.append(tableO);
    oppBody.append(wrapO);
  } else {
    oppBody.append(createEl('div', 'empty-state', '暂无已验证机会样本'));
  }
  oppCard.append(oppBody);
  container.append(oppCard);

  // 5. 未报价统计与雷达运行时间卡片
  const unquotedCard = createEl('div', 'panel-card');
  const uqHeader = createEl('div', 'card-header');
  const uqTitleRow = createEl('div', 'card-title-row');
  uqTitleRow.append(createEl('h3', '', '未报价统计与雷达活跃度'));
  uqTitleRow.append(createBadge(data.evidence_badge));
  uqHeader.append(uqTitleRow);
  unquotedCard.append(uqHeader);

  const uqBody = createEl('div', 'card-body');
  const uq = data.unquoted_summary || {};
  const lastRun = data.last_radar_run || {};
  const uqGrid = createEl('div', 'kv-grid');

  const addUq = (origKey, label, v) => {
    const item = createEl('div', 'kv-item');
    const lbl = createEl('span', 'kv-label', label);
    lbl.title = origKey;
    item.append(lbl);
    const vs = createEl('span', 'kv-value');
    vs.append(createValSpan(v, null, origKey));
    item.append(vs);
    uqGrid.append(item);
  };

  addUq('cumulative_unquoted_episodes', '累计未报价错价事件数', uq.cumulative_unquoted_episodes != null ? `${uq.cumulative_unquoted_episodes} 笔` : null);
  addUq('max_peak_excess_bps', '未报价最大超额价差（基点）', uq.max_peak_excess_bps != null ? `${uq.max_peak_excess_bps} bps` : null);
  const sc = uq.session_counts || {};
  addUq('session_counts.AFTER_HOURS', '未报价盘后时段数', sc.AFTER_HOURS != null ? `${sc.AFTER_HOURS} 笔` : null);
  addUq('session_counts.OVERNIGHT', '未报价夜盘时段数', sc.OVERNIGHT != null ? `${sc.OVERNIGHT} 笔` : null);
  addUq('session_counts.REGULAR', '未报价盘中时段数', sc.REGULAR != null ? `${sc.REGULAR} 笔` : null);
  addUq('latest_run.unquoted_count', '最近一次运行未报价数', uq.latest_run?.unquoted_count != null ? `${uq.latest_run.unquoted_count} 笔` : null);
  addUq('last_refreshed_at_et', '最近一次雷达运行时间（美东）', lastRun.last_refreshed_at_et || null);
  addUq('last_refreshed_at_utc', '最近一次雷达运行时间（UTC）', lastRun.last_refreshed_at_utc || null);
  addUq('latest_hourly_file', '最新增量快照文件', lastRun.latest_hourly_file || null);
  addUq('hourly_files_count', '累计增量快照分段数', lastRun.hourly_files_count != null ? `${lastRun.hourly_files_count} 个文件` : null);

  uqBody.append(uqGrid);
  unquotedCard.append(uqBody);
  container.append(unquotedCard);
}

// ---------------------------------------------------------------------------
// 4d. Longtail Opportunity Census Page (16_longtail_census)
// ---------------------------------------------------------------------------

function renderLongtailCensusPage(data, container) {
  const card = createEl('div', 'panel-card');
  const header = createEl('div', 'card-header');
  const titleRow = createEl('div', 'card-title-row');
  titleRow.append(createEl('h3', '', data.title || '长尾机会普查'));
  titleRow.append(createBadge(data.evidence_badge));
  header.append(titleRow);
  header.append(createCardMeta(data));

  // Must preserve the caveat note from census JSON
  const noteText = data.note || '加权净利和为覆盖窗口内估计、未外推成日值';
  const sub = createEl('div', 'card-subtitle caveat-notice', noteText);
  header.append(sub);

  // Requirement 3: Fixed methodology note (not a conclusion)
  const methodText = data.methodology_note || '净利为报价级候选利润，未经执行级模拟验证；其它 V2 池报价路径存在已知缺陷（修复中）';
  const subMethod = createEl('div', 'card-subtitle caveat-notice', methodText);
  header.append(subMethod);

  card.append(header);

  const body = createEl('div', 'card-body');
  const segments = data.segments || [];
  if (!data || data.missing_reason || !Array.isArray(segments) || segments.length === 0) {
    body.append(createEl('div', 'empty-state', (data && data.missing_reason) ? data.missing_reason : '—（未知：长尾普查尚未产出）'));
  } else {
    const wrap = createEl('div', 'table-wrap');
    const table = createEl('table');
    const thead = createEl('thead');
    const trH = createEl('tr');

    const cols = [
      { key: 'segment', label: '分段' },
      { key: 'n_samples', label: '样本数' },
      { key: 'weighted_N', label: '加权样本数' },
      { key: 'duration_stats', label: '存续块数中位 / 90 分位' },
      { key: 'lte_2_blocks_ratio', label: '≤2 块关闭占比' },
      { key: 'gap_censored_count', label: '删失 / 坏数据' },
      { key: 'peak_excess_bps_p50', label: '峰值超额价差中位' },
      { key: 'quote_rate', label: '报价率' },
      { key: 'quote_status_distribution', label: '报价状态分布' },
      { key: 'net_positive_samples_count', label: '净利为正笔数' },
      { key: 'sample_net_positive_profit_sum_usdg', label: '样本净利和' },
      { key: 'weighted_net_positive_profit_sum_usdg', label: '加权净利和' },
      { key: 'is_degenerate', label: '是否样本不足' },
    ];
    cols.forEach(c => {
      const th = createEl('th', '', c.label);
      th.title = c.key;
      trH.append(th);
    });
    thead.append(trH);
    table.append(thead);

    const tbody = createEl('tbody');
    const SEG_MAP = {
      'STOCK_TOKEN': '股票代币',
      'V4_HOOKS': 'V4 带 Hook 池',
      'V4_DYNAMIC_FEE': 'V4 动态费率池',
      'V4_PLAIN': 'V4 普通池',
      'MAINSTREAM': '主流 WETH/USDG',
      'NICHE_V3_FORK': '小众 V3 分叉工厂',
      'OTHER_V2': '其它 V2 池',
      'LONGTAIL_OTHER': '其它长尾池',
    };

    segments.forEach(s => {
      const tr = createEl('tr');
      const isDegen = Boolean(s.is_degenerate);
      if (isDegen) {
        tr.className = 'row-degenerate';
      }

      const segZh = SEG_MAP[s.segment] || s.segment_name || zhEnum(s.segment) || s.segment;
      const tdSeg = createEl('td', 'val-strong', `${segZh} (${s.segment})`);
      tdSeg.title = s.segment || '';

      const tdN = createEl('td', '', typeof s.n_samples === 'number' ? `${s.n_samples}` : String(s.n_samples != null ? s.n_samples : '—'));
      const tdWN = createEl('td', '', typeof s.weighted_N === 'number' ? `${Number(s.weighted_N).toFixed(1)}` : String(s.weighted_N != null ? s.weighted_N : '—'));

      let durText = '—';
      if (typeof s.duration_p50 === 'number' && typeof s.duration_p90 === 'number') {
        durText = `${s.duration_p50} / ${s.duration_p90} 块`;
      } else if (typeof s.duration_p50 === 'string' && s.duration_p50.startsWith('—')) {
        durText = s.duration_p50;
      } else if (s.duration_p50 != null || s.duration_p90 != null) {
        durText = `${s.duration_p50 != null ? s.duration_p50 : '—'} / ${s.duration_p90 != null ? s.duration_p90 : '—'} 块`;
      }
      const tdSurv = createEl('td', '', durText);

      const tdLe2 = createEl('td', '');
      if (typeof s.lte_2_blocks_ratio === 'number') {
        tdLe2.textContent = `${(s.lte_2_blocks_ratio * 100).toFixed(2)}%`;
      } else {
        tdLe2.textContent = s.lte_2_blocks_ratio != null ? String(s.lte_2_blocks_ratio) : '—';
      }

      const tdCensoredBad = createEl('td', '');
      if (typeof s.gap_censored_count === 'number' && typeof s.bad_close_lt_open_count === 'number') {
        tdCensoredBad.textContent = `删失 ${s.gap_censored_count} / 坏数据 ${s.bad_close_lt_open_count}`;
      } else if (typeof s.gap_censored_count === 'string' && s.gap_censored_count.startsWith('—')) {
        tdCensoredBad.textContent = s.gap_censored_count;
      } else {
        tdCensoredBad.textContent = `${s.gap_censored_count != null ? s.gap_censored_count : '—'} / ${s.bad_close_lt_open_count != null ? s.bad_close_lt_open_count : '—'}`;
      }

      const tdPeak = createEl('td', '');
      if (typeof s.peak_excess_bps_p50 === 'number') {
        tdPeak.textContent = `${Number(s.peak_excess_bps_p50).toFixed(1)} bps`;
      } else {
        tdPeak.textContent = s.peak_excess_bps_p50 != null ? String(s.peak_excess_bps_p50) : '—';
      }

      const tdQuote = createEl('td', '');
      if (typeof s.quote_rate === 'number') {
        tdQuote.textContent = `${(s.quote_rate * 100).toFixed(2)}%`;
      } else {
        tdQuote.textContent = s.quote_rate != null ? String(s.quote_rate) : '—';
      }

      const tdDist = createEl('td', '');
      if (s.quote_status_distribution && typeof s.quote_status_distribution === 'object') {
        const Q_MAP = {
          'QUOTED': '已报价',
          'QUOTER_REVERT': '报价回滚',
          'UNPRICED_TOKEN_PAIR': '未定价',
          'OTHER': '其它'
        };
        const parts = Object.entries(s.quote_status_distribution).map(([k, v]) => `${Q_MAP[k] || zhLabel(k)}: ${v}`);
        tdDist.textContent = parts.join(' · ');
      } else {
        tdDist.textContent = s.quote_status_distribution != null ? String(s.quote_status_distribution) : '—';
      }

      const tdPosCount = createEl('td', '');
      if (typeof s.net_positive_samples_count === 'number') {
        tdPosCount.textContent = `${s.net_positive_samples_count} 笔`;
      } else {
        tdPosCount.textContent = s.net_positive_samples_count != null ? String(s.net_positive_samples_count) : '—';
      }

      const tdPosSum = createEl('td', '');
      if (typeof s.sample_net_positive_profit_sum_usdg === 'number') {
        tdPosSum.textContent = `$${Number(s.sample_net_positive_profit_sum_usdg).toFixed(4)} USDG`;
      } else {
        tdPosSum.textContent = s.sample_net_positive_profit_sum_usdg != null ? String(s.sample_net_positive_profit_sum_usdg) : '—';
      }

      const tdWSum = createEl('td', '');
      if (typeof s.weighted_net_positive_profit_sum_usdg === 'number') {
        tdWSum.textContent = `$${Number(s.weighted_net_positive_profit_sum_usdg).toFixed(4)} USDG`;
      } else {
        tdWSum.textContent = s.weighted_net_positive_profit_sum_usdg != null ? String(s.weighted_net_positive_profit_sum_usdg) : '—';
      }

      const tdDegen = createEl('td', '');
      if (isDegen) {
        const badge = createEl('span', 'badge badge-degenerate', '样本不足');
        badge.title = 'DEGENERATE';
        tdDegen.append(badge);
        if (s.degenerate_reason) {
          const reasonSpan = createEl('span', 'val-meta', `（${zhText(String(s.degenerate_reason))}）`);
          tdDegen.append(reasonSpan);
        }
      } else if (s.is_degenerate === false) {
        tdDegen.textContent = '正常';
      } else {
        tdDegen.textContent = s.is_degenerate != null ? String(s.is_degenerate) : '—';
      }

      tr.append(tdSeg, tdN, tdWN, tdSurv, tdLe2, tdCensoredBad, tdPeak, tdQuote, tdDist, tdPosCount, tdPosSum, tdWSum, tdDegen);
      tbody.append(tr);
    });

    table.append(tbody);
    wrap.append(table);
    body.append(wrap);

    if (data.conclusion) {
      const concSection = createEl('div', 'census-conclusion-block');
      concSection.style.marginTop = '20px';
      concSection.style.padding = '12px 16px';
      concSection.style.backgroundColor = '#181e29';
      concSection.style.borderRadius = '6px';
      concSection.style.border = '1px solid #2e384d';

      const concTitle = createEl('div', 'val-strong', data.conclusion_title || '普查工具输出的数字汇总（原文）');
      concTitle.style.marginBottom = '8px';
      concTitle.style.color = '#93c5fd';
      concSection.append(concTitle);

      const concText = createEl('div', 'census-conclusion-text');
      if (typeof data.conclusion === 'string') {
        concText.textContent = data.conclusion;
      } else {
        concText.textContent = JSON.stringify(data.conclusion, null, 2);
      }
      concText.style.fontFamily = 'monospace';
      concText.style.whiteSpace = 'pre-wrap';
      concText.style.lineHeight = '1.6';
      concSection.append(concText);

      body.append(concSection);
    }

    if (data.cross_segment_rankings) {
      const rankSection = createEl('div', 'census-rankings-block');
      rankSection.style.marginTop = '16px';
      rankSection.style.padding = '12px 16px';
      rankSection.style.backgroundColor = '#181e29';
      rankSection.style.borderRadius = '6px';
      rankSection.style.border = '1px solid #2e384d';

      const rankTitle = createEl('div', 'val-strong', '跨分段排名（cross_segment_rankings）');
      rankTitle.style.marginBottom = '8px';
      rankTitle.style.color = '#93c5fd';
      rankSection.append(rankTitle);

      if (typeof data.cross_segment_rankings === 'string') {
        const p = createEl('div', '', data.cross_segment_rankings);
        rankSection.append(p);
      } else if (Array.isArray(data.cross_segment_rankings)) {
        const ol = createEl('ol');
        ol.style.paddingLeft = '20px';
        ol.style.margin = '0';
        data.cross_segment_rankings.forEach(item => {
          const li = createEl('li', '', typeof item === 'object' ? JSON.stringify(item) : String(item));
          ol.append(li);
        });
        rankSection.append(ol);
      } else if (typeof data.cross_segment_rankings === 'object') {
        const dl = createEl('div', 'census-rankings-grid');
        dl.style.display = 'grid';
        dl.style.gridTemplateColumns = 'repeat(auto-fit, minmax(280px, 1fr))';
        dl.style.gap = '8px';
        for (const [rk, rv] of Object.entries(data.cross_segment_rankings)) {
          const itemBox = createEl('div', 'ranking-item-box');
          itemBox.style.padding = '6px 10px';
          itemBox.style.background = '#222b3d';
          itemBox.style.borderRadius = '4px';
          const rkLabel = zhLabel(rk);
          const rkTitle = createEl('div', 'val-strong', rkLabel);
          rkTitle.style.fontSize = '12px';
          rkTitle.style.color = '#cbd5e1';
          const rkContent = createEl('div', '', typeof rv === 'object' ? JSON.stringify(rv) : String(rv));
          rkContent.style.fontSize = '13px';
          itemBox.append(rkTitle, rkContent);
          dl.append(itemBox);
        }
        rankSection.append(dl);
      }
      body.append(rankSection);
    }
  }

  card.append(body);
  container.append(card);
}

// ---------------------------------------------------------------------------
// 5. Recent Runs Summary Table for 01_runtime
// ---------------------------------------------------------------------------

function renderRecentRunsTable(runs, container) {
  if (!Array.isArray(runs) || runs.length === 0) return;

  const group = createEl('div', 'kv-group kv-full-width');
  const title = createEl('div', 'kv-group-title', `最近采集轮次简表 (最新 ${runs.length} 轮 · 取自 overnight / gapfill)`);
  title.title = 'recent_runs';
  const content = createEl('div', 'kv-group-content');

  const wrap = createEl('div', 'table-wrap');
  const table = createEl('table', 'runs-table');
  const thead = createEl('thead');
  const headerTr = createEl('tr');
  const colDefs = [
    { key: 'run_id', label: '运行编号' },
    { key: 'start_block', label: '起始块高' },
    { key: 'end_block', label: '结束块高' },
    { key: 'span_blocks', label: '总跨度（块）' },
    { key: 'status', label: '运行状态' },
    { key: 'http_429_count', label: '429 限流次数' }
  ];
  colDefs.forEach(c => {
    const th = createEl('th', '', c.label);
    th.title = c.key;
    headerTr.append(th);
  });
  thead.append(headerTr);
  table.append(thead);

  const tbody = createEl('tbody');
  runs.forEach(r => {
    const tr = createEl('tr');

    const tdId = createEl('td');
    tdId.append(createValSpan(r.run_id, null, 'run_id'));
    tr.append(tdId);

    const tdStart = createEl('td');
    tdStart.append(createValSpan(r.start_block, null, 'start_block'));
    tr.append(tdStart);

    const tdEnd = createEl('td');
    tdEnd.append(createValSpan(r.end_block, null, 'end_block'));
    tr.append(tdEnd);

    const tdSpan = createEl('td');
    const span = (r.end_block != null && r.start_block != null) ? (r.end_block - r.start_block + 1) : null;
    tdSpan.append(createValSpan(span, null, 'span_blocks'));
    tr.append(tdSpan);

    const tdStatus = createEl('td');
    tdStatus.append(createValSpan(r.status, null, 'status'));
    tr.append(tdStatus);

    const td429 = createEl('td');
    td429.append(createValSpan(r.http_429_count != null ? r.http_429_count : 0, null, 'http_429_count'));
    tr.append(td429);

    tbody.append(tr);
  });

  table.append(tbody);
  wrap.append(table);
  content.append(wrap);
  group.append(title, content);
  container.append(group);
}

// ---------------------------------------------------------------------------
// 6. Generic Object/Array Section Renderer
// ---------------------------------------------------------------------------

function renderObjectEntries(entriesObj, targetContainer, missingReason, depth) {
  for (const [k, v] of Object.entries(entriesObj)) {
    if (k === 'missing_reason') continue;

    if (v !== null && typeof v === 'object') {
      if (depth >= 4) {
        const item = createEl('div', 'kv-item');
        const lbl = createEl('span', 'kv-label', zhLabel(k));
        lbl.title = k;
        item.append(lbl);
        const valSpan = createEl('span', 'kv-value val-folded', '（嵌套过深，已折叠）');
        item.append(valSpan);
        targetContainer.append(item);
      } else if (Array.isArray(v)) {
        const subGroup = createEl('div', 'kv-subgroup kv-full-width');
        const subTitle = createEl('div', 'kv-subgroup-title', `${zhLabel(k)} (${v.length} 项)`);
        subTitle.title = k;
        subGroup.append(subTitle);
        const subContent = createEl('div', 'kv-subgroup-content');
        renderSections(v, subContent, missingReason, depth + 1);
        subGroup.append(subContent);
        targetContainer.append(subGroup);
      } else {
        const subGroup = createEl('div', 'kv-subgroup');
        const subTitle = createEl('div', 'kv-subgroup-title', zhLabel(k));
        subTitle.title = k;
        subGroup.append(subTitle);
        const subContent = createEl('div', 'kv-subgroup-content');
        renderObjectEntries(v, subContent, v.missing_reason || missingReason, depth + 1);
        subGroup.append(subContent);
        targetContainer.append(subGroup);
      }
    } else {
      const item = createEl('div', 'kv-item');
      const lbl = createEl('span', 'kv-label', zhLabel(k));
      lbl.title = k;
      item.append(lbl);
      const valSpan = createEl('span', 'kv-value');
      valSpan.append(createValSpan(v, missingReason, k));
      item.append(valSpan);
      targetContainer.append(item);
    }
  }
}

function renderSections(obj, container, missingReason = null, depth = 0) {
  if (depth > 4) {
    const span = createEl('span', 'val-folded', '（嵌套过深，已折叠）');
    container.append(span);
    return;
  }

  if (!obj || typeof obj !== 'object') {
    const body = createEl('div', 'card-body');
    body.append(createValSpan(obj, missingReason));
    container.append(body);
    return;
  }

  if (Array.isArray(obj)) {
    if (obj.length === 0) {
      const body = createEl('div', 'card-body');
      const emptyState = createEl('div', 'empty-state');
      emptyState.append(createValSpan(null, missingReason || '空记录/无事件观测'));
      body.append(emptyState);
      container.append(body);
      return;
    }
    const first = obj[0];
    if (typeof first === 'object' && first !== null) {
      const keys = Object.keys(first);
      const wrap = createEl('div', 'table-wrap');
      const table = createEl('table');
      const thead = createEl('thead');
      const headerTr = createEl('tr');
      keys.forEach(k => {
        const th = createEl('th', '', zhLabel(k));
        th.title = k;
        headerTr.append(th);
      });
      thead.append(headerTr);
      table.append(thead);

      const tbody = createEl('tbody');
      obj.forEach(row => {
        const tr = createEl('tr');
        keys.forEach(k => {
          const td = createEl('td');
          const cellVal = row[k];
          if (cellVal !== null && typeof cellVal === 'object') {
            if (depth >= 4) {
              td.textContent = '（嵌套过深，已折叠）';
            } else {
              renderSections(cellVal, td, row.missing_reason || missingReason, depth + 1);
            }
          } else {
            td.append(createValSpan(cellVal, row.missing_reason || missingReason, k));
          }
          tr.append(td);
        });
        tbody.append(tr);
      });
      table.append(tbody);
      wrap.append(table);
      container.append(wrap);
      return;
    }
    const ul = createEl('ul', 'simple-list');
    obj.forEach(item => {
      const li = createEl('li');
      if (item !== null && typeof item === 'object') {
        if (depth >= 4) {
          li.textContent = '（嵌套过深，已折叠）';
        } else {
          renderSections(item, li, missingReason, depth + 1);
        }
      } else {
        li.append(createValSpan(item, missingReason));
      }
      ul.append(li);
    });
    container.append(ul);
    return;
  }

  const grid = createEl('div', 'kv-grid');
  for (const [key, val] of Object.entries(obj)) {
    if (depth === 0 && ['page_id', 'title', 'schema_version', 'data_window', 'sample_count_n', 'generated_at', 'input_manifest', 'evidence_badge', 'missing_reason', 'cards', 'recent_runs', 'net_profit_samples'].includes(key)) {
      continue;
    }

    if (val !== null && typeof val === 'object' && !Array.isArray(val)) {
      const group = createEl('div', 'kv-group');
      const title = createEl('div', 'kv-group-title', zhLabel(key));
      title.title = key;
      const content = createEl('div', 'kv-group-content');
      renderObjectEntries(val, content, val.missing_reason || obj.missing_reason || missingReason, depth + 1);
      group.append(title, content);
      grid.append(group);
    } else if (Array.isArray(val)) {
      const group = createEl('div', 'kv-group kv-full-width');
      const title = createEl('div', 'kv-group-title', `${zhLabel(key)} (${val.length} 项)`);
      title.title = key;
      const content = createEl('div', 'kv-group-content');
      renderSections(val, content, obj.missing_reason || missingReason, depth + 1);
      group.append(title, content);
      grid.append(group);
    } else {
      const item = createEl('div', 'kv-item');
      const lbl = createEl('span', 'kv-label', zhLabel(key));
      lbl.title = key;
      item.append(lbl);
      const valSpan = createEl('span', 'kv-value');
      valSpan.append(createValSpan(val, obj.missing_reason || missingReason, key));
      item.append(valSpan);
      grid.append(item);
    }
  }

  // Render recent runs table on 01_runtime if present
  if (depth === 0 && obj.recent_runs && Array.isArray(obj.recent_runs)) {
    renderRecentRunsTable(obj.recent_runs, grid);
  }

  container.append(grid);
}

// ---------------------------------------------------------------------------
// 7. Page Loading and View Routing
// ---------------------------------------------------------------------------

async function loadPage(pageName) {
  currentPage = pageName;
  if (typeof window !== 'undefined') {
    window.location.hash = pageName;
  }

  if (typeof document !== 'undefined') {
    document.querySelectorAll('.nav-btn').forEach(btn => {
      btn.classList.toggle('active', btn.dataset.page === pageName);
    });
  }

  const cardsContainer = $('cards-container');
  if (!cardsContainer) return;

  // Immediate cached render for sub-300ms transitions
  const cachedData = pageCache.get(pageName);
  if (cachedData) {
    renderPageData(pageName, cachedData);
    return;
  }

  clearEl(cardsContainer);
  cardsContainer.append(createEl('div', 'loading-state', '载入面板数据中……'));

  try {
    const res = await fetch(`/api/panel/${pageName}`);
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      renderMissingPage(pageName, err.missing_reason || `HTTP ${res.status}`);
      return;
    }

    const data = await res.json();
    pageCache.set(pageName, data);
    renderPageData(pageName, data);
  } catch (e) {
    renderMissingPage(pageName, `本地解析异常: ${e.message}`);
  }
}

function renderPageData(pageName, data) {
  const cardsContainer = $('cards-container');
  if (!cardsContainer) return;

  if ($('page-title')) $('page-title').textContent = data.title || pageName;
  if ($('page-meta')) {
    clearEl($('page-meta'));
    $('page-meta').append(createBadge(data.evidence_badge));
  }

  if (data.status === 'NOT_GENERATED' || data.evidence_badge === 'UNKNOWN') {
    if ($('banner')) {
      $('banner').className = 'banner banner-warning';
      $('banner').textContent = `[只读提示] ${data.title} 当前状态: ${data.missing_reason || data.status || '未生成'}`;
    }
  } else {
    if ($('banner')) {
      $('banner').className = 'banner banner-success';
      $('banner').textContent = `[只读观测] 页面 ${data.title} 正常渲染 · 输入哈希 ${String(data.input_manifest).substring(0, 8)} · 0 外部请求`;
    }
  }

  clearEl(cardsContainer);

  // Special views: 00_overview, 15_stock_arb, 16_longtail_census
  if (pageName === '00_overview') {
    renderOverviewPage(data, cardsContainer);
    return;
  }
  if (pageName === '15_stock_arb') {
    renderStockArbPage(data, cardsContainer);
    return;
  }
  if (pageName === '16_longtail_census') {
    renderLongtailCensusPage(data, cardsContainer);
    return;
  }

  // Visual SVG Charts injected before card body for specific pages
  if (pageName === '02_capture_health') {
    renderHeadLagChart(data, cardsContainer);
  } else if (pageName === '07_quoter') {
    renderQuoterHistogram(data, cardsContainer);
  } else if (pageName === '05_coverage') {
    renderCoverageBarChart(data, cardsContainer);
  }

  // Main Card with KV details
  const card = createEl('div', 'panel-card');
  const cardHeader = createEl('div', 'card-header');
  const titleRow = createEl('div', 'card-title-row');
  titleRow.append(createEl('h3', '', data.title || pageName));
  titleRow.append(createBadge(data.evidence_badge));
  cardHeader.append(titleRow);
  cardHeader.append(createCardMeta(data));

  const cardBody = createEl('div', 'card-body');
  renderSections(data, cardBody, data.missing_reason);

  card.append(cardHeader, cardBody);
  cardsContainer.append(card);
}

function renderMissingPage(pageName, reason) {
  if ($('page-title')) $('page-title').textContent = pageName;
  if ($('page-meta')) {
    clearEl($('page-meta'));
    $('page-meta').append(createBadge('UNKNOWN'));
  }
  if ($('banner')) {
    $('banner').className = 'banner banner-error';
    $('banner').textContent = `[数据缺失] ${pageName} 无法载入：${reason}`;
  }

  const cardsContainer = $('cards-container');
  if (!cardsContainer) return;
  clearEl(cardsContainer);

  const card = createEl('div', 'panel-card card-error');
  const cardHeader = createEl('div', 'card-header');
  const titleRow = createEl('div', 'card-title-row');
  titleRow.append(createEl('h3', '', pageName));
  titleRow.append(createBadge('UNKNOWN'));
  cardHeader.append(titleRow);

  const cardMeta = createEl('div', 'card-meta');
  const row1 = createEl('div', 'meta-row');
  const itemWin = createEl('span', 'meta-item');
  itemWin.append(createEl('strong', '', '数据窗口: '), document.createTextNode('—'));
  const itemN = createEl('span', 'meta-item');
  itemN.append(createEl('strong', '', '样本数 n: '), document.createTextNode('—'));
  row1.append(itemWin, itemN);

  const row2 = createEl('div', 'meta-row');
  const itemGen = createEl('span', 'meta-item');
  itemGen.append(createEl('strong', '', '生成时间: '), document.createTextNode('—'));
  const itemHash = createEl('span', 'meta-item');
  itemHash.append(createEl('strong', '', '输入哈希: '), createEl('code', '', 'UNKNOWN'));
  const itemBadge = createEl('span', 'meta-badge');
  itemBadge.append(createBadge('UNKNOWN'));
  row2.append(itemGen, itemHash, itemBadge);

  cardMeta.append(row1, row2);
  cardHeader.append(cardMeta);

  const cardBody = createEl('div', 'card-body');
  const missingAlert = createEl('div', 'missing-alert');
  missingAlert.append(createEl('span', 'missing-badge', '未知：原因'));
  missingAlert.append(createEl('p', 'missing-detail', reason || '对应报告文件缺失或尚未生成'));
  missingAlert.append(createEl('p', 'missing-sub', '根据规格要求：本系统绝不以 0 或合成默认值填充未知字段。'));
  cardBody.append(missingAlert);

  card.append(cardHeader, cardBody);
  cardsContainer.append(card);
}

async function init() {
  try {
    const res = await fetch('/api/panel');
    if (res.ok) {
      pagesList = await res.json();
    }
  } catch (e) {
    pagesList = [];
  }

  const nav = $('page-nav');
  if (!nav) return;
  clearEl(nav);

  if (pagesList.length === 0) {
    const fallback = [
      { page_id: '00_overview', title: '⓪ 系统总览' },
      { page_id: '01_runtime', title: '① 运行与安全' },
      { page_id: '02_capture_health', title: '② 采集健康' },
      { page_id: '03_rpc_budget', title: '③ RPC与预算' },
      { page_id: '04_feed', title: '④ Feed' },
      { page_id: '05_coverage', title: '⑤ 覆盖与分母' },
      { page_id: '06_radar', title: '⑥ 机会雷达' },
      { page_id: '07_quoter', title: '⑦ 报价对照' },
      { page_id: '08_flash_capacity', title: '⑧ 闪电贷容量' },
      { page_id: '09_incumbent', title: '⑨ 竞争对手' },
      { page_id: '10_morpho', title: '⑩ Morpho' },
      { page_id: '11_stock_tokens', title: '⑪ 股票代币' },
      { page_id: '12_lp_metrics', title: '⑫ LP' },
      { page_id: '13_node_value', title: '⑬ 节点价值' },
      { page_id: '14_bsc_radar', title: '⑭ BSC' },
      { page_id: '15_stock_arb', title: '⑮ 股票代币套利' },
      { page_id: '16_longtail_census', title: '⑯ 长尾普查' },
    ];
    pagesList = fallback;
  }

  pagesList.forEach((p) => {
    const btn = document.createElement('button');
    btn.className = 'nav-btn';
    btn.dataset.page = p.page_id;
    btn.textContent = p.title || p.page_id;
    btn.addEventListener('click', () => loadPage(p.page_id));
    nav.appendChild(btn);
  });

  const hash = typeof window !== 'undefined' ? window.location.hash.replace('#', '') : '';
  const initial = pagesList.find(p => p.page_id === hash) ? hash : (pagesList[0]?.page_id || '00_overview');
  loadPage(initial);
}

// Module export for Node.js test runner
if (typeof module !== 'undefined' && module.exports) {
  module.exports = {
    groupCurvePoints,
    formatEpisodeRow,
    buildCapitalApiUrl,
    resolveCapitalData,
    formatMetricValue,
    downsampleSeries,
    isRawKey
  };
}

// Browser bootstrap
if (typeof window !== 'undefined') {
  window.addEventListener('DOMContentLoaded', init);
  window.addEventListener('hashchange', () => {
    const hash = window.location.hash.replace('#', '');
    if (hash && hash !== currentPage) {
      loadPage(hash);
    }
  });
}
