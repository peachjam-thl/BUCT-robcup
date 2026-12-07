#!/usr/bin/env python3
"""二维码检测节点（只读相机画面，不做运动控制）。

订阅 /camera/color/image_raw，用 OpenCV QRCodeDetector 解码，
发布 /qr_result（std_msgs/String）：
    qr=1,text=<内容>    解到码（命中后 1.5 s 内按 ~2.5 Hz 稳定重发）
    qr=0                当前画面没有码（每秒至少一次，用于清除旧结果）

为什么要有"稳定重发"：OpenCV 对同一张码的解码会抖，逐帧判定的结果是
1/0 闪烁；下游的"连续确认"就没法用。这里把一次命中保持 1.5 s，
既能让下游稳定确认，又能在目标移走 1.5 s 后自动清空。

用法（车上）：
    export ROS_DOMAIN_ID=10
    source /opt/ros/humble/setup.bash && source ~/wheeltec_ros2/install/setup.bash
    python3 ~/tools/qr_detector.py
"""
import time

import cv2
import rclpy
from cv_bridge import CvBridge
from rclpy.node import Node
from rclpy.qos import HistoryPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import Image
from std_msgs.msg import String

HOLD = 1.5      # 一次命中后保持 qr=1 的秒数
REPUB = 0.4     # 保持期间的重发间隔（约 2.5 Hz）


class QrDetector(Node):
    def __init__(self):
        super().__init__('qr_detector')
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT,
                         history=HistoryPolicy.KEEP_LAST)
        self.bridge = CvBridge()
        self.detector = cv2.QRCodeDetector()
        self.pub = self.create_publisher(String, '/qr_result', 10)
        self.create_subscription(Image, '/camera/color/image_raw', self.on_image, qos)
        self.current_text = None
        self.last_hit = 0.0
        self.last_pub = 0.0
        self.frames = 0
        self.hits = 0
        self.get_logger().info('qr_detector 启动，等待 /camera/color/image_raw')

    def on_image(self, msg):
        self.frames += 1
        try:
            img = self.bridge.imgmsg_to_cv2(msg, 'bgr8')
        except Exception as exc:  # noqa: BLE001
            self.get_logger().warn('图像转换失败: %s' % exc)
            return

        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        text = self.decode(gray)

        now = time.time()
        if text:
            self.hits += 1
            self.current_text = text
            self.last_hit = now

        if self.current_text and now - self.last_hit < HOLD:
            if now - self.last_pub > REPUB:
                self.publish('qr=1,text=%s' % self.current_text)
                self.last_pub = now
        elif now - self.last_pub > 1.0:
            self.publish('qr=0')
            self.last_pub = now
            self.current_text = None

        if self.frames % 120 == 0:
            self.get_logger().info('frames=%d hits=%d current=%s'
                                   % (self.frames, self.hits, self.current_text))

    def decode(self, gray):
        """多级尝试：原图 → 补白边 → 定位后裁剪放大再解。

        实测：手机屏上的码在 0.8 m 处只有约 3 px/模块，OpenCV 能找到定位点
        但解不出内容；把定位到的区域裁出来放大 4–6 倍并二值化后就能解。
        """
        try:
            text, _pts, _ = self.detector.detectAndDecode(gray)
            if text:
                return text
        except Exception:  # noqa: BLE001
            pass

        # 2) 补白边（针对静区不足）
        pad = max(20, int(0.08 * min(gray.shape[:2])))
        padded = cv2.copyMakeBorder(gray, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=255)
        try:
            text, _pts, _ = self.detector.detectAndDecode(padded)
            if text:
                return text
        except Exception:  # noqa: BLE001
            pass

        # 3) 定位 → 裁剪 → 放大 → 二值化 → 再解
        try:
            ok, pts = self.detector.detect(gray)
        except Exception:  # noqa: BLE001
            return ''
        if not ok or pts is None:
            return ''
        pts = pts.reshape(-1, 2)
        x0, y0 = pts.min(axis=0)
        x1, y1 = pts.max(axis=0)
        margin = 12
        x0 = max(0, int(x0) - margin); y0 = max(0, int(y0) - margin)
        x1 = min(gray.shape[1], int(x1) + margin); y1 = min(gray.shape[0], int(y1) + margin)
        crop = gray[y0:y1, x0:x1]
        if crop.size == 0:
            return ''
        for scale in (4, 6):
            big = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            _, big = cv2.threshold(big, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            try:
                text, _pts, _ = self.detector.detectAndDecode(big)
                if text:
                    return text
            except Exception:  # noqa: BLE001
                continue
        return ''

    def publish(self, text):
        msg = String()
        msg.data = text
        self.pub.publish(msg)


def main():
    rclpy.init()
    node = QrDetector()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    main()
