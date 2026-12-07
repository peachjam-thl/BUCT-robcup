#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""厂商九类模型的静态检测节点，放~/tools直接运行。

使用车载pyeasy_dnn同步接口；每个图像stamp最多推理一次，过期不作正例。
主接口/yolo/detection为JSON，旧/yolo_result保留诊断兼容。
颜色顺序根因未确认；深度只作未配准估计，JSON的distance_valid固定false。
说明与验收边界见docs/视觉识物.md。
"""

import rclpy
from rclpy.node import Node
from rclpy.qos import QoSProfile, QoSReliabilityPolicy, QoSHistoryPolicy

from sensor_msgs.msg import Image
from std_msgs.msg import String
from cv_bridge import CvBridge

import cv2
import numpy as np
import threading
import time

import json
import hashlib
from hobot_dnn import pyeasy_dnn


def sigmoid(x):
    return 1.0 / (1.0 + np.exp(-x))


COLOR_TOPIC = '/camera/color/image_raw'
DEPTH_TOPIC = '/camera/depth/image_raw'   # 确认和你电脑端用的是同一个话题
RESULT_TOPIC = '/yolo_result'

# 你的 9 个类别，顺序严格对应模型训练时的顺序
CLASS_NAMES = [
    'apple',    # 0
    'banana',   # 1
    'book',     # 2
    'bottle',   # 3
    'cup',      # 4
    'keyboard', # 5
    'mouse',    # 6
    'orange',   # 7
    'teacup',   # 8
]


class Detection:
    def __init__(self, x1, y1, x2, y2, score, cls_id):
        self.x1 = float(x1)
        self.y1 = float(y1)
        self.x2 = float(x2)
        self.y2 = float(y2)
        self.score = float(score)
        self.cls_id = int(cls_id)


def bgr2nv12(image: np.ndarray) -> np.ndarray:
    """
    BGR -> NV12
    """
    h, w = image.shape[:2]
    area = h * w
    yuv420p = cv2.cvtColor(cv2.cvtColor(image, cv2.COLOR_BGR2RGB), cv2.COLOR_RGB2YUV_I420).reshape(
        (area * 3 // 2,)
    )
    y = yuv420p[:area]
    uv_planar = yuv420p[area:].reshape((2, area // 4))
    uv_packed = uv_planar.transpose((1, 0)).reshape((area // 2,))
    nv12 = np.zeros_like(yuv420p)
    nv12[:area] = y
    nv12[area:] = uv_packed
    return nv12


def bbox_iou(a: Detection, b: Detection) -> float:
    inter_x1 = max(a.x1, b.x1)
    inter_y1 = max(a.y1, b.y1)
    inter_x2 = min(a.x2, b.x2)
    inter_y2 = min(a.y2, b.y2)
    inter_w = max(0.0, inter_x2 - inter_x1)
    inter_h = max(0.0, inter_y2 - inter_y1)
    inter_area = inter_w * inter_h

    area_a = max(0.0, (a.x2 - a.x1)) * max(0.0, (a.y2 - a.y1))
    area_b = max(0.0, (b.x2 - b.x1)) * max(0.0, (b.y2 - b.y1))

    union = area_a + area_b - inter_area + 1e-6
    return inter_area / union


def nms(dets, iou_thres=0.45):
    if not dets:
        return []
    dets = sorted(dets, key=lambda d: d.score, reverse=True)
    keep = []
    while dets:
        best = dets.pop(0)
        keep.append(best)
        remain = []
        for d in dets:
            if bbox_iou(best, d) < iou_thres or d.cls_id != best.cls_id:
                remain.append(d)
        dets = remain
    return keep


class BPUYolo:
    """
    封装 BPU 推理 + YOLOv8 后处理
    """

    def __init__(
        self,
        model_path: str,
        num_classes: int,
        input_size=(640, 640),
        conf_thres=0.55,
        iou_thres=0.45,
    ):
        self.model_path = model_path
        self.num_classes = num_classes
        self.input_w, self.input_h = input_size
        self.conf_thres = conf_thres
        self.iou_thres = iou_thres

        self.model = pyeasy_dnn.load(self.model_path)[0]
        print(f"[BPU] 模型加载完成: {self.model_path}")

    def _reshape_output(self, output: np.ndarray) -> np.ndarray:
        """
        统一把 BPU 输出变成 [C, N] 形式，再交给 postprocess
        """
        if output.ndim == 4:
            output = output[0, :, :, 0]  # [1,C,N,1] -> [C,N]
        elif output.ndim == 3:
            output = output[0]           # [1,C,N]   -> [C,N]
        elif output.ndim == 2:
            pass                         # [C,N]
        elif output.ndim == 1:
            C = 4 + self.num_classes
            total = output.shape[0]
            assert total % C == 0, \
                f"输出长度 {total} 不能被通道数 {C} 整除"
            N = total // C
            output = output.reshape(C, N)
        else:
            raise RuntimeError(f"不支持的输出维度: {output.shape}")
        return output

    def postprocess(self, output: np.ndarray):
        """
        假设网络输出 (4+num_classes, N)，前 4 个为 cx,cy,w,h，
        且 **已经是 640x640 输入上的像素坐标**，不再乘 input_w/input_h。
        """
        output = self._reshape_output(output)   # [C, N]
        output = output.transpose(1, 0)         # [N, C]

        boxes = output[:, 0:4]   # [N,4]
        cls_scores_raw = output[:, 4:4 + self.num_classes]
        cls_scores = sigmoid(cls_scores_raw)

        cls_ids = np.argmax(cls_scores, axis=1)
        cls_confs = cls_scores[np.arange(cls_scores.shape[0]), cls_ids]

        keep = cls_confs > self.conf_thres
        boxes = boxes[keep]
        cls_ids = cls_ids[keep]
        cls_confs = cls_confs[keep]

        if boxes.shape[0] == 0:
            return []

        # ✅ 不再乘 self.input_w/self.input_h
        cx = boxes[:, 0]
        cy = boxes[:, 1]
        w = boxes[:, 2]
        h = boxes[:, 3]

        x1 = np.clip(cx - w / 2, 0, self.input_w - 1)
        y1 = np.clip(cy - h / 2, 0, self.input_h - 1)
        x2 = np.clip(cx + w / 2, 0, self.input_w - 1)
        y2 = np.clip(cy + h / 2, 0, self.input_h - 1)

        dets = [
            Detection(x1[i], y1[i], x2[i], y2[i], cls_confs[i], cls_ids[i])
            for i in range(len(cls_confs))
        ]
        dets = nms(dets, self.iou_thres)
        return dets

    def infer(self, frame_bgr: np.ndarray):
        h0, w0 = frame_bgr.shape[:2]

        resized = cv2.resize(frame_bgr, (self.input_w, self.input_h))
        nv12 = bgr2nv12(resized)

        output = self.model.forward(nv12)[0].buffer.copy()
        self.output_hash = hashlib.sha256(output.tobytes()).hexdigest()[:16]

        dets_640 = self.postprocess(output)

        scale_x = w0 / float(self.input_w)
        scale_y = h0 / float(self.input_h)

        dets = []
        for d in dets_640:
            dets.append(
                Detection(
                    d.x1 * scale_x,
                    d.y1 * scale_y,
                    d.x2 * scale_x,
                    d.y2 * scale_y,
                    d.score,
                    d.cls_id,
                )
            )
        return dets


class YoloBpuNode(Node):
    def __init__(self):
        super().__init__('yolo_bpu_node')

        self.bridge = CvBridge()

        self.latest_color_msg = None
        self.latest_depth_msg = None
        self.last_color_rx = 0.0
        self.processed_stamp = None
        self.stale_sent = False
        self.lock = threading.Lock()

        self.min_infer_interval = 0.1
        self.last_infer_time = 0.0

        self.log_interval = 0.3
        self.last_log_time = 0.0

        # 调试阶段：允许没有深度也发布 distance=-1
        self.require_depth = False

        # 只打印一次深度帧的基本信息
        self.printed_depth_info = False

        # ====== 加载 BPU YOLO 模型 ======
        model_path = '/home/wheeltec/wheeltec_ros2/yolov8n_detect_bayese_640x640_nv12.bin'
        num_classes = 9

        self.get_logger().info(f'加载 BPU YOLO 模型: {model_path}')
        self.yolo = BPUYolo(
            model_path=model_path,
            num_classes=num_classes,
            input_size=(640, 640),
            conf_thres=0.55,
            iou_thres=0.45,
        )
        self.get_logger().info('BPU 模型加载完成.')

        sensor_qos = QoSProfile(
            reliability=QoSReliabilityPolicy.BEST_EFFORT,
            history=QoSHistoryPolicy.KEEP_LAST,
            depth=1,
        )

        self.color_sub = self.create_subscription(
            Image, COLOR_TOPIC, self.color_callback, sensor_qos
        )
        self.depth_sub = self.create_subscription(
            Image, DEPTH_TOPIC, self.depth_callback, sensor_qos
        )

        self.result_pub = self.create_publisher(String, RESULT_TOPIC, 10)
        self.json_pub = self.create_publisher(String, '/yolo/detection', 10)

        self.stop_flag = False
        self.yolo_thread = threading.Thread(
            target=self.yolo_loop, daemon=True
        )
        self.yolo_thread.start()

    # ------------------ ROS 回调：只存 msg ------------------

    def color_callback(self, msg: Image):
        with self.lock:
            self.latest_color_msg = msg
            self.last_color_rx = time.monotonic()

    def depth_callback(self, msg: Image):
        with self.lock:
            self.latest_depth_msg = msg

    # ------------------ 辅助：降频打印“为什么跳过” ------------------

    def debug_skip(self, reason: str):
        now = time.time()
        if now - self.last_log_time > self.log_interval:
            self.get_logger().info(f'[SKIP] {reason}')
            self.last_log_time = now

    # ------------------ YOLO 推理线程（带节流） ------------------

    def yolo_loop(self):
        while rclpy.ok() and not self.stop_flag:
            now = time.time()

            if now - self.last_infer_time < self.min_infer_interval:
                time.sleep(0.001)
                continue
            self.last_infer_time = now

            t0 = now

            with self.lock:
                color_msg = self.latest_color_msg
                depth_msg = self.latest_depth_msg
                received = self.last_color_rx

            if color_msg is None:
                self.debug_skip('没有收到彩色图像')
                time.sleep(0.001)
                continue

            stamp = (color_msg.header.stamp.sec, color_msg.header.stamp.nanosec)
            age = (self.get_clock().now().nanoseconds -
                   (stamp[0] * 1000000000 + stamp[1])) / 1e9
            if time.monotonic() - received > 0.5 or age > 0.5 or age < -0.1:
                if not self.stale_sent:
                    self.publish_result(color_msg, [], 'image_stale')
                    self.stale_sent = True
                time.sleep(0.02)
                continue
            if self.processed_stamp is not None and stamp <= self.processed_stamp:
                time.sleep(0.005)
                continue
            self.processed_stamp = stamp
            self.stale_sent = False

            frame = self.bridge.imgmsg_to_cv2(
                color_msg, desired_encoding='bgr8'
            )

            depth_frame = None
            if depth_msg is not None:
                depth_frame = self.bridge.imgmsg_to_cv2(
                    depth_msg, desired_encoding='passthrough'
                )

            # 第一次拿到深度帧时，打印一下基本信息
            if depth_frame is not None and not self.printed_depth_info:
                h_d, w_d = depth_frame.shape[:2]
                self.get_logger().info(
                    f'[DEPTH] recv depth frame: shape=({h_d},{w_d}), '
                    f'dtype={depth_frame.dtype}'
                )
                center_val = float(depth_frame[h_d // 2, w_d // 2])
                self.get_logger().info(
                    f'[DEPTH] center raw value={center_val}'
                )
                self.printed_depth_info = True

            # ====== BPU YOLO 推理 ======
            try:
                dets = self.yolo.infer(frame)
            except Exception as exc:
                self.get_logger().error('infer failed: %s' % exc)
                self.publish_result(color_msg, [], 'infer_error')
                continue
            if (self.get_clock().now().nanoseconds -
                (stamp[0] * 1000000000 + stamp[1])) / 1e9 > 0.5:
                self.publish_result(color_msg, [], 'infer_stale')
                continue
            self.publish_result(color_msg, dets, 'ok')

            if len(dets) == 0:
                self.result_pub.publish(String(data='detected=0'))
                self.debug_skip('这一帧没有检测到目标')
                continue

            d0 = dets[0]
            cx_color = int((d0.x1 + d0.x2) / 2)
            cy_color = int((d0.y1 + d0.y2) / 2)

            cls_id0 = d0.cls_id
            score0 = d0.score

            if 0 <= cls_id0 < len(CLASS_NAMES):
                label = CLASS_NAMES[cls_id0]
            else:
                label = f'class_{cls_id0}'
            score = score0

            # ---------- 深度相关 ----------
            distance_m = -1.0

            if depth_frame is None:
                if self.require_depth:
                    self.debug_skip('没有收到深度图像，丢弃本帧')
                    continue
                else:
                    self.debug_skip('没有深度图像，distance=-1 仍然发布')
            else:
                h_color, w_color = frame.shape[:2]
                h_depth, w_depth = depth_frame.shape[:2]

                scale_x = float(w_depth) / float(w_color)
                scale_y = float(h_depth) / float(h_color)

                cx_depth = int(cx_color * scale_x)
                cy_depth = int(cy_color * scale_y)

                distance_m = self.get_distance_from_depth(
                    depth_frame, cx_depth, cy_depth
                )

                if distance_m < 0.0:
                    self.get_logger().info(
                        f'[DEPTH] invalid depth at ({cx_depth},{cy_depth}), '
                        f'publish distance=-1'
                    )

                if self.require_depth and distance_m < 0.0:
                    self.debug_skip('深度无效（无数据或超范围），丢弃本帧')
                    continue

            detected = True

            now_log = time.time()
            if now_log - self.last_log_time > self.log_interval:
                self.get_logger().info(
                    f'[DETECT] {label} score={score:.2f}, '
                    f'distance={distance_m:.2f} m'
                )
                self.last_log_time = now_log

            msg_out = String()
            msg_out.data = (
                f'detected={int(detected)}, '
                f'label={label}, '
                f'score={score:.2f}, '
                f'distance={distance_m:.2f}'
            )
            self.result_pub.publish(msg_out)

            t1 = time.time()
            fps = 1.0 / max(t1 - t0, 1e-6)
            self.get_logger().debug(f'BPU YOLO FPS ~ {fps:.1f}')

    def publish_result(self, image, dets, status):
        rows = [{'class_id': d.cls_id, 'label': CLASS_NAMES[d.cls_id],
                 'score': d.score, 'bbox_xyxy': [d.x1,d.y1,d.x2,d.y2]}
                for d in dets if 0 <= d.cls_id < len(CLASS_NAMES)]
        payload = {'stamp': {'sec': image.header.stamp.sec,
                             'nanosec': image.header.stamp.nanosec},
                   'frame_id': image.header.frame_id,
                   'image_width': image.width, 'image_height': image.height,
                   'detected': bool(rows), 'status': status, 'detections': rows,
                   'distance_m': None, 'distance_valid': False,
                   'output_hash': getattr(self.yolo, 'output_hash', None)}
        payload.update(rows[0] if rows else
                       {'class_id': None, 'label': None, 'score': None, 'bbox_xyxy': None})
        self.json_pub.publish(String(data=json.dumps(payload, allow_nan=False)))
        if status != 'ok': self.result_pub.publish(String(data='detected=0'))

    # ------------------ 未配准深度估计，仅供旧接口诊断 ------------------

    def get_distance_from_depth(self, depth_frame, cx, cy):
        """
        - 用 21x21 小窗口取中位数（更抗噪声 + 更抗轻微偏移）
        - 自动判断深度单位（米 or 毫米）
        - 直接返回距离（米）
        """
        h, w = depth_frame.shape[:2]

        cx = max(0, min(w - 1, cx))
        cy = max(0, min(h - 1, cy))

        # ✅ 窗口调大：21x21
        size = 21
        x_start = max(0, cx - size // 2)
        x_end = min(w, cx + size // 2 + 1)
        y_start = max(0, cy - size // 2)
        y_end = min(h, cy + size // 2 + 1)

        patch = depth_frame[y_start:y_end, x_start:x_end].astype(np.float32)
        valid = patch[patch > 0]

        if valid.size == 0:
            self.get_logger().info(
                f'[DEPTH] empty patch at ({cx},{cy}), '
                f'window=({x_start}:{x_end},{y_start}:{y_end})'
            )
            return -1.0

        depth_mean = float(np.median(valid))

        if depth_mean < 10.0:
            distance_m = depth_mean
            unit = "m"
        else:
            distance_m = depth_mean / 1000.0
            unit = "mm"

        self.get_logger().info(
            f'[DEPTH] raw_mean={depth_mean:.3f} {unit} -> '
            f'{distance_m:.3f} m at ({cx},{cy})'
        )

        return distance_m

    def destroy_node(self):
        self.stop_flag = True
        self.yolo_thread.join(timeout=2)
        return super().destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = YoloBpuNode()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
