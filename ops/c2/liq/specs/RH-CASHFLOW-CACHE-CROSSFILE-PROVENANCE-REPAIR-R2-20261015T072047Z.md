unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止rm/unlink/shutil.rmtree/os.remove/TemporaryDirectory/TempDir自动清理/覆盖重建/Delete File；产物只追加到唯一新路径，测试mkdtemp/Rustkeep。禁宽ps/args/cmdline/environ/pgrep-f，仅已知PID安全字段。0真实key读/签/发/部署，禁取放生产wallet锁/改LIVE/STOP/AGENTS/节点~/rh/nitro/生产服务；不新开任何official或relay feed，不向t2发送批次指令。
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。结论为负是可接受、甚至预期的结果，不要粉饰。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。



RH-CASHFLOW-CACHE-CROSSFILE-PROVENANCE-REPAIR-R2
CWD=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-cash-crossfile-r2-20261015T072047Z
OUT=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-cash-crossfile-r2-20261015T072047Z/evidence-20261015T072047Z
重要真实Transfer全量分析接线唯一质量R2，agy high；worker0RPC/SSH，只改新OUT离线分析器/启动器/测试，不改钱源。原R1只读=/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-rh-cash-cache-integration-20261015T070215Z/evidence-20261015T070215Z。root已核原12test exit0、真fixture n1，不认全383954结论。
真实root刚只读核actualDB schemas: census.rpc_ledger列rpc_id,method,params_json,req_sha256,req_bytes,resp_sha256,resp_bytes,reserved_bytes,duration_sec,status_code,has_error,error_detail,sent_ts,recv_ts,raw_req_path,raw_resp_path,is_pilot。
Transfer.local_rpc_ledger相同另subcall_count；covered_ranges有id,start_block,end_block,log_count,covered_ts,rpc_id,status。实际截至07:19约N88870744，未完整，不许提前伪全量。
来源census=/data2/liq-rh-census-capture-20261015T041426Z/run/census_ledger.db；Transfer=/data2/liq-rh-transfer-carry-20261015T064702Z/collector-ledger.db(保留旧raw绝对引用)，window88072745..88930070，383954candidate，857326blocks。只读/query_only。
root发现具体修：
1. 当前_build_raw_cache_index465只SELECT response SHA，没读raw_req_path/req_sha256/status_code；resp id缺失或非数字被忽略，req/params parse错误吞。必须逐请求原件SHA/responseSHA/id/jsonrpc/method/params/HTTP200/error/result严格核；pilotaggregate无raw可以明确SKIPPED_NO_RAW非成功证据；破损记录拒绝+计数，不将索引失败吞成全量成功。保留method/provenance/canonical过滤，缺字段UNKNOWN。
2. Swap日志按V2/V3/V4三topic和range分文件，当前每文件self.swap_fallback_cache[th]与INSERT OR REPLACE会覆盖同一tx在其他topic里的首recipient/has_v4，最后读TransfergetLogs还会用非Swap覆写UNKNOWN。必须只处理Swaptopic，并跨全部原raw为同tx合并：全局min(logIndex)的V2V3真实topic2；has_v4 OR独立持久化；earliestSwap为V4时sender不能当recipient，不应以另一个文件后续V2事件伪当first。所有腿/route有序merge用true logIndex，不能range/fileorder决定。ERC20Transfer raw不参与Swapfallback。需反例V2/V3分文件互换顺序/同tx后来V4/Transferfile不覆写/重复carry不重记。
3. receipt_cache与swap_fallback_cache全量Python大dict+每receiptlogs内存不符合建议磁盘索引，原SQLite已建请实际lazy查询/小LRU，不常驻全部2.98m logs。解析单response<=16MiB并严格检查文件size/边读，超过帽stop不OOM。索引SQLite用PERSIST/FULL，禁止自动journal删除（不能默认DELETE）。保留源readonly，新cache仅唯一OUT。
4. 真实subject receipt.to必须candidate.txhash/N/index/blockHash能从swap_logs核绑定，缺独立hash不叫canonical已证；gasUsed*effectiveGasPrice仅真实receipt；V4has_v4保守nativeUNKNOWN，非WETH不折门槛；单币净入不是完整套利已终判。完整classification wording与data coverage分别标，库存/税/被赠款未知不当已证。
5. root_launch原mkdir-p会覆盖，fallback旧partialDB会误用，移除fallback；严格新OUT、先verify manifestSHA/完整857326SUCCESSrange闭合(按真实source)后分析，或明确--allow-partial才产PARTIAL，不偷全量PASS。resource4GiB/nice10/oom1000/disk85，已有A PID2877195/Transfer3189125研究合计<=8GiB，提前worker不SSH；交root有限0RPC启动包，所有目标/data2、source单独pkg、output唯一。
root将亲起真实offline长期job（不是worker后台），未实际全量只报n1/12mock。新测试必须以上跨文件/reqsha/id/status/receiptcanonical/coverage失败/真实onefixture公开CLI，原stdout/stderr/exit/SHA，<=30行report。先6min交可运行修件，18min截止。两轮后只部分接受UNKNOWN，不做第三泛审。
