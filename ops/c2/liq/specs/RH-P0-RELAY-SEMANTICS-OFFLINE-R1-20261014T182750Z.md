unattended, do not ask Proceed. Execute the full task now; a plan alone is a failed delivery.
禁止 rm/unlink/shutil.rmtree/os.remove/TempDir 自动清理/覆盖重建/Delete File；产物只追加到新路径。临时目录用mkdtemp或Rust keep/into_path，只建不删。禁宽ps/args/cmdline/environ；仅已知PID安全字段。禁任何secret读取/复制、钱包、签名、发送、部署、LIVE/STOP、AGENTS改动、节点~/rh。0 SSH/0 RPC/0 WS/0新增feed连接。
新范围：P0资金shadow两轮部分收口后，只诊断feed协议语义与读取边界，不续写资金/ABI/计费作者代码。
已证反例：shadow.py extract_triggers把feed message.message.header.blockNumber=26192475当RH L2 N，sequenceNumber=88574521..与当前RH head=88575355近邻；12个错误header查询耗时约12s后WS_FRAME_OVER_8MIB。报告中的62382880块差不能据此判中继真实陈旧。
源与原件只读：/Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-m4-g1-standard-tx20-20261014T170437Z/ops/c2/liq/rh_p0_shadow_20261015T175700Z（src/shadow.py, out/remote-evidence-181830Z）；此前录制解析器可定向读本WT tools/feed及ops/c2/liq与ops/t2/liq 已有feed parser，禁止全仓扫描/大文件全读。
目标：1)用已有本地Nitro源码/官方资料/真实录制行证明header.blockNumber是哪层（很可能L1，必须证据）、sequence与L2 N如何可靠绑定（不能无证seq=N）；定位现成解码与已有录制输入方案。2)最多读64MiB本地封口样本，保留样本SHA/原结构/来源与bytes，设计并实现独立纯parser模块：明确L1/L2字段，未知L2拒绝非填0；提供真实录制回放与反例。3)离线说明大frame如何在<256MiB内有界消费，界限/最大真实frame未知就UNKNOWN；不通过盲增内存/重连解决。4)交给原资金作者的参数接口建议（只写设计，不改其WT），采用既有录制追读时是否足够实时，缺口逐条写。
禁止输出'中继落后六千万块'类结论；区分本地解析错误/真实上游延迟。不把pure parser单测当完整P0通。
反造假三条原文：
1. **脚本里禁止预先写死任何结论性句子。** 所有结论句必须由判据变量拼装、能随数据翻转。明确告知「结论为负是可接受、甚至预期的结果，不要粉饰」。
2. **禁止用形容词替代计算。** 任何「一致 / 印证 / 接近 / 优于 / 充裕 / 稳健」必须紧跟数值与差值；做不出换算就写「无法折算，原因是 X」。
3. **判据退化要自己发现并报告。** 分母接近 0、某档 n 过小时显式标 DEGENERATE 并排除出总判，不得混入总裁决。
交付：新唯一目录ops/c2/liq/p0_relay_semantics_<UTC>/代码/测试原stdout+exit/SHA清单、简体中文REPORT<=30行、可复用接口。最多18min，Mac单进程<300MiB；不安装工具、不编重Rust。只派此一个非资金作者，AGY flash-medium默认，无第三轮原shadow。到时部分提交，UNKNOWN不填0。
