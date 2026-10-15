[DONE] T179 CLI候选5eaa/c3c2五项初验通过，固定37项同SHA独审在跑。

2026-10-15T07:00:29.387906+00:00。64968 canonical0/双投递正常；实际HEAD5eaa3b1d8c4c82b5621e1c23c356d6d22554231a/clean，source SHA c3c242694a0e99f11e45141ec8bde27395ae9eb55ffd965b8dcb96ef01c6ec1c，show仅main/argparse+新CLItest；root校验def main之前字节与已过ba70完全一致，AST禁删0。
- actualCLI raw5/5/0.002s，外层returncode0；default None、不带no-key2早拒、真实PendingStore注入/正常close、坏日志拒、ctor/run异常close均实际测试。bind/signal出口close为source finally静态覆盖，不冒称另有对应动态反例。测试mock Gate/Observer，不是真实run/实机dry。
- --receipt-pending-journal默认None，启用须--no-key2，先坏journal验证/再初始化router/gate，tryfinally回收store；不改paid gate/3块6s30s/现有默认路径/CLI外运行逻辑，不自动起drainer。
- 独立agyhigh69147/supervisor69146实派至07:02:58Z，OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/observer-cli-final-pinned-review-ljb3rttf，ROOT预写driver源码/组件/测试SHA固定、4指定class5+6+17+9=37（legacy内12head），仅2工具执行现成driver，禁止discovery/改源码；单槽。
- 新机observer仍停；生产入口虽可构造队列，尚无服务启动/drainer/实机stage预飞/付费试跑放行。R5最后已核209余91/24未主动用，S1不因CLI单测放行。
