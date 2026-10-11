[DONE] LB实现验收，候选70071887+根小修；尚不声称真实冒烟PASS或已排今晚。
根复跑14 tests OK/45.828s，含真实时钟6标的3轮、429、错identity、窗口退出及真实raw。
16条冻结6/7word全部解出sqrt/tick；12条有route计算价，4条缺绑定UNKNOWN，不编造价格。
选中MU/SPCX/SNDK/NVDA/INTC/SKHY六池均与官方RH assets地址及已有token0/token1/fee等响应绑定。
pool quote/USDG保留原单位，不当USD；RH原始价为share，乘数只用于token价，edge统一share。
根修per-share=per-token÷multiplier、tick canonical sign extension、SIGTERM唤醒与最后cycle不再多等。
公开304请求超原worker200预算已披露；后续worker没有新网络。本次根真实5min另依一级05:25授权。
采样15s/6只，RH/RPC各≤1req/s，HL批量mark/mid；actualinterval/overrun逐条记录，不用fake替代live。
下一步根真实5min字段冒烟，429停不重试；通过后启动23:50Z至02:00Z控制器+独立guard。
手续费/净edge/周一开盘/策略正确率UNKNOWN，单周DEGENERATE；没有交易/签名/key/HL生产VPS。
