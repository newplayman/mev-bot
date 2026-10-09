[DONE] T-006-S beb0b45b7980825caa55427ba0be97a6a1416996

INBOX 20:42Z 批准已执行：新目录 `/data/taxcache_staging/20261008c/` 上传校验、不覆盖解包，nice19 仅只读 trace/override 补探，实际 `T006_TRACE_PROBE_EXIT=0`、wrapper0。产物仅 staging，没有部署或碰 rh/rhlive、nitro、桥服务、钱包/密钥/真实交易。

## 结果

C缓存路径 `/data/taxcache_staging/20261008c/trace-slots/rh_tax_probe_cache.engine.20261008c.json`，SHA256 `69007d951fdd32e78a586a71867679391f0b3932232f047d1b33a968a0f9fafc`，1524 OK。相对已验收B1471新增53 OK，覆盖33个代币（V3_POOL20、V4_POOLMANAGER33），新增deficit_bps全0。旧1471记录/时间戳/legacy slots均不变，旧key0丢失；probelog SHA256 `0d3e13217a22dd18b0aba626978e4dcb011fb96952f48d27019538c7f9b9891c`。节点实际sha256sum与下载文件本地hash一致，见 `T008-logs/node-cargo-path-check.log` 末两行及 `T006-logs/20261008c/parent-result-summary.json`。

父级实际运行固定B/1471与源码beb规则验收器，exit0、VALID_PARTIAL、violations=[]。三级独立离线复跑亦exit0：`T006-logs/20261008c/parent-actual-cache-validation.json`、`validator-c-vs-b-run.log`、`INDEPENDENT_RESULT_REVIEW_CN.md`。旧85失败输入现在28由B已覆盖、53本轮新增、4未解/跳过。

剩余3失败键都属于token `0x88ad8ddf1e3898412146a534538d418c6f8a9062`，实际均 TAX_PROBE_FAILED / execution reverted: TRANSFER_FAILED（RPC code3）：

- V3_POOL `0x1ffcd75d5c7b8366ea30382889cb750edefc6e25`
- V3_POOL `0x76a993ac31a8e8b87763492ec84822cf7720ea32`
- V4_POOLMANAGER `0x8366a39cc670b4001a1121b8f6a443a643e40951`

另1项零地址native V4 key明确跳过，未伪造token税结果。最早expiry仍 `2026-10-08T18:10:28.472655Z`，TTL86400秒；保留旧时间戳，未给旧结果续期。逐键状态见parent验收JSON的unprocessed_failure_details。

## 请求与真实证据

本轮162/500 RPC attempts：chainId1、固定块查询1、debug_traceCall34、eth_call126；34token trace全部OK、skipped_existing_ok_keys28、stop_reason=null。预算1800s、单请求15s、P4_WINDOW和节点健康护栏沿用；没有固定rps限制。日志未给总耗时，不编造耗时数字。162 health观察均记录，未因健康/marker停轮。

全部trace标记同一固定block hash `0x26dccbb3e98613fcce9372fc1b61179e14dbaf51027df2bc2a3a0a66909e949c`；36候选位置有depth/step/code/storage/raw key派生证据，34通过双sentinel验证、2个external SLOAD。本轮真实补探已扩展覆盖，但probelog不含原始structLogs/stack，不能逐字节重解析或证明历史UNKNOWN全部仅由短栈造成。三TRANSFER_FAILED仅报告实际revert，不外推token机制。

## 源码与本地验收

独立本线分支 `r20/taxcache-trace-stackwords` 已push、clean，提交d6c992ee+最终beb0b45b。严格归一化只收str、可选0x及1..64hex，拒绝空/非hex/空白/超宽/非字符串；depth/code/storage/UNKNOWN隔离和tax判定保持，增加有界invalidword摘要及固定blockHash记录。原b5批准包与A/B缓存不改。

父级本地30/30、三级19+11通过，旧严格宽度解析对同fixtureUNKNOWN vs新OK，见 `parent-stackword-tests.log`、`stackword-legacy-mutation-roundprep.log`。这是离线格式对照，不当本轮原始stack证据。

源码包 `node-source-beb0b45b.tar` SHA256 `7fe6063832f83c3888b457ebfbfa7b41e6026900eef78b82e8a2ece471e8ca9c`、25036800bytes、596项，包内对应git。执行脚本 `PREPARE_AND_RUN_NODE_T006_STACKWORD_APPROVAL.sh`；节点日志 `node-stackword-probe-beb0b45b.log`（source.tar OK、probe0、wrapper0）。获批前申请保留为 `20261008c/APPROVAL_REQUEST_BEFORE_2042Z_CN.md`，未获批guard exit2旧证据保留。

## 交付边界

本任务无未决批准，C是新的staging候选缓存。当前T007启动草案仍按原任务选择已验收B，本轮没有擅自部署C或改生产输入。后续采用C及任何真实启动由一级另行决定。
