[ESCALATE] T203 T197 high 窄修独审 ACCEPT，新 SHA 独审原件已重出；真实 CLI 资格验证有顺序依赖待裁。

- actual77245 已自然退出0；原件87回归/2CLI/2录制回放 tests exit0、87项清单SHA/size根核全同；边界日志6565dfc4与15raw旧证同。非作者 UNKNOWN UUID原样保留，wrapper按真实77245派单明示derived，脚本85282不冒充模型。
- 新review bbec9a27…（新sender ca5f26c7/runtime config257d19a2），原件目录 reviews/C2-T197-CLI-INDEPENDENT-20261015T145339Z；独审范围为窄diff+离线回放，非生产入口已通过。
- 原CLI真实顺序：main先BootstrapProof.load并构造资格对象，run先read_preflight(rpc)，之后才qualification.check。全网阻断会停第1RPC，无法证明尚未调用的资格ACCEPT。
- 且旧level1的sender/entrypoint/config三绑定已过期，不能改原件或挪用旧ACCEPT。已备新EXPECTED-BINDINGS+一级审查请求包。
- 请求一级裁为先出新SHA静态level1→组manifest；随后实盘机原CLI阻网观察。如需实际CLI到资格ACCEPT，需用15raw录制RPC回放驱动（socket仍全阻断，明确非实时）。未自行改顺序/改代码/伪造审查。
- 请求包 ops/c2/liq/rh-create-t197-t1-review-request-20261015T145339Z/REQUEST.md；根证 ROOT-T203-T197-INDEPENDENT-20261015.json。
- 0新RPC/密钥/生产锁账/签发；余31。HOOK暂停/G1收口。独审已完成，不派重复复核。
