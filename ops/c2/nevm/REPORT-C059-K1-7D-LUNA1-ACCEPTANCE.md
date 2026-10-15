[DONE] C059 K1-7D luna第1次实产完整队列/真实补采；阶段接口不达标1，原档第2次修复接续
核验2026-10-15T20:34Z；CLI39914因20min TERM退出-15，非整测量作业失败。
- AMD luna1/run2 worker3032477/start47926588与guard3032516实际存活，nice19/4GiB，当前GETLOGS 10/08，无关生产。
- 前序r2 worker已完成108sim和75边缘chunks，无gap；新client有健康硬闸、原文账本/复用缓存、完整8阶段队列与raw。
- 已有25项历史样本raw/逻辑检查；current queue确实新增eth_getLogs，有coverage文件，采集中，不当零交付/空转。
- 但process_day明确return两项，边缘调用接三项并依赖proc_ok，将在该阶段确定性中断；不能验可完整跑通。
- 原r2 epoch截止错8h，luna1修为1792136075=10/16 07:34:35Z；本次所有guard/worker继续绝对截止不延。
- 按v3记codex luna/xhigh第1次不达标，第二次只修函数契约/完整性/cache resume与真实串行衔接，不重做整体/不清数据。
- 保留3032477正采集，准备好后可在安全边界仅exact核停自有job，旧raw完整SHA复用；只读/0key/签发/外API。
- 原档第二次实派57149/guard57483至20:55Z；spec SHA15dd26426fc6d0a23c8b0b03de1d6034e06ad67fc8e0458941bcd5727c359385。
