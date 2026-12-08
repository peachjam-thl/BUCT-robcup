# 探针退出清理修复与复核（2026-12-08 11:20 前后，电脑侧）

对应[给DeepSeek的交接文档](../../../../../docs/交接文档_固定语句播报与17条备用语音_给DeepSeek_2026-12-08.md)第 6 节第 1 条：
“先修探针SIGINT清理异常……此次仅记录，尚未修代码”。

**范围**：只改测试探针 `tests/probe_task_announcer_ros.py` 与它的回归 `tests/check_probe_log.py`；
6 个产品脚本一行未动（哈希与上一份交接完全一致）。**没有上车、没有联网、没有声卡、没有重跑域 112**。
因此本次不能算“USB 复跑通过”，也不能替代任何听审。

## 1. 原来的缺陷

板端 USB 复跑被用户“结束”时，`rclpy` 先关闭 context，探针 `finally` 第一句
`node.count_publishers('/cmd_vel')` 抛 `RCLError`，于是：

1. `finally` 整体中断，**子进程停止、`destroy_node` 都没执行**；
2. 异常穿透 `main()`，**`task-summary.json` 与 `injected-events.json` 根本没写**，
   所以那次复跑目录里只有 `task-announcer.log`，没有汇总；
3. 中断/失败状态无处记录，事后只能凭日志推断。

另外还有两个同源隐患：`rclpy.init()`／建节点在 `Popen` 之后，建节点若失败会留下孤儿播报进程；
`stop_child` 自身的异常同样能打断清理。

## 2. 改了什么（4 点）

| 改动 | 位置 | 作用 |
| --- | --- | --- |
| `PublisherCounter`：运行期限频 5 Hz 采样 `/cmd_vel` 发布者数，`final()` 只读缓存 | `probe_task_announcer_ros.py` | 退出阶段**不再查图**，context 已关闭也不可能抛错；从未采到值返回 `None`（未知），不伪装成 0 |
| `stop_child(proc)`：SIGINT→SIGTERM，每步 try/except，`killpg` 可注入 | 同上 | 只停自己启动的子进程，任何异常都不外抛，返回 `(stopped, how)` |
| 退出顺序改为“先缓存计数→停子进程→destroy→shutdown”，`Popen` 放到 ROS 就绪之后 | 同上 | 建节点失败不再留孤儿进程；清理顺序固定 |
| `build_summary()` + `write_outputs()`：所有退出路径都写两份产物，中断/未完成/子进程未退出/判据未知一律 `pass=false` | 同上 | 中断不能被当成通过；落盘失败只告警不打断，汇总仍打到 stdout |

判据层 `evaluate_log()` 现在**只返回 20 个判据键**，`domain`/`simulated`/`pass` 由 `build_summary()` 组装，
避免“标记字段混进 `all()`”这类通过门控错误。

## 3. 复核结果

```
python tests/check_probe_log.py
PASS: 35 probe checks (log parsing + exit gating + cleanup; no ROS/audio)
```

`check_probe_log.py` 从 12 条扩到 35 条，新增三类：

- **通过门控**：全部判据绿也不是自动 PASS——有 `error`、被中断、子进程未退出、任一判据红，都必须 `pass=false`；
- **退出清理**：无子进程 / 已退出 / SIGINT 成功 / SIGINT 超时升级 SIGTERM / 两次 wait 都超时也不外抛；
- **计数缓存**：图查询失败时 `final()` 仍返回运行期最大值；从未采到则为 `None`；`final()` 不再调用 `count_publishers`。

同时复核产品侧未被改坏：

```
python tests/run_task_offline.py --print-summary
整体：PASS（188 条：23+75+45+45，另含原有 detect 回归）
```

并顺带核对了车端部署记录的 [tools-after.json](../../语音交接汇总/reserve_voice_20261208_01/tools-after.json)：
**6 个产品脚本的车端哈希与本机完全一致**，说明本机就是车上跑的那一版产品代码；
但车端探针是 `6e3b3b63…`（修复前），本机现在是 `99b76bab…`，**下次上板必须重新 scp 探针**。

逐条明细：[check_probe_log.log](check_probe_log.log)｜产品侧汇总：[offline-after-fix.json](offline-after-fix.json)｜哈希：[sha256.txt](sha256.txt)

## 4. 仍未做、不能宣称

1. **修复后没有上过小车**：本轮只做电脑侧判据，`probe_task_announcer_ros.py` 自 2026-12-08 修复以来**一次都没在板端运行**。
2. **USB 域 112 完整回归仍未通过**：被中止那次依旧只能记为中止（当时的日志在
   [语音交接汇总/20261208_task_static_01/domain112-usb/](../../语音交接汇总/20261208_task_static_01/domain112-usb/)）。
3. **听审仍未完成**：旧 5 段 status 未逐段确认，新 17 条 `reserve_20261208/` 完全没播过。
4. 探针时序（每段 2—3.3 秒、总计约 40—60 秒）仍需板端实测校准；**只准改探针的等待与断言写法，不准为让探针变绿而放松产品判据**。

## 5. 下次上车的最小复核

```bash
# 1) 先确认没有重复实例，再起探针（探针会自己拉播报子进程，不要再手工开第二个）
export ROS_DOMAIN_ID=112
source /opt/ros/humble/setup.bash && source ~/wheeltec_ros2/install/setup.bash
aplay -l                       # 确认仍是实际接扬声器的 CARD=Device
pgrep -af 'target_announcer|aplay' || true

# 2) 跑探针
python3 ~/tools/probe_task_announcer_ros.py --device plughw:CARD=Device,DEV=0 \
    --output ~/ros_field_logs/task_probe_usb_$(date +%Y%m%d_%H%M%S)

# 3) 判读
#    - 正常结束：pass=true、child_stop=sigint、cmd_vel_publishers=0
#    - 中途 Ctrl-C：interrupted=true、run_completed=false、pass=false（这是预期行为，不是新bug）
#    - 若 child_stop=still-running 或 error 非空：先查日志再下结论，不要宣称通过
```

收尾仍只停自己的进程：`pgrep -af aplay` 应为空，`~/tools/*.py` 内容哈希与 [sha256.txt](sha256.txt) 一致。
