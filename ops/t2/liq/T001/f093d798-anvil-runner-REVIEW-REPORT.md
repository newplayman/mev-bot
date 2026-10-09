[DONE] f093d798 本地 Anvil 彩排与 runner 增量复核

- 核验代码冻结 SHA：`f093d798644b645e3c390e2d1dd674ce0e7b9336`；工作树仍在该SHA，代码无改动。
- 实际命令：`python3 -m bot.liq_wsnet.operator_cli rehearse-anvil --artifact /Volumes/My Passport/Local-Migrations/mev-bot-work-20261004/wt-liq-l1-contract/liq-foundry/build/LiqWsNet.sol/LiqWsNet.json --port 18673`；程序以 `anvil --silent --host 127.0.0.1 --chain-id 4663`启动临时节点，并以 `cast send --unlocked --from` 部署、再向executor发送原生ETH。
- 本地结果 stdout：`/Volumes/My Passport/Local-Migrations/codex-t2/tmp/liqc3-f093d798-anvil.stdout`，SHA256 `38386fa99c2fe0e2c509e16089696cc43431782c8a93e9a66e98740a889b65a3`；`LOCAL_ANVIL_REHEARSAL_PASS`，`public_sends=0`，`operator_started=false`。
- artifact SHA256 `a33792c06602d0c53558125a107a5db9a41b0a1fe0f91c76af906dcfa085ddaa`、ABI SHA256 `a784f6fcda63a1001253313440f2e3a38c3a37d7d7dcb97feffa99f01b54b726` 均由部署plan pin校验通过。
- chainId 4663；临时部署地址 `0x5fbdb2315678afecb367f032d93f642f64180aa3`；部署receipt status `0x1`、gas `0x28ee62`、tx `0xd267f6d482e9a0ac67ee577d665653268109a6c0413e0e09261707854137ad6e`。
- 本地只读回验 owner `0x70997970c51812dc3a010c7d01b50e0d17dc79c8`、executor `0x3c44cdddb6a900fa2b585dd299e03d12fa4293bc` 已启用且count=1；部署runtime SHA256 `3241ceb81bca02c006f73a94b5977600e69103bb8b08143d5654de2417bbbf8f` 与冻结pin相符。
- executor native ETH充值receipt status `0x1`，金额/余额增量 `10000000000000000 wei`，tx `0x82d0f9194e453ce4f5ade9c8e3a9b0d4801a1c7f9bea5e78c59444719e24990b`；USDG充值为0。临时账户只取Anvil默认解锁地址，未导出或记录私钥。
- 复核 `cb8355393003e22cf3f815c3d6e1836f3f845321` 相对 `21b335aee41a8bb997853847127d54ccbdb0827b`：仅新增heartbeat上的clock-proof摘要（source、raw/calibration SHA、latest/computed时间、offset、uncertainty），每tick仍重读proof、心跳仍限频落盘，不改变签名/发送控制流；增量 `git diff --check`通过。
- 定向验证 `pytest -q tests/test_liq_wsnet_continuous_runner.py`：`12 passed in 4.23s`；覆盖新增heartbeat proof字段断言与既有runner行为。
- 本任务没有公网RPC、SSH、用户key/token、真钱或Ohio实盘操作；仅127.0.0.1临时Anvil。彩排不构成部署授权或C3生产READY。
