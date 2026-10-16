[DONE] T413
结论：本轮18键材料独审 ACCEPT；审查对象仅为冻结 smoke 材料，不代表一级放行。
最终 MATERIALS-MANIFEST SHA256：f0cfa21153a3c768f152bd0c8e3f8b18da03c04df9f26ffef7eda482a228a8b6；15/15 项逐项 SHA 与字节数相符。
EXPECTED-BINDINGS SHA256：7cc8d750ebd731af10ac8654a4da5b1d769294fd36b535998cba1df9dae3eaf2；冻结候选 SOURCE-MANIFEST SHA256：4c2b5755f91c65a12a50b6e1992ee7fa7d530e7833d05534a22923f85f6d5dde，85项。
冻结 SmokeBundle.verify 通过；main() 第683–684行三个 AST 语句重算18键，逐键等于 full_stage_bindings。
gas-plan SHA256：6654003f8cd6bb1d19c97370b6af188d398813a3d75361353dd6e428b39942dd；上界120000，ceil(120000×1.3)=156000；smoke/day/envelope/floor 帽为 30000000000000/1000000000000000/2000000000000000/400000000000000 wei。
冻结 ce.verify_review_provenance 对既有 gas-bound review 实际通过；其范围仅为既有气费规则闸，不作为本次18键独审。
四份材料与 T405、冻结 T266 来源逐字节相同；gas-plan 唯一字段变更为可移植 review 路径。
原始 RPC 响应 SHA 与既有 chain-proof-summary 对齐：runtime、owner、pool manager、pending owner、paused/locked；无新 RPC/feed/WS/网络调用。
部署证据为 0xfa63…9abe；runtime adc638…e8d4；owner/deployer 0xb984…a91a；PM 0x8366…0951；paused=false、locked=1、pendingOwner=0。
CREATE closeout 仅作历史归档：block 89340107、nonce 318→319、fee 70145101650000 wei；未当作当前 nonce。四个原始归档 SHA 均匹配。
五类反例均按预期拒绝：gas cap、材料字节、binding 值、错误 review source SHA、缺失 rawOutput、同作者 reviewer。
审查 UUID 01a143d3-fbd3-7772-9691-0622482384eb 来自本会话 luna-high.log 原始 session id；executor PID 45457 来自 CTRL dispatch.json。
review.json、dispatch.json、raw-review.json 与 subprocess stdout/stderr/rc 已写入 ROOT；stdout SHA256 49da2abd2af05783ad34d8f47e0341437e1d5b227192121f2d0b26dd036b44ce，rc=0。
新 review 尚未提交 ART；未声称对本 review 的 ce.verify_review_provenance 已通过。C2 提交后需按冻结函数复验。
未签发 level1；候选 manifest 如实为85项，不使用旧309口径。无新增资金闸外问题；未读 key、未签名、未触生产锁。
报告行数：17（上限50）。
