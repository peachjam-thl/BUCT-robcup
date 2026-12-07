# 识图与语音静态修复证据（12月7日晚）

基线519494d，USB SSH连接，所有试验不启动底盘、不发送运动指令。与下午的真实二维码试验分开记录。

| 文件 | 含义与限制 |
| --- | --- |
| [live-summary.json](live-summary.json)、[live-json.jsonl](live-json.jsonl) | 真实相机12秒采集107条JSON，107个独立stamp/输出摘要；全部无目标，最大接收年龄0.199秒；/cmd_vel订阅者0。当前画面较暗，不作真目标移动验收 |
| [runtime-legacy.log](runtime-legacy.log)、[runtime-sync.log](runtime-sync.log) | 各自独立进程输入黑/白/黑。旧Infer调用三次摘要相同，出现duplicate model infer；同步pyeasy_dnn能区别黑白并重复复现黑图。仅证明本机本模型本调用路径，不推广为整个库不支持连续推理 |
| [replay-summary.json](replay-summary.json)、[replay-json.jsonl](replay-json.jsonl) | 域110注入11月30日香蕉帧/黑图/过期及未来图像，原模型检测banana分数0.650647；保存图像stamp、框、状态。是回放，不是物理移走目标 |
| [replay-announcer.log](replay-announcer.log) | 目标出现一次播一次，黑图清空，返回后允许再播；aplay成功不等于本轮有人听清 |
| [announcer-expiry-summary.json](announcer-expiry-summary.json)、[announcer-expiry.log](announcer-expiry.log) | 域111直接注入JSON。持续25秒只播一次；断流约0.5秒清空，当前播放取消，排队旧目标丢弃；重复stamp不能达到3次确认 |
| [tts-probe.log](tts-probe.log) | 两句不同中文均报QTTSAudioGet 11212 / MSP_ERROR_AUTH_TRIAL_EXPIRED，工具退出1，不留下伪成功WAV |
| [tts-code.patch](tts-code.patch)、[tts-build.log](tts-build.log)、[tts-native-summary.json](tts-native-summary.json)、[tts-library.json](tts-library.json) | 原TTS源码修正失败返回/删除无效产物/不打印完成，CMake按架构链接并安装库；编译成功，实际加载ARM64库。原生节点两句测试均退出1、11212、false_done=false、新WAV=0；[原生日志0](tts-native-0.log)、[原生日志1](tts-native-1.log) |
| [nav-static.patch](nav-static.patch)、[nav-static-check.json](nav-static-check.json)、[nav-build.log](nav-build.log) | 实际包位于src/wheeltec_robot_nav2，默认关闭waypoint_cycle；四项降速配置安装读回正确、编译成功；未启动Nav2或验证实际速度 |
| [cleanup.json](cleanup.json)、[final-state.json](final-state.json) | 自己启动的相机收到SIGINT后没有完整退出，随后仅对经验证的本轮进程组TERM清理；最终无相机/检测/播报或底盘业务节点，/cmd_vel发布/订阅均0，仅ROS发现守护与检查节点 |

回放阶段切换时有一条前阶段在途正例（如blank首条），以图像stamp为准；随后为空，不是持续残留。过期/未来帧可能因已发送过image_stale而不重复产生消息，不把无消息统计误作未运行。

复现工具：[纯状态回归](../../../../tests/check_detection_state.py)、[隔离运行时对照](../../../../tests/probe_yolo_runtime.py)、[ROS播报集成试验](../../../../tests/probe_announcer_ros.py)、[MSC探针](../../../../tools/msc_tts_probe.py)。回放注入脚本见[replay_acceptance.py](replay_acceptance.py)，其中输入香蕉帧来自[原始证据](../../2026-11-30/banana-frame.jpg)。

授权诊断依据：车载SDK的msp_errors.h中11212定义为试用资源过期，亦与[讯飞官方错误说明](https://www.xfyun.cn/doc/asr/commandWord/Android-SDK.html)一致。没有修改AppID、音库、系统时间或尝试绕过授权；新有效资源需由团队提供。既有9类+4房间音频是后备，不代表任意中文合成成功。

取得有效资源后的复测命令（当前仍预期失败）：`python3 ~/tools/msc_tts_probe.py --text '语音测试成功' --output /tmp/tts_test.wav`。成功需无错误、非零PCM与合理时长，再实际核对中文内容；不以100KB作为所有短句的硬门槛。

部署一致性见[deployed-sha256.txt](deployed-sha256.txt)，四个车端工具与本地提交前字节一致。厂商源码/配置的本轮备份在`~/tools/backups/vision_voice_20261207/`，运行日志在`~/ros_field_logs/vision_voice_20261207/`。两个patch是从本车实际原文件产生的差异；新镜像需先核对内容，不盲目套用。nav改动对应源码目录`src/wheeltec_robot_nav2`，TTS对应`src/tts_make_ros2`，分别重新构建包名wheeltec_nav2和tts；构建不启动机器人。
