[DONE] R040b bb340baf已一级ACCEPT；R040b2 ae23cb93解压上限修补也已一级12:58Z ACCEPT；性能未达另线R040c，不阻断。
作者tree clean；增量diffSHA9684e0c92142b0238ff8705cbbd412c7f1c9579a318693c9fdcf9beb4c821ac6。
累计diffSHA4de26c50298c9ceaf0c08dd70df7bc9a867503e1f7d28247b647a5548770182d；根独立实算两项一致。
manifest11个实际文件SHA逐项PASS；代码冻结对象SHA/原回归60输出核对；runner/funds仍与base字节相同。
Rust新增TLS/deflate/pong、禁止断线重连、固定生产flock；provider工厂按config选择并Popen启动、后台有界reader。
作者cargo14/provider18/原60输出存在；根真实queued EOF/heartbeat反例抽测PASS；当前debugbinary真实Popen关闭/锁释放抽测1 passed(0.46s)。
首次Popen抽测误用了Mac旧release replay binary，因--config不兼容退出；改用当前debugbuild后通过，未改源码或掩盖输出。
阻断小修：ws.rs压缩inflate前检查16MiB，但DecompressedLimit64MiB且inflate后不再检查累计解压长度；fin单帧可绕过声明上限。
已要求原executor在13:07:50Z原预算内改解压上限/最终累积检查并补“压缩小帧→>16MiB解压”本地mock回归、冻结新commit/binSHA/diff/manifest。
Ohio1x原速raw样本根复算：17509帧、13778事件，schedule每个offset与R029 summary逐项相等，span1799704649329ns。
raw event(seq/hash)多重集合与Rust完全一致；所有event recv≤decode≤match≤Python时间链PASS，原oracle双向差0保持。
根独立p50/p99：Python arrival→consume0.736307/19.729376ms；match→Python0.528448/17.137260ms。
Rust全帧receive→match0.143868/1.777458ms；schedule lateness0.114790/0.193253ms(max11.346869ms)。
Python p99较1ms高18.729376ms；样本缺json_parse/after_parse细分值，不能定位JSON/传输/线程消费各自原因。
Ohio实际bench binary SHA5c86afcb3f74b7a4fe0dad5cdca8f8e14611b13538304259006a0f76951fcee3；最终build05c2c48b…958b01未跑1x，不能混称最终版本基准。
修稿完成后交一级决定性能诊断及最终精确SHA的基准下一步；原预算不擅自增加30min回放。
证据T001/R040B-PARENT-VERIFY.json；待审增量/累计patch同目录；raw样本外置onchain-research-data/20261010/R040/ohio-run-1213/。
本任务仍只离线/mock，不真实feed/RPC/签名/广播；未修改生产服务，R039暂停真钱持续生效。
一级12:58Z确认R041待用户确认后改部署ae23cb93/a0b2bd47；根压缩膨胀反例新测1 passed，新增diff T001/R040B2-CAP-PATCH.patch。
