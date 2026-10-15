[ESCALATE] T209 CREATE 独立只读收尾 PASS；家庭节点执行积压已证，SMOKE/EXEC 两准备在跑。

- 合约0xfa63e26dcd9524fe7b55ff69b9bf13934f919abe；tx 0xa4e4315cc20b2b6bc4bdf6d3eb253fbcdb1b90605fbf2a0aa5813a647ea93c1c，块89340107、status1、canonical同hash、4413确认≥15。
- 当前块末runtime adc63869全同，owner=冻结EOA、PM=0x8366…0951；CREATE input789a9f87/nonce318/value0/to缺省全同；latest=pending319。
- fee=3177725×22074000=70145101650000wei；t2真实签前余额1868235102377195→独立当前余额1798090000727195，差==fee。未把旧bootstrap余额假装新历史RPC。
- Ohio部署块历史状态不可用（原eth_getCode@N返回-32000已留证），改当前code/owner/PM；回执/区块canonical独核，余额桥用真实t2签前proof+当前节点读，明确来源。
- 账本hash链3事件bootstrap/reserve/settle全核，reservation唯一已settle、fee同、无新增UNKNOWN/未决；旧legacy uncertain行不混为本次未决。13个Ohio只读RPC与t2发送预算分开，t2实际剩余待其报告，不能沿用发送前31。
- 家庭9RPC：此轮eth_syncing两次均对象；executionTarget领先executed 11413→11424块。11.570s头增104块（8.99/s），积压未缩；头时间落后1152.6s。
- 已定位为共识目标已收到、执行层追赶不足；主机总体CPU忙9.65%/iowait0.063%/steal0，可用内存14.23GiB，data2占5.23%。更深线程/实现原因UNKNOWN；无重启/配置/节点目录/进程宽查。最新研究不得把该节点当实时。
- 一级15:45新范围已起两agy medium：SMOKE输入准入28816/w28804与EXEC影子接线28890/w28881，均16:06Z截止；只离线准备、0workerRPC/签发，不改钱代码。
- 原件 ops/c2/liq/rh-create-closeout-family-evidence-20261015T155406Z；ROOT-T209含全部判据、原错误与来源，预算本次只记独立读；无key/锁写/签发。
