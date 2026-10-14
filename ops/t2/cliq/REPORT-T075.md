[DONE] T075 转发事件辨别与在途复核；未验收三级完成

- 2026-10-14T20:00:07.159357+00:00：本次转发内容是c2上一轮T073/T074进展通知，不是新的执行器交付。
- 只按已知PID安全字段核：20:00:07Z最终核：81503刚退出，90912、89166、89239仍在跑，共3；转发消息原本是进展回流，核PID时出现新的作者退出并接验。
- 未凭0B agy日志或在跑/退出状态判任务PASS；沿原守护和18min截止接续，不重复派作者、不新开feed、不发送重复自回通知。
- 证据：/Volumes/My Passport/Local-Migrations/codex-t2/c2liq/forwarder-selfecho-check-20261014T200007Z/safe-pids.json；后续退出通知按SHA/原测试/真实dryrun验收，T035继续BLOCKED。
