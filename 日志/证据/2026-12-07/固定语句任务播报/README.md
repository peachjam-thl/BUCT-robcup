# 固定语句任务播报：电脑侧离线实现与判据（12月7日深夜）

对应执行单：[交接任务_固定语句结合现有音频_给DeepSeek_2026-12-07.md](../../../../docs/交接任务_固定语句结合现有音频_给DeepSeek_2026-12-07.md)，
素材：[交接素材_固定语音_2026-12-07](../../../../docs/交接素材_固定语音_2026-12-07/README.md)。基线提交 `b1697d6`。

**范围声明（重要）**：本轮只做**电脑侧离线实现与自动测试**。没有连接小车、没有部署到车端、没有启动相机/底盘/导航/整车 launch、
没有发布运动命令、没有调用 aplay、也没有任何人耳听审。下面所有“通过”都是进程内的状态机与队列判据，
不等于车端联调通过，更不等于物理可听或位置准确。

## 本轮改了什么

| 文件 | 类型 | 作用 |
| --- | --- | --- |
| [tools/yolo_frame.py](../../../../tools/yolo_frame.py) | 新增 | 抽出 v3 的 JSON 帧校验（分数 0—1、框合法、stamp 不过期不未来），detect/task 共用一份实现，避免为任务模式放松原有新鲜度 |
| [tools/task_state.py](../../../../tools/task_state.py) | 新增 | 任务状态机：事件白名单与幂等、3 个不同新鲜 stamp 确认、找到事实锁存、未找到/取消/替代的终态与代次（纯 Python，无 ROS） |
| [tools/playback_queue.py](../../../../tools/playback_queue.py) | 新增 | 有界串行播放队列：状态提示与结果组合分级、结果抢占开始提示、取消立即中止旧 aplay 再播取消、迟到结果丢弃、失败不记 SPOKEN |
| [tools/target_announcer.py](../../../../tools/target_announcer.py) | 修改 | 新增 `--mode detect\|task`（默认 detect，v3 行为不变）、`--demo-room/--demo-location`、`--audio-dir/--gap/--queue-size/--search-timeout`；`--mode task` 才订阅 `/task_event` |
| [tools/publish_task_event.py](../../../../tools/publish_task_event.py) | 新增 | `start/search_finished/cancel` 三个子命令，沿用调用者 `ROS_DOMAIN_ID`，5 秒无订阅者失败退出，不启动其它节点 |
| [tests/check_yolo_frame.py](../../../../tests/check_yolo_frame.py) | 新增 | 帧校验 22 条 |
| [tests/check_task_state.py](../../../../tests/check_task_state.py) | 新增 | 任务状态机 75 条 |
| [tests/check_playback_queue.py](../../../../tests/check_playback_queue.py) | 新增 | 播放队列 45 条（假播放器，不碰声卡） |
| [tests/check_cli_tools.py](../../../../tests/check_cli_tools.py) | 新增 | 参数互斥与接线 45 条（ROS 桩模块） |
| [tests/run_task_offline.py](../../../../tests/run_task_offline.py) | 新增 | 离线入口，串行跑上面四个用例并汇总（含原有 detect 回归） |
| [tests/probe_task_announcer_ros.py](../../../../tests/probe_task_announcer_ros.py) | 新增 | 板端域 112 探针；**本轮未执行**，需上小车 |

## 离线测试结果

| 用例 | 检查数 | 结论 | 说明 |
| --- | --- | --- | --- |
| detect 状态机回归（原有） | 原有回归 | PASS | 重复 stamp、倒序、过期、代次、冷却、无目标、非法 stamp 全部保持 |
| YOLO 帧校验（两模式共用） | 23 | PASS | 低分 0.50/边界 0.55、白名单外类别、detected=false、status≠ok、过期/未来/纳秒越界/浮点 sec/超大 sec、零面积框、NaN、缺字段、非列表、旧单行载荷 |
| task 状态机 | 75 | PASS | start 一次、重复 start 幂等、错误类别、重复/倒序/过期 stamp、只成功一次、detected=false 不自动未找到、search_finished 门控、取消、成功后再取消、新任务替代、位置未知与 demo 房间、迟到结果重确认、作业相位有效性、可选超时、11 类非法事件 |
| 播放队列（假播放器） | 45 | PASS | 三段顺序、2.6 秒长提示不被 0.5 秒新鲜度截断、结果抢占开始提示、取消先中止再播取消且不残留尾音、有界与挤占、按任务撤销、文件缺失报 PLAY_FAILED 且继续、迟到结果丢弃、退出 1 秒内、无 shell=True |
| 命令行与接线（ROS 桩） | 45 | PASS | 默认 `detect`；task 模式拒绝 `--room`；演示房间必须两个参数同时给；gap/queue/min-score/超时/话题名越界一律退出码 2；detect 订阅与 v3 完全一致且不加载 task 模块；task 缺音频只告警不崩 |

原始汇总：[task-offline-summary.json](离线测试/task-offline-summary.json)；源码哈希：[source-sha256.txt](离线测试/source-sha256.txt)。

复现（电脑侧，Python 3.9 已验证；车端为 Python 3.10，代码只用 3.9 可用语法）：

```bash
python3 tests/run_task_offline.py --print-summary
TASK_TEST_VERBOSE=1 python3 tests/run_task_offline.py --trace   # 逐条列出188个检查名
```

## 与执行单第 6 节“必测用例”的对应关系

| 执行单用例 | 离线覆盖 | 状态 |
| --- | --- | --- |
| start 一次，不被 0.5 秒截断 | check_task_state「start 产生一条开始作业」＋check_playback_queue 用例 2 | 已覆盖 |
| 重复 start 同 ID 不重播、不重置 | check_task_state「重复 start 同 ID 不重播/不重置代次/不重置帧数」 | 已覆盖 |
| 错误类别 | check_task_state「请求 banana 只发 apple 不确认」 | 已覆盖 |
| 旧帧/重复 stamp/未来 stamp/低分 | check_yolo_frame 全组＋check_task_state「同一 stamp 重复 3 次」「倒序」「过期断流」 | 已覆盖 |
| 正确目标连续新帧只成功一次、顺序正确 | check_task_state＋check_playback_queue 用例 1 | 已覆盖 |
| 成功后目标消失仍完成结果句 | check_task_state「成功后目标消失也不重复」＋队列用例 1、4 | 已覆盖（逻辑层） |
| 单次 detected=false/断流不自动未找到 | check_task_state 三连检查 | 已覆盖 |
| 明确 search_finished 才播未找到、重复不重播 | check_task_state「搜索结束播未找到」「重复 search_finished 不重播」 | 已覆盖 |
| 取消期间正在播开始或结果 | check_playback_queue 用例 4（中止→取消提示顺序） | 已覆盖（假播放器） |
| 新任务 B 替代 A | check_task_state「新任务先撤销旧任务」「A 的 search_finished 不影响 B」等 6 条 | 已覆盖 |
| 位置无效绝不默认房间 1 | check_task_state「非演示模式绝不含房间片段」「演示房间标记 demo_location」 | 已覆盖 |
| 声卡不存在/文件缺失 | check_playback_queue 用例 7＋check_cli_tools「缺音频时告警而不崩溃」 | 已覆盖（桩/假播放器，不是真声卡） |
| detect 模式回归 | check_detection_state＋check_cli_tools 订阅一致性 | 已覆盖 |
| 不启动车轮、域 112 无 cmd_vel 发布者、收尾无遗留播放进程 | 本机未启动任何车端进程；板端断言写在 probe_task_announcer_ros.py 的 `no_cmd_vel_publisher` | **仅结构性，未上车验证** |

## 尚未做、不能宣称的部分

1. 未部署：`~/tools/` 与 `audio/status/` 尚未改动，车端仍是原 v3；执行单第 4 节的备份、scp、静态试听全部未做。
2. 未真机联调：域 112 的 `probe_task_announcer_ros.py` 未运行；`/task_event` 与真实 `/yolo/detection` 从未在同一 ROS 图上跑过。
3. 未听审：5 段新音频（Huihui 预生成）本轮只核对格式与 SHA256（16 kHz/16 位/单声道/非零帧，与 `sha256.json` 一致），没有人耳确认措辞与音色。
4. 未接真实任务系统：事件全部由脚本模拟，搜索开始/结束由测试触发，不代表寻物流程已闭环。
5. 房间分支仍是演示：`--demo-room` 只是把 roomN.wav 接在物品音频后面，日志标 `demo_location=true`，不构成物品位置验收。
6. 未做负载与并发验证：单进程单队列，未与检测节点、雷达、导航同时运行。

## 上车时的最小步骤（尚未执行）

1. 备份车端 `~/tools/target_announcer.py`、`detection_state.py` 与 `audio/status`（若已存在）。
2. 同目录部署 `target_announcer.py`、`detection_state.py`、`yolo_frame.py`、`task_state.py`、`playback_queue.py`、`publish_task_event.py`，
   用 [source-sha256.txt](离线测试/source-sha256.txt) 核对字节一致。
3. 5 段新音频进 `audio/status/`，不改原 13 段；`aplay -l` 现查声卡名。
4. 先跑 `check_*` 离线用例，再在域 112 跑 `probe_task_announcer_ros.py`，最后才考虑域 10 静态联调。
5. 域 112 只是隔离域，不代表生产域 10 已收到；真实相机联调要另行安排并确认无重复实例。
