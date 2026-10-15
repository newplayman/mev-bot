[DONE] 覆盖 1 条已验证路线，不代表快线具备可营利能力。T236 G2派码已实际启动
- 一级18:04 ACCEPT后的四条修正均进派码spec：headline范围限定、本轮合成测试key签名CPU、AMD/data2 nice10/≤4GiB/-j2、下一轮agy空退出只重试一次再报一级。
- 实际codex exec gpt-6-luna high PID22270，session01a140c3-5fcb-7860-946f-6c6051d12320，18:11:47Z启动；18:29:47Z工程检查点，退出守护25530/检查点25531（执行器类型已纠正为codex，不误标agy）。
- Mac仅模型控制面，工程源码/构建/回放全到AMD /data2/liq-g2-stage-a-macctl-20261015T181300Z；不在Mac/实盘机/节点机编译，无链RPC/feed/真钱授权。
- 首次误用AMD既有CLI配置于18:10:11Z返回400“ChatGPT account不支持gpt-6-luna”，8秒退出未写码；没有更换模型或拷凭据，改回本线已指定CODEX_HOME控制面；失败原件保留 /data2/liq-g2-stage-a-20261015T181100Z/out/。
- 签名接口已在spec指出：R2FileSigner固定生产EOA与合成账户冲突，严禁patch EOA/__new__绕构造；必须交原构造拒例和本轮真实CPU。若改用同SHA可参数化safe_signer_factory合法匹配测试地址，须单列接口差异，不能冒称生产R2FileSigner装载已过或拼旧样本。
- 规格 RH-G2-STAGE-A-CODEX-LUNA-HIGH-T236-AMDONLY-20261015T181300Z.md，SHA5b5fd9b4…；派单/资源/身份根证 g2-t045-author-dispatch-20261015T181500Z/。尚未验收，不称快线打通。
