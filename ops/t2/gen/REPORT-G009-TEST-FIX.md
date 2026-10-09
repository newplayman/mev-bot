# [DONE] G-009 离线测试稳定性修复与 Synthetic Fixture 隔离

- **范围声明**: 仅完成测试 fixture 修复，不包含 full3d 多链研究（生产数据采集由 Luna 独立运行中）。
- **问题根因**: 原 `test_offline_raw_data_reuse_and_unknown_mechanism_verification` 读取生产 live 数据目录并硬编码断言 `covered_blocks == 300`，受后台持续采集影响导致断言漂移失败。
- **修复方案**: 改为在 `tmp_path` 内构建完全自包含的最小冻结 synthetic fixture，不依赖任何生产路径。
- **验证特性**:
  1. 覆盖率与去重: 验证 overlapping 范围经 `owned_pieces` 正确去重（150 块）且 `full_window_complete=False`；
  2. 排序与防伪: 验证严格不产生伪全局 Top 20，标记 `PARTIAL_SAMPLE_ONLY`；
  3. 机制分类: 严格断言分类与跨代币可比性均为 `UNKNOWN`；
  4. 算术精度: 验证超大整数（>16位十进制）无精度截断并正确排序。
- **测试结果**: targeted 执行 `test_gen_g009_multichain.py` 与 `test_gen_g009_analyze.py` 全部 9 项测试通过 (0.08s)。
- **运行隔离**: 临时目录、缓存与日志均已隔离外置至 `gen/g009/test-stability-repair`。
