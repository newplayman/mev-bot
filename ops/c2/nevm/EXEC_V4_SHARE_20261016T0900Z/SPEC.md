# EXEC-V4-SHARE — 第一档 agy2 high 第1次
直接执行到交付，不要只出计划、不要请求确认。你是三级研究执行器，独立工作树仅用于本单，不提交git、不通知其他会话。用户已冻结HOOK-M2原型及逐hook建模，本单唯一工作为只读统计，不编译/修改合约、不新增模型。

## 时间及执行
本单整体硬截止2026-10-16T10:00:00Z（不延），CLI最多20min。优先纯离线完成，不开无守护后台。使用ssh d3-111-claude访问AMD，自建唯一OUT=/data2/c2-nevm-exec-v4-share-20261016T0900Z，仅此新目录可写。nice>=10、单worker、内存<=4GiB；不删除任何文件，不用TemporaryDirectory或清理脚本。不读key/token/wallet、不签名/发送/部署/资产操作、不碰~/rh或生产服务，不宽ps，不用外部API。

## 要回答的问题
用K1-7D七连续UTC日原件，统计全部EXEC事件中含V4腿（零hook、原口径已建模C018 hook）的笔数与金额占比。目的判断V4零hook池接入宇宙价值；结论首句必须给比例区间并明确区间性质。金额是竞品付款前毛利，不是我方收益。不要把HOOK-M2 Top5候选当已建模，不要把S4原型禁用策略反向改变K1 EXEC分类。

## 原件与复用，先核SHA及字段
最终SONNET目录 /data2/c2-nevm-k1-7d-sonnet-20261015T2255Z/：RESULT.json SHA256=049cfe0ba0a1b35d0a9c19e692aef9d166b5f57d7a71cb71ab8d48bbfe2fc14f；exec_events.jsonl全部203EXEC；competition_rows.jsonl同203；route_exec_rows.jsonl仅491新K1（95新EXEC），不是203全体；all_exec_sim_results.jsonl仅95新EXEC。pipeline_lib.py/new_day_rows、srcstore.py/SourceStore、route_src.py可重构source-aware路线。spot_old_reroute_live.json、spot_old_reroute.json及spot目录旧657重建缓存先检查复用。
旧目录 /data2/c2-nevm-k1-7d-20261015T193435Z/：daily_k1_rows.json旧657K1，classified_k1.json，r2/all_exec_sim_results.jsonl旧108EXEC。旧原件其他来源见SONNET SourceStore/manifest；不得把旧seq当新目录seq。
另有已核HOOK-M2 S1 OUT /data2/c2-nevm-hook-m2-20261016T0455Z/S1/：rows.jsonl全部1148K1含day,tx,N,source_root,seq_receipt,seq_trace,weight,usd_gross,classification,has_nonzero_hook,hooks；hook_events.jsonl含PoolKey与原件引用，可复用。只含非零hook事件，缺它不证明无V4。其源脚本可参考但不能盲信判类。
原fastline包 /data2/t1-fastline-capacity-20261015T100509Z/pkg/；stage1c.jsonl SHA c65064304fcbfd7af7b0081f657f944b10439b7c5bbfdd03727373a7f7e59794。
PoolManager=0x8366a39CC670B4001A1121B8F6A443A643e40951；原已建模C018=0x08E52564Bad99E05a694b4809F397edcA417A080；只此研究分类，不宣称生产放行。

## 统计交付
每个EXEC唯一事件一行，203覆盖/去重核实，记录day/tx/N/source_root、source seq与rawSHA、weight、usd_gross、原分类、各腿protocol/PoolId/PoolKey/hook、路线完整性及证据出处。
互斥分类建议：无V4；含V4且仅零hook；含C018（注明是否混合零hook）；含其他hook/矛盾；UNKNOWN。如果EXEC不应含其他hook仍如实保留，不改分类。
逐日和总体：原始事件数/占全部EXEC原始笔数、分层加权事件数/加权笔数占比、加权金额/全部EXEC加权金额占比。金额是否已有权重先核，严禁重复乘权。每交易多V4腿只计一次。零hook单列；C018单列；两者合并去重，混合路线不重复。
每日百分比给min/max、中位p25/p75（写明不是置信区间），总体给确定值或UNKNOWN下上界（未知全不算至未知全算）。分母必须写数，缺金额UNKNOWN不能冒0。若实际字段已加权则明确，保留原值。
写REPORT-EXEC-V4-SHARE.md、RESULT.json、rows.jsonl、daily_rows.jsonl、manifest.json、可重跑离线checker/统计脚本及命令输出。报告首句回答占比区间，其后解释V4零hook边际价值，禁止宣称我方收益/胜率/实盘就绪。manifest列源文件及输出SHA，不循环自hash。对无法完成项精确写UNKNOWN/缺口，不用合成数/固定比例/硬编码PASS。

## 只有原路线字段确缺才补只读解码
优先0RPC；不得新getLogs普查、不得重新仿真/重跑P对证。可只按缺tx补receipt/trace。只自家节点AMD 127.0.0.1:8547，chain4663，单worker含健康全部<=1rps；请求body/method/params/tag/source和seq先fsync记账，raw响应落盘SHA。旧(source_root,seq)独立命名空间，不覆盖、不混号。
健康：请求前chain确认、eth_syncing和latest timestamp；缓存<=10s。syncing非false或执行层落后>30s暂停业务，每60s健康复查，连续2组正常恢复；连续异常>900s终止上报。HTTP4xx/429/传输/坏JSON/未知健康立即停读，不换端点重试。P4_WINDOW=/data/census_work/P4_WINDOW存在则停读。任何RPC都受本单10:00Z硬截止，不能滚动延长。健康与原件链完整保留，读不到则离线给上下界。
