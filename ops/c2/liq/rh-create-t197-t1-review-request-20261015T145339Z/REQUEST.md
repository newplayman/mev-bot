# T197 新 sender 资格装配请求（非用户授权）

- 新候选：ops/c2/liq/rh-t197-cli-trust-root-20261015T140500Z；87源/size根核0差，sender=ca5f26c78639c86e603e8eb96f96230869978d2717f684cf5c5e032a6f167a4b，R7=1066ceb6494438d39da80db4f280fd9a0192908a149da2bb04e6dfbcaf975642。
- 新独审原件：ops/c2/liq/reviews/C2-T197-CLI-INDEPENDENT-20261015T145339Z/review.json，SHA bbec9a27f4d58e17a10fa36615e4257fe1572f3f93bd28f0ed9c2e8308469ea8；actual77245/script85282明确分开，UNKNOWN UUID保留原件，wrapper明示derived。原87回归+2CLI+2回放exit0，边界6565dfc4相同。
- 待此包入git后取ART提交SHA；请一级据EXPECTED-BINDINGS.json出新level1原件。旧level1绑定不一致字段：sender_sha256, entrypoint_sha256, runtime_config_sha256，不可由二级代改一级审查。
- 入口顺序静态证据：main先BootstrapProof.load、构造真实资格对象；CreateCoordinator.run先read_preflight(rpc)，后qualification.check。全网阻断下真实CLI会止于read_preflight的第1次RPC，尚未执行资格check。
- 因此请一级裁顺序：先出新SHA的静态level1以组真实manifest，再在实盘机做原CLI全网阻断观察；若必须证明真实CLI资格ACCEPT，需允许用T178真实raw录制回放RPC到资格检查点（所有socket仍阻断，明确离线录制不是实时预飞）。本线不改冻结代码/不伪造角色/不自行放宽步骤。
- 原canonical bootstrap60ad5b4d仍冻结，有效至10/16 00:00Z；sender预算31不动。0key/生产锁账/签发。
