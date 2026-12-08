"""YOLO JSON检测帧解析：detect/task 两种模式共用同一份校验，纯Python可离线测试。

约定返回值 (labels, stamp)：
  * labels 为 None —— 该帧明确报告“没有目标”（detected=false 或 status!=ok），
    或帧本身不可用（抛 FrameError）。
  * labels 为 list —— 通过校验的九类标签（已按最低置信度过滤）。
  * stamp 为图像时间戳（纳秒整数），用于“不同stamp”确认与新鲜度判断。

与播报v3保持一致：先校验stamp（过期/未来即拒绝），再判断有无目标，
任一检测行非法则整帧作废（不采用部分行）。
"""
import json
import math

from detection_state import json_stamp


class FrameError(ValueError):
    """帧不可用：非法JSON、缺字段、stamp过期或未来、检测框非法。"""


def parse_yolo_frame(text, ros_now, min_score, allowed):
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        raise FrameError('invalid json')
    if not isinstance(data, dict):
        raise FrameError('payload not object')
    try:
        stamp = json_stamp(data, ros_now)
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise FrameError('invalid stamp: %s' % exc)
    if data.get('detected') is False or data.get('status', 'ok') != 'ok':
        return None, stamp
    rows = data.get('detections')
    if rows is None:
        rows = [data]
    if not isinstance(rows, list):
        raise FrameError('detections not list')
    labels = []
    for row in rows:
        try:
            label = row['label']
            score = float(row['score'])
            box = row['bbox_xyxy']
            if (not math.isfinite(score) or not 0 <= score <= 1 or len(box) != 4
                    or not all(math.isfinite(float(x)) for x in box)
                    or box[2] <= box[0] or box[3] <= box[1]):
                raise ValueError('invalid detection')
        except (KeyError, TypeError, ValueError, IndexError, OverflowError):
            raise FrameError('invalid detection row')
        if label in allowed and score >= min_score:
            labels.append(label)
    return labels, stamp
