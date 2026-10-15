[ESCALATE] T143 Stage prep首验数字接受/安全脚本拒，二质量轮high已派；未执行新机操作。

时间 2026-10-15T01:23:08.581443+00:00。5732实际exit0，bundle/manifest/inputcheck/commands/REPORT齐；archive SHA2ef1575c及23个文件SHA逐项匹配，无绝对路径/.. /link/重复tar成员；sender b158绑定56d57d。
- 拒REMOTE-COMMANDS通用staging/bundle.tar与inputcheck.py scp，可能覆盖旧产物，不符必须唯一新路径。
- 拒inputcheck在SHA校验前extractall、没逐manifest核；stage已存在时catch后write_text可覆盖旧INPUTCHECK、fallback写CWD；key_path.exists查询多余；sign/send计数没有实际阻断hook。
- 缺完整导入闭包：manifest没包含sender直接import collateral_policy.py，临时导入可能失败或混旧prod helper；py_compile成功仅脚本语法，不是新机模块加载证明。23 SHA有效不替依赖验证。
- ROOT-REJECT-1.md原位追加原OUT s1-live-current-stage-0rpc-prep-pgb9jjsj；旧脚本/包/pycache全留，未运行危险模板/无SSH/无RPC。
- 已派high11742/guard11740/wake11741第二质量轮（medium首次质量失败），OUT /Volumes/My Passport/Local-Migrations/onchain-research-data/gen/c2/c112/s1-live-stage-0rpc-prep-r2-high-i2w05gu3；修唯一UPLOAD与STAGE分离、先hash/tar安全后解包、新file open x/已有路径fail、实际依赖闭包/离线import、0network/key/sign/send hooks。禁止改money source/b158/旧账/服务。
- worker0SSH/7min/root审后才能新机输入自检；新STAGE /home/ubuntu/base/c112/staging/s1-live-56d57d-inputcheck-i2w05gu3，UPLOAD /home/ubuntu/base/c112/staging/s1-live-56d57d-inputcheck-i2w05gu3-upload。ConstructorOK仍不等full dryPASS；缺crash/HB/gap不造清空态。
20%节流/单槽一agy不占RH/无新Codex；沿用最后R5209/300，24链RPC未用，真实新机前置/四验仍BLOCKED。修完即根审并执行许可内0RPC输入核，不空等。
