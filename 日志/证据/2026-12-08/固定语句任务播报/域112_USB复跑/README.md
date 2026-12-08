# 域112 USB 声卡完整回归（2026-12-08 11:37—11:38）

对应[给DeepSeek的交接文档](../../../../../docs/交接文档_固定语句播报与17条备用语音_给DeepSeek_2026-12-08.md)第 6 节第 2 条：
“用 USB 声卡重跑域112，探针会自行启动播报子进程，不能再手工开第二个播报节点”。

**结论**：`pass=true`，`child_stop=sigint`，`cmd_vel_publishers=0`，`PLAY_FAILED=0`，`AUDIO_MISSING=0`；
收尾无残留进程。这是**进程与播放调用层**的完整回归，**不是听审**——车旁没人，`aplay exit=0` 不能当“听得见”。

本次同时验证了第 6 节第 1 条的修复：探针是 `99b76bab…`（修复后），退出时被子进程正常 SIGINT 收尾，
`task-summary.json` 正常落盘，`child_stop=sigint` 而不是“清理被打断、只剩日志”。

## 1. 环境与部署

| 项 | 值 |
| --- | --- |
| 小车 | RDK X5 / Ubuntu 22.04 / ROS 2 Humble，`wheeltec@192.168.128.10`，11:36 现查在线 |
| 声卡 | `aplay -l` 现查：card1 `duplexaudio`（板载 ES8326）、**card2 `Device`（USB Audio）** |
| 使用设备 | `plughw:CARD=Device,DEV=0` |
| 域 | `ROS_DOMAIN_ID=112`（隔离域，未向域 10 注入） |
| 探针 | 车端 `~/tools/probe_task_announcer_ros.py` = `99b76bab…`（本次 scp 上传后核对，替换旧版 `6e3b3b63…`） |
| 产品脚本 | 6 个文件哈希与本机一致，本次未改动 |
| 进程 | 运行前后均无 `target_announcer`/`probe_task_announcer`/`aplay` 残留 |

复现命令见[探针退出修复](../探针退出修复/README.md)第 5 节；本次实际执行的是
`scp` 探针 → `bash /tmp/board_run_probe.sh`（内含 source ROS + `--device plughw:CARD=Device,DEV=0`）。

## 2. 判据（task-summary.json 全部为 true）

上线：`run_completed=true`、`interrupted=false`、`child_exited=true`、`error=""`、`cmd_vel_publishers=0`。

| 检查项 | 结果 | 日志依据 |
| --- | --- | --- |
| start 只入队一次、完整播完 | ✅ | `[PLAY] probe-1 … search_start.wav` → `banana.wav` → `[SPOKEN]`，期间无 `[CANCELLED_AUDIO]`；用时 1045.26→1049.49（约 4.2 秒），长提示没有被 0.5 秒新鲜度截断 |
| 重复 start 同 ID 不重播 | ✅ | `TASK_SKIP duplicate_start task=probe-1` |
| 错误类别不出结果 | ✅ | probe-2 只收 apple 帧，无 `label=result` 入队 |
| 重复/过期/未来/低分 stamp 不确认 | ✅ | probe-3 无 `label=result` 入队 |
| 结果顺序 找到→物品→位置未知 | ✅ | `target_found.wav` → `cup.wav` → `position_unknown.wav`，随后一条 `[SPOKEN]` |
| 同任务只成功一次 | ✅ | probe-4 找到后再发 `detected=false` 与 `search_finished`，只记 `TASK_SKIP search_finished_after_found` |
| 结果抢占开始提示 | ✅ | 1052.891 `TASK_FOUND` → 1052.929 开始提示 `[CANCELLED_AUDIO]` → 1052.931 结果开播（约 40 ms） |
| detected=false 不自动播未找到 | ✅ | probe-5 的 `false_frame_no_auto_not_found=true`（探针在发 finish 前读日志计数为 0） |
| 显式 finish 才播未找到 | ✅ | `TASK_FINISHED reason=exhausted` → `search_not_found.wav` → `[SPOKEN]` |
| 重复 finish 不重播 | ✅ | probe-6 两次 finish，只入队一次未找到，第二次记 `TASK_SKIP search_finished_after_not_found` |
| 取消中断旧句再播取消 | ✅ | 1075.028 `TASK_CANCEL` → 1075.075 开始提示被中止（47 ms）→ 1075.077 取消提示开播 |
| 成功后取消保留事实 | ✅ | probe-8：`TASK_RESULT_AUDIO_CANCELLED` + 结果句在 1081.192 被中止（64 ms，`at=mouse.wav`）→ 取消提示开播 |
| 新任务替代旧任务 | ✅ | probe-9 `[REVOKE]` 后 `TASK_START probe-10`；probe-9 迟到的 finish 记 `TASK_SKIP search_finished_other_task` |
| 非法事件拒绝 | ✅ | 4 条 `[TASK_REJECT]`（未知事件、非白名单目标、超长 task_id、路径式目标） |
| 无缺音频/无播放失败 | ✅ | `grep -c` 计数为 0 |
| 域 112 无 cmd_vel 发布者 | ✅ | 运行期 5 Hz 采样最大值 0 |

日志计数：`[PLAY] 22`、`[SPOKEN] 8`、`[CANCELLED_AUDIO] 9`、`[TASK_REJECT] 4`、`[PLAY_FAILED] 0`。
47 ms/64 ms 是日志时间戳差，属进程层测量，不是声学或硬实时结论。

## 3. 文件

| 文件 | 内容 |
| --- | --- |
| [task-announcer.log](task-announcer.log) | 播报节点原始日志 108 行；本地副本 SHA256 `ab1dbad2…` 与车端逐字节一致 |
| [task-summary.json](task-summary.json) | 探针判据汇总，`pass=true` |
| [board-meta.txt](board-meta.txt) | 命令、车端目录、哈希、声卡、计数、收尾与未验证项 |

车端原始目录：`/home/wheeltec/ros_field_logs/task_probe_usb_20261208_113722/`
（含 `injected-events.json` 11309 B，sha256 `4451bf7b…`；模拟注入，不是真实识别）。

## 4. 这次**没有**证明的

1. **物理可听性**：车旁无人，未逐句听审。旧 5 段 status 与新增 17 条备用语音仍缺人工确认。
2. **真实相机**：全部检测帧是 112 域模拟注入，真实 `/yolo/detection` 未参与。
3. **真实任务系统**：`/task_event` 由探针自己发；导航、房间到达、物品位置仍未接入。
4. **域 10 可用性**：112 通过不代表生产域收到；未向域 10 发布任何测试事件。
5. **负载与并发**：未与相机、雷达、导航同时运行。

以下仍按原交接第 6 节第 3—5 条继续挂在待办：逐句听审、房间/点位到航点映射、剪刀与水杯类别。
