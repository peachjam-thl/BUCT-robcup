#!/usr/bin/env bash
# 到场只读基线：不改配置、不发运动指令、不启动任何节点。
# 用法（小车 USB 或 Wi-Fi 登录后）：bash ~/tools/nav_field_baseline.sh
# 输出可直接粘贴进现场日志。
set -u
export ROS_DOMAIN_ID="${ROS_DOMAIN_ID:-10}"
source /opt/ros/humble/setup.bash 2>/dev/null
source "$HOME/wheeltec_ros2/install/setup.bash" 2>/dev/null

say() { printf '\n===== %s =====\n' "$*"; }

say "时间与主机"
date -Iseconds
uptime
hostname
ip -br addr show wlan0 2>/dev/null | head -2

say "现有节点（先看有没有重复）"
timeout 12 ros2 node list --no-daemon 2>/dev/null | sort

say "速度入口"
timeout 8 ros2 topic info /cmd_vel 2>&1 | head -4
timeout 8 ros2 topic info /cmd_vel_safe 2>&1 | head -4

say "关键话题频率"
for t in /scan /odom /odom_combined /imu/data; do
  printf '%-16s %s\n' "$t" "$(timeout 5 ros2 topic hz "$t" 2>&1 | grep 'average rate' | head -1)"
done

say "TF 链"
for pair in "base_footprint laser" "odom_combined base_footprint" "map base_footprint"; do
  set -- $pair
  echo "-- $1 -> $2"
  timeout 6 ros2 run tf2_ros tf2_echo "$1" "$2" 2>&1 | grep -A2 'Translation' | head -3
done

say "地图与导航生命周期"
timeout 8 ros2 topic info /map 2>&1 | head -3
for n in map_server amcl planner_server controller_server bt_navigator; do
  printf '%-18s %s\n' "$n" "$(timeout 6 ros2 lifecycle get "/$n" 2>&1 | tail -1)"
done

say "供电（按实际话题名读）"
for t in /PowerVoltage /battery_voltage /voltage; do
  v=$(timeout 4 ros2 topic echo "$t" --once 2>/dev/null | head -1)
  [ -n "$v" ] && echo "$t -> $v" && break
done

say "自动循环航点是否在跑（应为空）"
timeout 6 ros2 node list --no-daemon 2>/dev/null | grep -i waypoint_cycle || echo "(无 waypoint_cycle)"

say "完成：以上是只读快照，未启动或改动任何东西"
