[DONE] T402-D1 ADDENDUM

报告链接更正：`REPORT-T402-D1.md`中父清单相对路径有误；正确路径为 `../../../parent-baseline.sha256`（相对报告目录），完整T386候选工作树清单为 `../../../parent-worktree.sha256`。新候选工作树清单为 `../../../candidate-v1/NEW-MANIFEST.sha256`；D1补丁为 `../../../candidate-v1/D1.patch`；AMD原始命令输出为 `../../../amd-output/`。

D1.patch SHA256=`a243758a838034e2a78c8eb8d20bb75503d60f671c68da2494e6156a35d32e8d`。候选关键源码SHA256：g2_stage_d.rs `a75704a74ff03b44d48a1850ef6b5fc3518b154c2ca5af82e9f590efb14ca1c1`；g2_stage_d_semantic.rs `95c559d43ce1adf756f2adb7fefd45d759630c5c8717337faafd67476a8fd58a`；g2_calldata.rs `fa94e00f53e306afc537c51bb71c899b8c138cf071b18a78f2764fbb560d4224`；lib.rs `04a061ff592daa937e62fbc72ad3c5edf696f00f968f55c27ff86a76d93a2661`；Cargo.toml `49736978f503d1c9945e8b54436fbaeeafc3b549c9e1683e8a713478e598b5ec`。以上关键SHA在AMD端逐项复核一致。

独立A类ACCEPT仍未做，按用户指示留一级只读审查。
