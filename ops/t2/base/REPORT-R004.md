[DONE] R-004 已落实并复核；T-003b 全历史覆盖仍为 BLOCKED
结论：T-003首轮按现状关闭；旧225–242请求区间保留，不返工台账、不计luna失败、不升级模型。
证据：T-005先验收合并再放行T-003b；统一RpcPool已取得连续341,000块、411 logs、373 tx、38 pair的首版数据。
下一步：全历史/旧factory/完整净利分布仍证据不足；端点恢复后从52003937断点继续，当前不重复失败请求。
待批：免费Blockscout key方案见REPORT-T005；OP等用户更正配置，本次复核无网络调用。

## 顺序、记账与模型纪律

- 已读取INBOX R-004。REPORT-T003首行已按一级裁决关闭，旧二级升级记录保留为历史流水，并由开头明确说明已被R-004覆盖；不再将旧台账缺口计入luna失败次数。
- T-005首次交付 `1b1ce2b4` 通过二级抽核后于merge `c1a8bfa2` 合入，随后才followup正式放行T-003b/T-003c；此前仅准备框架，不提前数据API抓取。R-003必要路由修正 `15ea0fb0` 亦已合入。
- 三级均为既有gpt-6-luna/medium，没有升级模型。旧闲置直连脚本由lint明确阻断，不执行、不为它另开台账返工。
- 后续唯一用量来源为外置 `shared/base_rpc_requests.jsonl` 的begin事件；JSON只是派生快照。实际核读 `tools/t003b_recent_logs.py` 的 `RpcPool.from_env`、统一ledger_path与 `call_with_meta`，没有新增独立直连或另算业务计数。
- 本次命令 `git merge-base --is-ancestor 15ea0fb0... HEAD` 和 `git merge-base --is-ancestor 2ea52ecf... HEAD` 均实际exit0，tracked工作树干净；既有MSGLOG.md/SESSION_ID保留，不删除。

## 机会证据与边界

- 当前91 pair的联合过滤已覆盖 `[52003938,52344937]`，下一待续窗口 `[52002938,52003937]` 未完成。Tenderly退避后仍传输失败；其余公共日志429/健康503、Blockscout TLS EOF均有真实请求记录，不把失败窗口算成功。
- 首版按tx聚类：373 tx中24笔有多条事件，共62条事件属于这些交易；全历史执行者集中度及净利分布仍未证明。已知五pair交易的完整receipt确认原子闪贷本金归还、五vault赎回及真实DEX兑换。
- 定价已有公共archive在同块51666924读取ERC4626转换与Uniswap V3 slot0，未采用当前价格或插值；终块中间价仅作估值对照。native ETH最终归属未知、事件输入与实际Transfer差额未释，最终净利保持unknown，不计入已实现净利分布。
- 官方资料未证明旧LiquidationPairFactory不存在，旧部署/迁移仍证据不足。不能将首版范围称全历史、将空窗口称全体无成交，或从故障判断路线证伪。
