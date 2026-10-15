[ESCALATE] SMOKE资格存在3个材料SHA的角色绑定缺口，已给结构证据
- 新level1原review c303c9b8/commit9913df737与独审eae5c95a均保留；当前候选main构造18个binding keys，其中gas_plan_sha256/asset_plan_sha256/deployment_evidence_sha256不在任一角色review中。
- early_smoke.py:188–189对每个binding key要求artifact与role review均等；故即使3材料内容完全正确，现角色原件也必因缺键拒绝。cross_sender材料另由数据闸核，并非第四个CLI SHA键。
- ROOT-T256-SMOKE-ROLE-INPUT-BINDING-GAP.json用冻结main AST逐键对真实两原件计算，无stub金额/无新RPC。不向任一原审查对象补写其未审字段，不改资金码绕闸。
- T255并行核真材料；原件齐后请一级裁定两角色补绑元数据的真实审查/原件路径，以便继续组资格。当前不宣称完整qualification/实盘预飞PASS。
