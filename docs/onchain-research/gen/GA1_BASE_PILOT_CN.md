# G-A1 Base 历史状态 pilot

此工具核验 Morpho GraphQL 原始 body SHA 与事件页 pointer，并从 2026-10-08 15:00–18:00 UTC 的 1,369 条 Base 清算事件按六个时间层、每层五个还款 raw 金额分位目标抽取 30 条，优先覆盖不同市场。

`python3 tools/onchain_research/gen_ga1_base_wave.py` 默认只读调用 `https://mainnet.base.org`，可用 `BASE_RPC_URL` 覆盖；首次 HTTP 403、不可达或连接错误时最多切换一次到 `https://base-rpc.publicnode.com`，429/rate limit 全局停止。

全任务 HTTP 预算含首交已发出的 15 次，硬上限 1,500，最多 1 请求/秒、10 秒超时；输出账本保留请求/响应 ID、实际参数和 body、SHA、时间与错误。历史闸门先查 chainId、Morpho code，再对三笔样本作旧区块 market/position/params 与 latest 对照及 block hash 核验。

闸门成功时，30 个事件分别读取 block+1/+2/+3 的真实 market、position、params、oracle、IRM 与 block timestamp，按 WAD/Taylor 和虚拟份额整数计算借款 assets/HF，并按 Morpho 日志 txIndex/logIndex 回放本 borrower shares。可达清算上界、真实 captured 份额、历史路线报价及净额无证据时仍为 UNKNOWN；当前 GraphQL 价格不代替历史 oracle。

若两个免费端点仍拒绝历史状态，结果标为 `BLOCKED_HISTORY`：这证明端点访问受阻，不等于 archive 不支持。`--no-rpc` 离线输出将 chainId 与 code 明确标为 UNKNOWN。

二级第二最终有界附注：11tests/30原样本/24新增body与请求SHA/参数核过；旧15+新24累计39（22 HTTP403/2TLS超时），实际输出out/repair-offline。父同官方endpoint追加2次（累计41），带GE已验证请求头获chainId及目标旧market HTTP200；仅原3样本历史完整gate/90delta尚未证明，不能判胜率或net。父有限小修User-Agent及source局部变量覆盖，准备用固定SHA脚本在原1500HTTP/07:12:35Z期限内跑一次，无模型/不第三审；结果与未执行历史分支目前NOT_TESTED。父证据parent-review2。
脚本实际收尾：固定版本3b50b118启动后新增12次完整原HTTP（11 HTTP200、1 HTTP429），累计53；在eth_getLogs遇429退出rc1，不重试/不切换。已核12请求/原响应SHA；闸门中途终止，无90δ完整结果，HF/赢率/net仍UNKNOWN，原out与repair均保留。详见verified-transport-run/parent-accounting.json；无运行中GA1执行器。
