[DONE] PROBE-LITE v3只读部分验收完成；没有真实发送能力，不放行，已接v4。

本地候选SHA 089d3eb2baea8a38a22a5e5810e68ddba57118a9e3ed30fd3f1a85656d4c437b，147行；二级SSH新机只读sha256sum /tmp/probe-lite-v3-089d3eb2/probe_lite.py，实际SHA同。未再次调用estimateGas。
t2父窗口原始stdout见ops/t2/liq/REPORT-PROBE-LITE.md：NTP=yes、chain4663、pending=latest257，estimate=0x5450=21584、ceil×1.3=28060；方法计数estimate1，key/sign/broadcastfalse。RPC请求UA解决早前403/1010。二级核SHA，RPC实跑及13tests来源明确为t2，不假称二级亲跑。
v3缺：无真实signer/transport/CLI deps、第一笔费用恒UNKNOWN阻断B、EIRA当时仅统计；离线hashjoin/对手腿反应未完成。现在WT有后续在途修改，不用新源码SHA倒填旧dry-run证据。
一级16:49Z v4已交t2-liq下codex luna high：真实三route引用鉴权、fee总gasUsed×effectiveGasPrice、StageA余额差/A→B、离线工具；截止23:30Z提醒33262。仅代码/mock/只读dry-run，不实际签发。
探针信封草案已写C020-FINAL-USER-AUTH-TEMPLATE.md末节，v4 SHA待最终交付仅作记录；草案尚未生效。新控制STOP路径需与v4真实配置核同，旧新并集更保守，不移除生产STOP。nonce257既有未决未合法收尾时仍阻断。
