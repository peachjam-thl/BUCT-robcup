# 项目资料索引

[返回项目首页](../README.md) · [最新日志](../日志/2026-12-08.md) · [日志时间线](../日志/README.md)

更新至2026-12-08；固定语句已部署，新增17条备用语音及DeepSeek交接，导航保留历史基线。日程为11日答辩、13日比赛；历史记录保留原条件，操作前以最新日志和实际节点为准。

## 项目计划与验收

| 文件 / 目录 | 内容 |
| --- | --- |
| [答辩与比赛倒排计划](答辩与比赛倒排计划.md) | 下一次工作首选入口：11日答辩、13日比赛，导航/视觉/语音并行、材料截止和实车演练 |
| [本次比赛：全实物任务与验收清单](本次比赛_全实物任务与验收清单.md) | 12月8日用户确认无二维码；正式实物清单、模型覆盖、真实相机task、位置及导航闭环是当前主线 |
| [12月8日下午导航恢复执行卡](12月8日下午导航恢复执行卡.md) | 下午优先：基线→低速试跑/停稳→短导航往返/取消→3轮复现→按条件接实物；当前为准备，未新增运动验收 |
| [交接任务_识图与语音_2026-12-07.md](交接任务_识图与语音_2026-12-07.md) | **可独立执行的任务单**（交给外部 AI/队员）：切 `/yolo/detection` JSON 管线并修旧结果残留、诊断离线 MSC TTS 11212、禁用 `waypoint_cycle` 与降速参数；含命令、判据、禁区 |
| [固定语句播报与17条备用语音：最新DeepSeek交接](交接文档_固定语句播报与17条备用语音_给DeepSeek_2026-12-08.md) | 本聊天完整交接：17条已存入小车的文件/文本/调用清单、USB声卡、task部署证据、未完成听审及SIGINT清理缺陷 |
| [固定语句结合现有音频：原DeepSeek执行单](交接任务_固定语句结合现有音频_给DeepSeek_2026-12-07.md) | 原始设计与约束；已实施部分以12月8日最新交接和证据为准 |
| [执行计划表.md](../执行计划表.md) | 当前进度、角色认领与验收回填；旧D1—D28保留为任务索引，当前日历见倒排计划 |
| [下一阶段优化执行卡](下一阶段优化执行卡.md) | 当前恢复前置、导航取消/停稳、视觉与语音并行交付及完成标准 |
| [项目启动指南.md](../项目启动指南.md) | 从「打开终端」到「完整寻物任务」的分阶段实施建议、官方资料索引与一个月节奏 |
| [整车验收记录.md](../整车验收记录.md) | 软硬件、通信、网络、命令与阶段验收的实际情况记录（空白项为「未确认」） |

## 建图、定位与导航

| 文件 / 目录 | 内容 |
| --- | --- |
| [maps/2026-11-22/](../maps/2026-11-22/README.md) | 起始测试检查点：位姿图原件及配套文件；不是当前使用的正式场地地图 |
| [maps/2026-11-23/](../maps/2026-11-23/README.md) | 第一份场地地图：PGM/YAML、位姿图原件及压缩版、预览，含建图条件与已知限制 |
| [docs/Nav2单点导航验证.md](../docs/Nav2单点导航验证.md) | 专题：地图重载、AMCL、两次单点导航结果及取消/异常等未验证项 |
| [docs/示例场地建图准备.md](../docs/示例场地建图准备.md) | 例图尺寸、非比例采集顺序、静态勘场和建图前检查 |

## 视觉识物

| 文件 / 目录 | 内容 |
| --- | --- |
| [docs/视觉识物.md](../docs/视觉识物.md) | 相机 + BPU YOLOv8 九类识别：香蕉输出0.68、深度估计0.58 m；输入处理根因与配准待复核 |
| [docs/二维码识别与播报.md](../docs/二维码识别与播报.md) | 二维码解码 + 中文播报：真实相机实测、尺寸约束（码宽≥150 px）、播报去重规则 |
| [tools/qr_detector.py](../tools/qr_detector.py) | 二维码检测：原图→补白边→定位裁剪放大三级解码，发 `/qr_result`（含 `qr=0` 清旧） |
| [tools/target_announcer.py](../tools/target_announcer.py) | 播报节点：连续确认、一次出现只播一次、异步队列 `aplay` 预生成中文 |
| [tools/detection_state.py](../tools/detection_state.py) | 纯Python目标生命周期：不同stamp确认、过期、队列代次与冷却 |
| [tools/msc_tts_probe.py](../tools/msc_tts_probe.py) | 现有MSC离线库诊断；错误退出、不留伪WAV、不改授权，当前11212资源过期 |
| [check_detection_state.py](../tests/check_detection_state.py) | 离线回归：重复/倒序stamp、过期、旧队列和冷却 |
| [probe_yolo_runtime.py](../tests/probe_yolo_runtime.py) | 板端独立进程黑/白/黑对照，不运行ROS或运动 |
| [probe_announcer_ros.py](../tests/probe_announcer_ros.py) | 域111隔离注入JSON，验证25秒去重、断流清空与队列取消；会调用指定声卡 |

## 厂商标准操作整理

| 文件 / 目录 | 内容 |
| --- | --- |
| [docs/在线文档操作总结_识图与语音合成_2026-12-07.md](在线文档操作总结_识图与语音合成_2026-12-07.md) | **厂商参考**（S1 建图 / S2 定位航点 / S3 YOLO 识物 / S4 语音播报）：包名与路径、启动命令、`/yolo/detection` JSON 字段、离线 MSC TTS 的授权与音库要求、`waypoint_cycle` 误触发等坑。整理自在线文档，**未在本车逐项验证**；与本车实测冲突时以实测为准 |

## 连接与系统维护

| 文件 / 目录 | 内容 |
| --- | --- |
| [docs/无线遥控与热点接入.md](../docs/无线遥控与热点接入.md) | 小车做 AP / 连手机热点两种方案、`ROS_DOMAIN_ID=10` 的坑、键盘孤儿与时间跳变的处理 |
| [docs/APT主源恢复记录.md](../docs/APT主源恢复记录.md) | 主源损坏与备份恢复、NTP/RTC及重启连接记录 |
| [docs/USB直连与SSH登录.md](../docs/USB直连与SSH登录.md) | 已跑通的 Windows USB 网络配置、SSH 登录流程与后续诊断命令 |
| [docs/WiFi恢复与联网验证.md](../docs/WiFi恢复与联网验证.md) | 无线不可用诊断、恢复操作顺序、2026-11-17 联网与时间验证结果 |

## 底盘、雷达与TF

| 文件 / 目录 | 内容 |
| --- | --- |
| [docs/原始模型与静态TF.md](../docs/原始模型与静态TF.md) | 专题：原配置优先、静态模型启动，三项实际数据与 RViz 联合显示已完成 |
| [docs/雷达静态验收.md](../docs/雷达静态验收.md) | 已跑通的驱动与 RViz 配置，剩余距离、方向、高度检查 |
| [docs/D3门控与统一启动.md](../docs/D3门控与统一启动.md) | 专题：请求/输出分离、默认禁动、静态启动、后续架空复测及未覆盖边界 |
| [docs/底盘启动与架空验收.md](../docs/底盘启动与架空验收.md) | 实际启动入口、驱动源码初检、静止反馈、三轴测试和待验证停止保护 |
| [docs/停转确认与指令断流执行卡.md](../docs/停转确认与指令断流执行卡.md) | D1 yaw 实际停转确认与 D2 指令断流停车的逐步执行卡、判定口径、证据回填与边界 |
| [docs/指令看门狗.md](../docs/指令看门狗.md) | 上位机 `/cmd_vel` 看门狗：行为、启动、实机验证结果与保护边界 |

## 阶段记录与证据

| 文件 / 目录 | 内容 |
| --- | --- |
| [docs/2026-11-18_19阶段总结.md](../docs/2026-11-18_19阶段总结.md) | 两日成果、失败与边界、证据入口及暂停后的接手步骤 |
| [日志/](../日志/) | 每日工作记录 `YYYY-MM-DD.md`；原始证据按日期归档在 [日志/证据/](../日志/证据/) |

## 工具与离线检查

| 文件 / 目录 | 内容 |
| --- | --- |
| [tools/rviz/static_check.rviz](../tools/rviz/static_check.rviz) | 静态检查 RViz 配置：Fixed Frame `base_footprint`、RobotModel、TF、LaserScan(`/scan`) |
| [tools/vendor_model_static.launch.py](../tools/vendor_model_static.launch.py) | 读取安装版原参数，仅启动模型/TF；已实机启动并在 2026-11-21 采得静态 TF 与关节数据 |
| [tests/check_vendor_model_static.py](../tests/check_vendor_model_static.py) | 原参数读取、重复子帧、冲突拒绝及静态启动节点白名单的离线检查 |
| [tools/cmd_vel_gate.py](../tools/cmd_vel_gate.py) | D3新门控，默认禁动、手动授权、异常锁定；基本架空流程有实测，其余故障待验收 |
| [tools/guarded_base.launch.py](../tools/guarded_base.launch.py) | 统一启动门控及重映射后的安装版最小底盘，不改厂商文件 |
| [tests/check_cmd_vel_gate.py](../tests/check_cmd_vel_gate.py) | 新门控离线状态与故障检查，不代替ROS/实车验收 |
| [tools/mapping-preflight.sh](../tools/mapping-preflight.sh) | 只读建图盘点，不发运动指令 |
| [tools/base_forward_probe.py](../tools/base_forward_probe.py) | 有时长/速度限制的架空三轴测试及CSV/目视记录；历史--watchdog参数不用于新D3链路；退出尝试重复零速，不能替代下位机保护 |
| [tools/cmd_vel_watchdog.py](../tools/cmd_vel_watchdog.py) | 历史同话题看门狗，有自订阅计时局限；新测试改用分离式 D3 门控 |
| [tools/yolo_bpu_detector_rgb.py](../tools/yolo_bpu_detector_rgb.py) | 厂商九类BPU识别节点副本；颜色处理根因待复核 |
| [tools/start_camera_yolo.sh](../tools/start_camera_yolo.sh) | 一键起相机 + 识别并打印 /yolo_result |
| [tools/map_relocalize.py](../tools/map_relocalize.py) | 只读全局重定位：用一帧 `/scan` 在已知空闲栅格上粗搜 (x,y,yaw) |
| [tools/controller_death_test.py](../tools/controller_death_test.py) | 历史停发消息测试；实际不是进程强杀，不能作为 MCU 独立保护证据 |
| [tests/check_forward_probe.py](../tests/check_forward_probe.py) | 不连接机器人、不依赖 ROS 的脚本控制流程模拟检查 |
| [tests/check_cmd_vel_watchdog.py](../tests/check_cmd_vel_watchdog.py) | 看门狗判定逻辑的离线检查（启动保持、超时触发、释放、边界） |
| [tools/board-check.sh](../tools/board-check.sh) | 板端只读体检：时间、网络、NetworkManager、无线内核层、服务、驱动、路由 DNS、ROS、工作空间与设备 |
| [tools/pc-link-check.ps1](../tools/pc-link-check.ps1) | 电脑侧链路自检：USB 网卡是否就位、地址是否配对、板卡是否可达 |
| [tools/map_status.py](../tools/map_status.py) | 只读建图状态：地图尺寸/已知比例、位姿、雷达、`map→odom→base→laser` TF 链；已实机使用 |
| [tools/localization_check.py](../tools/localization_check.py) | 只读定位对齐检查：激光点变换到 map 后统计命中占用栅格比例与中位距离 |
| [path_sim.py](../tools/path_sim.py) | 旧地图离散几何检查；步长、连续扫掠与路径CSV复现存在限制，不作为实车通过证据 |
| [check_cmd_vel_gate_imports.py](../tests/check_cmd_vel_gate_imports.py) | Humble导入分支离线检查 |
| [wifi_ap_up.sh](../tools/wifi_ap_up.sh) / [wifi_ap_down.sh](../tools/wifi_ap_down.sh) / [wifi_join_hotspot.sh](../tools/wifi_join_hotspot.sh) | AP与共同热点的配置辅助脚本；修改网络前先查当前连接和进程 |
| [restore_apt_sources.sh](../tools/restore_apt_sources.sh) | APT主源恢复辅助，执行前读恢复记录；不作为常规导航启动步骤 |

## 使用与维护

- 原始车身参数已有记录时沿用安装版原文件，缺失或冲突才针对核查；不以示例图、粗测或仿真近似值覆盖。
- 工具已入库不等于已在车端部署或验收；离线检查不代替实车输出。
- 新成果先写当日日志并附证据，再同步首页、执行计划、验收和相关专题；旧日志不改写成新的实测。
- 项目原创材料采用[MIT许可证](../LICENSE)，第三方内容保留原许可。密码、热点口令和令牌不入库。
