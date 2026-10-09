# N-003 六链研究状态（最新N010：可达净利/设施成本/爆发期权）

N010优先于旧绝对利润闸门：取消100美元/天自动关闭；N009循环候选A正净变动只作参考，不能当我方可达净利。N008六链普通正向入账指标全部作废，不再用于推进或放弃。历史表已保留在ops/t2/nevm/N010/N003_BEFORE_N010_CN.md。

| 链 | N009循环上界USD/天（参考） | 可达净利USD/天 | 执行设施USD/月 | 免费档采集 / 抢到收益 | 净覆盖比（月净利/月成本） | FOMO峰日/中位日30–90天 | 三档分类 | 状态 |
|---|---|---|---|---|---|---|---|---|
| SOL | UNKNOWN，重算中 | UNKNOWN | UNKNOWN | 免费采集已实测 / 可达待证 | UNKNOWN | UNKNOWN | —（证据待齐） | N009_RUNNING / N010_RESEARCH |
| XRPL | UNKNOWN，重算中 | UNKNOWN | UNKNOWN | 免费采集已实测 / 可达待证 | UNKNOWN | UNKNOWN | —（证据待齐） | N009_RUNNING / N010_RESEARCH |
| SEI | UNKNOWN，重算中 | UNKNOWN | UNKNOWN | 免费采集已实测 / 可达待证 | UNKNOWN | UNKNOWN | —（证据待齐） | N009_RUNNING / N010_RESEARCH |
| XLM | UNKNOWN，重算中 | UNKNOWN | UNKNOWN | 免费采集已实测 / 可达待证 | UNKNOWN | UNKNOWN | —（证据待齐） | N009_RUNNING / N010_RESEARCH |
| SUI | UNKNOWN，重算中 | UNKNOWN | UNKNOWN | 免费采集已实测 / 可达待证 | UNKNOWN | UNKNOWN | —（证据待齐） | N009_RUNNING / N010_RESEARCH |
| STRK | UNKNOWN，重算中 | UNKNOWN | UNKNOWN | 免费采集已实测 / 可达待证 | UNKNOWN | UNKNOWN | —（证据待齐） | N009_RUNNING / N010_RESEARCH |

最终分类仅三档：**推进**（已证可达净利覆盖设施成本）、**低成本待命**（低维护成本与爆发期权支撑）、**放弃**（必需高设施费且爆发期权低）；“证据待齐”为处理状态，不是第四分类。每日几十美元也可保留，不能因低于100而放弃。

覆盖比同周期计算：可达日净利×30÷月设施成本。费用0时比值退化，标免费档条件，不制造数值比值或假定已获得收益。公开RPC免费只证明测量数据费0，不证明低延迟执行或我方可达现金流。爆发期权缺30–90天真实套利峰日/中位日则UNKNOWN；DEX成交量不能代替套利收益倍率。

已核实有限证据：

- SEI旧T2c48笔成功减gas合计0.1201191272USD/6h；所有权/失败/tips未知，不是我方可达收益。
- XLM已证单账户3成功+3失败后净1173stroops；覆盖其余赞助候选及总体收益未知，不据小子集判关。
- STRK源8ca78eaa三原始receipt Transfer/FRI fee/Ekubo事件实际复跑exit0。三例净STRK为0.050809707587197053、1.011772480806001053、0.311286741145292521；执行器48候选/131失败的整表仍待循环/定价/完整归因检查，不当可达利润。
- SOL/XRPL旧精确会计问题已记录历史审计；N008宽指标包含普通兑换收入，按N009作废，不用于新分类。

六个N009 agy flash-high仅作循环数据计算，30min有限任务；N010一个agy flash-medium研究任务统一提供成本/可达/FOMO证据。N009工具若仍输出旧UPPER_BOUND_CLOSE/G1_FAILED等字段，按N010作废，仅取有效数值，不自动关闭链。以后通知到达直接更新本表，不重启或追加模型监督。

证据：ops/t2/nevm/N009/DISPATCH_PROOF.txt、STRK-N006-T2-raw-check.log；N010/SPEC.md、N009-OVERRIDE_CN.md、DISPATCH_PROOF.txt。全部只读，无真实交易放行。
