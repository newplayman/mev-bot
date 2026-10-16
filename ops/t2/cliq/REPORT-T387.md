[ESCALATE] T387 阶段D生产绑定提案，未应用
一级06:51裁：离线只需必填schema+假服务，生产字段集成时再审。已备 ops/c2/liq/t387-d-prod-binding-proposal-20261016T065616Z/D-PROD-BINDINGS-PROPOSAL.json，SHA 00ff8fa1a52555fcb5031166b7034485665028518dac65640d955c2cb8313129。
route取已审r2_sender 98ab1262；实际AuditedOfficialSubmit在create_entrypoint.py:259，SHA ca5f26c7，rh_official HTTPS 443/path /、UA有明确值，原实现不含Authorization。提案明确auth_ref=null语义待一级审，不伪造bearer路径。
timeout按本次裁提15000ms，原Python8000ms差异明示。生产host账本/active锁/schema尚UNKNOWN，未猜路径、未新建空账；旧SharedHostLedger单文件拒异host，feed/submit分键兼容方式需集成核。
T386原作者50295在途，澄清以新sidecar入队其会话，queue rc0≠已读；见WORKER-NOTICE.json，不宣称投递完成。
本提案不影响离线四模块，不连接官方端点/不动配置/不读key/不签发。
