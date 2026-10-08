父在途约18:58抽：密钥/签名生成调用在两测试模块及collector已消除，公开第二订单来源文件已列；这是静态候选，未签测试许可。尚有三项需要原预算内源/文档修正（仍不跑tests/生成器）：

1. build_lagrepair_delivery.py 104–105明确 if bundle_tar.exists():bundle_tar.unlink()，违反本批禁删除。改遇既有包生成全新唯一名/拒覆盖，保留原件，不执行builder验证，必须静态扫描包装器也算安全范围。代码存在不等本批已执行，不冒称删了/没删了。
2. PENDING_TEST_CONTRACT.md用了--cache-clear，且遗漏no-cache+retention，与spec相冲突。改为pytest两目标模块 --basetemp全新未存在外置绝对路径 -p no:cacheprovider -o tmp_path_retention_count=1000000 -o tmp_path_retention_policy=all；不建cache-dir、不清旧cache，不以docs命令越过批准。
3. native fixture _resolve_order monkeypatch强行has_native_wrapper_proof=True/WETH_ADDR，meta.deadline亦测试延长。这是明确mock假设，不能标VERIFIED_WETH_MAPPING_ON_ROBINHOOD_BASE或真实链证据，RH4663与Base8453不得混名。在source/report/manifest明确TEST_ONLY_ASSUMPTION/生产native仍Unknown，未改raw签名消息≠真实production订单eligibility原样。测试只认证双route处理能力不认证native生产报价覆盖/链上盈利。保留有效quote两order判据，不降级valid_quote要求。

完成后准确最终commit/clean/SHA与交付一致，旧1a17与后ab873已有差异，更新manifest不保留错source_commit。父将对最终只读安全模块抽1–2反例后签下一测试批，不在此批测试。
