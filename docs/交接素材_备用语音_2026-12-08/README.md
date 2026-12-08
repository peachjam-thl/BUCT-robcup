# 17条备用语音（2026-12-08）

按用户要求生成：出发1条、4房间×2点共8条、找到7种物品各1条、进入下一房间1条。

- 文本：`prompts.json`；格式、时长、SHA256及信号检查：`manifest.json`。
- 来源：Windows `Microsoft Huihui Desktop`，Rate=0、Volume=80；不是小车讯飞MSC合成。
- WAV均为PCM、16000Hz、单声道、16bit；共17条，总时长71.815秒。
- 小车备用目录：`/home/wheeltec/wheeltec_ros2/src/tts_make_ros2/audio/reserve_20261208/`。
- 只保存素材，没有自动接入任务、导航或识别。新17条尚未逐句人工听审。
- `found_scissors.wav`仅为剪刀播报素材；当前九类检测模型不包含剪刀。`found_water_cup.wav`也没有自动绑定到`cup`或`teacup`。
- 房间点位文件名只是语句编号，不证明机器人到达任何房间或点位。

将来人工播放单句示例（先用`aplay -l`确认USB声卡仍为`Device`）：

```bash
aplay -q -D plughw:CARD=Device,DEV=0 /home/wheeltec/wheeltec_ros2/src/tts_make_ros2/audio/reserve_20261208/depart_gogogo.wav
```

Windows重新生成：在本目录运行`powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\generate_prompts.ps1`；该命令仅为当前PowerShell进程设置执行策略，不修改系统策略。已有WAV时默认拒绝覆盖，确需重新生成才加`-Force`；重新生成后需重建manifest并重新核对哈希。

完整工作交接见上层[给DeepSeek的交接文档](../交接文档_固定语句播报与17条备用语音_给DeepSeek_2026-12-08.md)。
