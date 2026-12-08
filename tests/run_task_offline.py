#!/usr/bin/env python3
"""电脑侧离线测试入口：串行跑任务模式与detect回归，不需要ROS、不连小车、不调声卡。

    python3 tests/run_task_offline.py [--output 目录]

任一用例失败即整体失败。--output 目录会写入 task-offline-summary.json 与各用例原始输出。
"""
import argparse
import json
import os
import pathlib
import subprocess
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
CASES = [
    ('detect 状态机回归（原有）', 'check_detection_state.py'),
    ('YOLO 帧校验（两模式共用）', 'check_yolo_frame.py'),
    ('task 状态机', 'check_task_state.py'),
    ('播放队列（假播放器）', 'check_playback_queue.py'),
    ('命令行与接线（ROS桩）', 'check_cli_tools.py'),
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=pathlib.Path, default=None)
    parser.add_argument('--print-summary', action='store_true',
                        help='把汇总JSON也打到stdout，便于在禁止写盘的沙箱里留证')
    parser.add_argument('--trace', action='store_true',
                        help='逐条打印每个用例的全部输出（配合TASK_TEST_VERBOSE=1）')
    args = parser.parse_args()
    results = []
    started = time.strftime('%Y-%m-%dT%H:%M:%S%z')
    for title, script in CASES:
        path = HERE / script
        began = time.monotonic()
        proc = subprocess.run([sys.executable, str(path)], capture_output=True,
                              text=True, encoding='utf-8', errors='replace',
                              env=dict(os.environ, PYTHONIOENCODING='utf-8'))
        results.append({
            'case': title,
            'script': script,
            'returncode': proc.returncode,
            'seconds': round(time.monotonic() - began, 2),
            'stdout': proc.stdout.strip(),
            'stderr': proc.stderr.strip(),
        })
        print('%-28s %s  %s' % (title, 'PASS' if proc.returncode == 0 else 'FAIL',
                                proc.stdout.strip().splitlines()[-1]
                                if proc.stdout.strip() else proc.stderr.strip()[:120]))
        if args.trace:
            for line in proc.stdout.strip().splitlines():
                print('    | %s' % line)
            for line in proc.stderr.strip().splitlines():
                print('    ! %s' % line)
    ok = all(item['returncode'] == 0 for item in results)
    summary = {
        'started_at': started,
        'python': sys.version.split()[0],
        'scope': '电脑侧离线，无ROS、无声卡、未部署到小车、未启动车轮/底盘/导航',
        'cases': results,
        'pass': ok,
    }
    if args.output:
        args.output.mkdir(parents=True, exist_ok=True)
        (args.output / 'task-offline-summary.json').write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        for item in results:
            stem = pathlib.Path(item['script']).stem
            (args.output / (stem + '.log')).write_text(
                item['stdout'] + ('\n[stderr]\n' + item['stderr']
                                  if item['stderr'] else '') + '\n', encoding='utf-8')
    print('整体：%s' % ('PASS' if ok else 'FAIL'))
    if args.print_summary:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
