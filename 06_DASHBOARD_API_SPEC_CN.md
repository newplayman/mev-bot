# 只读面板与API规格 v1.1

## 1. 设计目标

面板不是收益宣传屏。优先回答“采集是否可信、哪里漏了、花了多少、多少证据只停留在报价”。默认只读，没有买入、撤池、充值、改预算、重置账户、启动168h按钮。刷新只读取本地快照，不产生外部RPC。

## 2. 页面字段

| 区域 | 必须展示 | 不可误导 |
|---|---|---|
| 全局 | run/segment、DEMO/OBSERVATION、开始/截止、剩余壁钟、chain、collector地点 | 七日未满写PARTIAL；Demo固定水印 |
| 安全 | signing/broadcast/paid授权、写链计数、模块就绪矩阵 | 未测写次数必须有来源；示例不是运行证据 |
| Provider | 来源alias、账户/故障域、角色、p50/95/99、block/index lag、429/403、WS断线、cooldown | 不展示URL/Key；品牌不等于独立节点 |
| 配额 | 原生单位、账期、已用/预留/剩余、估计vs对账、7日投影、限流域 | 不相加不同服务商CU；不把多个Key复制额度 |
| 覆盖 | 四品牌登记/唯一池/可模型化/状态完整/经济合格分母 | 分母unknown不能显示100% |
| 漏斗 | candidate→episode→Q/E/A→资本调度，排除原因 | 重复窗口不能当重复收益 |
| R/C曲线 | 分开两图、固定路径/投入、每个horizon分母、unknown reason | 未知断点，不平滑填充；R不是实际当时可执行 |
| 高周转 | 工作币、情景本金、锁定时间、冲突跳过、idle、日周转、条件PnL | 只计闭环投入一次；shadow不展示live收益 |
| 成本/节点 | RPC/重试/数据/服务器情景支出，来源延迟实测和节点假设分开 | p成功率不能由正报价比例推得 |
| 证据 | anchor、模型、费用、代码/配置hash、证据引用 | 未核实Hook不默认支持 |

## 3. API

骨架已给源码的GET：`/healthz`、`/api/overview`、`/`、`/app.js`、`/style.css`。`healthz`只表网页服务存活，固定market_ready=false，不代表采集正常。Overview返回SQLite中的JSON快照。

完整系统待实现GET：`/api/providers`、`/api/quotas`、`/api/coverage`、`/api/episodes?cursor=...`、`/api/curves?episode_id=...&view=R|C`、`/api/capital`、`/api/evidence/<id>`；分页/最大响应上限必须有。下载证据仅解析服务器已登记id，拒绝路径穿越和任意URL。

用2–5秒本地轮询足够看面板；不得为了网页动画每50ms请求RPC。未来SSE仅推本地聚合快照，不重建多套外部WS。

## 4. 精度与空值

U256金额、纳秒值和微计费单位以字符串传输。JavaScript BigInt处理计数，展示金额需要明确工作币decimals。经济符号由后端整数决定；前端Number仅允许绘图可视化的有限比例/延迟。Unknown必须有reason，实盘PnL恒null。

## 5. 演示页面

`ui/demo.html`可直接打开，全部指标是DEMO_SYNTHETIC，且不请求RPC；它用于检查布局，不是RH结果。真实`ui/index.html`仅请求本地`/api/overview`，失败显示连接错误，不自动回退到demo。

骨架fixture故意包含null曲线点、未核实协议和不同quota单位，以免开发者把unknown转成0或100%覆盖。演示中的正数不可导入市场数据。

## 6. 安全与验收

默认127.0.0.1；不开放CORS；反向代理访问需另外设置鉴权、TLS和Host/Origin防护。所有来源/metadata使用textContent，不插入innerHTML。无CDN，无外部字体或图表脚本。完整系统需补充CSP、请求上限、证据下载鉴权；骨架不是可直接暴露公网的产品。

UI-01至10见02验收规格。面板截图不得替代报告JSON、原始数据或cargo测试。
