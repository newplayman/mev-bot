[DONE] T210 G-H远端测试退出通知已核；迁移主任务仍执行
- 通知来自amd-mi50 /home/d3/mev-research/gen/ghr7_window/runtime/tests-20261011-2，非主迁移模型退出。
- 父SSH读取exit/resource/stdout：第二次exit0、10 unittest/0.021s OK，峰值RSS26542080bytes。
- 首次tests-20261011 exit1：pathmap测试期望路径错误；10tests中1fail，原输出保留，修后重跑通过。
- 这是执行器自测迭代，不是两次独立验收；不触发升级/第三审。
- gmigrate-gh worker41492/wrapper41488仍kill-0存活、exit.json不存在；继续原任务13:15:19Z截止与Mac PID守护。
- 仅确认远端测试实际运行并通过；全量输入SHA/续跑checkpoint/预算/动态freshness gate尚未最终验收。
- 无新增模型/采集，不在Mac重计算；远端资源日志单测低于4GB限。
- 父证据gen/gmigrate-gh/parent-t210/remote-tests.stdout；T209是本线回传无需重验。
- 2026-10-11T12:44:40.350733+00:00；TASKS/状态记账，notify后结束本轮。
