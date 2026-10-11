# N-E HIP4 BTC 日度成交代理（10:02Z新裁决）
- 当前市场10997，BTC/日度/USDC/2026-10-12 06:00UTC到期；主网身份已核。
- 2026-10-11T10:02:10.121851Z 当前市场最近24h查询获4个1h桶，单边YES收盘价×base成交量近似，不双计镜像NO。
- 名义成交约5722.80 USD；×7周代理约40059.63 USD；低于$3M，以代理口径初判放弃。
- USDC/USD=0.9996456354472522，免费DefiLlama当时参考；非历史完整周，不按未满一天的新市场外推24h。
- 未来10/12、10/13、10/14每天07:00Z读取当日新市场；三次有效读数均值×7终判，缺读数DATA_BLOCKED。
- 每日≤3次请求，无重试；有界shell式watcher PID62104，不设系统cron、不驻留模型、不启动14天观察。
- 三次均值代理<$3M放弃，≥$3M只写14天基差规格交一级；不自行启动。
- 原high09:59:08Z已退出，四周历史量仍UNKNOWN，停止归档索引，不新增执行器轮次。
- raw/SHA/请求：/Volumes/My Passport/Local-Migrations/onchain-research-data/nevm/ne/proxy_t092/initial；3响应独立核，STARTED.json留SHA；原6项unittest实跑通过。
