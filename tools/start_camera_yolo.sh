#!/usr/bin/env bash
# 启动相机 + 修复版 BPU 识别节点，并持续打印 /yolo_result。
# 用法（车上）：bash ~/tools/start_camera_yolo.sh [文本类别，默认 banana]
# 边界与说明见 docs/视觉识物.md。
set -u
export ROS_DOMAIN_ID=${ROS_DOMAIN_ID:-10}
source /opt/ros/humble/setup.bash
source "$HOME/wheeltec_ros2/install/setup.bash"

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
WANT=${1:-banana}

if ! timeout 5s ros2 topic list 2>/dev/null | grep -q '^/camera/color/image_raw$'; then
  echo "启动相机（astra_camera gemini）..."
  setsid nohup ros2 launch astra_camera gemini.launch.xml > /tmp/camera.log 2>&1 < /dev/null &
  sleep 12
else
  echo "相机已在运行，跳过启动"
fi

if ! timeout 5s ros2 topic list 2>/dev/null | grep -q '^/camera/color/image_raw$'; then
  echo "相机未起来，先看 /tmp/camera.log；不发识别指令" >&2
  exit 1
fi

echo "启动识别节点（修复版，RGB 输入）..."
setsid nohup python3 "$HERE/yolo_bpu_detector_rgb.py" > /tmp/yolo_rgb.log 2>&1 < /dev/null &
sleep 8
echo "等待 /yolo_result（看到 label=$WANT 即为识别成功）；Ctrl+C 退出观察"
exec ros2 topic echo /yolo_result
