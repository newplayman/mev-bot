[DONE] T-004 R012 DNS测试同步
仅修改两份测试fixture，production runner未改。
fake慢DNS测试等待resolver finally和全量semaphore槽恢复后返回。
bounded测试也等待全部槽恢复，再进入下一轮或结束。
等待finally很关键：槽释放发生在resolver返回后，resolver函数内的事件可能早于释放。
六模块命令使用 pytest -W error -q -p no:cacheprovider。
结果：61 passed in 3.19s，EXIT_CODE=0，无warning。
stdout：/Volumes/My Passport/Local-Migrations/codex-t2/tmp/r012-test-sync-suite.stdout
stdout SHA256：5524565900271d2298645025b9e6521788f5de2fbdbb46e3ff2d514d9dbb4d68
production runner SHA256：242c7106eea38d8c57d83be9a6f76a4ebdfea2613b307ee6df2f3dc7402db0fa
未执行网络、SSH、RPC、feed、WSS或任何真钱/密钥操作。
