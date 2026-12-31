"""升级终端包后重新运行。只调整现有空闲线程的计时，不绕过服务的请求锁。"""
from pathlib import Path
import argparse

TARGET = Path(__file__).resolve().parents[2] / 'bench/strata-terminal/serve/server.py'
SETTING = '    svc.start_idle_unload()\n    svc.start_vision_idle()'
ENABLED = '''    svc.adaptive_idle = cfg.get("adaptive_idle") is True and a.idle_unload is None
    svc.start_idle_unload()
    svc.start_vision_idle()'''
OLD = '''        print(f"[strata] the model unloads after {self.idle_unload_s} s without requests", flush=True)

        def loop():
            while True:
                time.sleep(max(1.0, min(30.0, self.idle_unload_s / 4)))
                try:
                    self.unload(idle_for=self.idle_unload_s)'''
NEW = '''        adaptive = getattr(self, "adaptive_idle", False) and self.idle_unload_s == 300
        interval = 10 if adaptive else max(1.0, min(30.0, self.idle_unload_s / 4))
        if adaptive:
            print("[strata] adaptive idle: Windows available RAM, 60/120/300/900 s", flush=True)
        else:
            print(f"[strata] the model unloads after {self.idle_unload_s} s without requests", flush=True)

        def loop():
            from collections import deque
            # Four readings span 30 s. Recover immediately; shorten only after sustained pressure.
            limits = deque(maxlen=4)
            previous = None
            while True:
                time.sleep(interval)
                timeout = self.idle_unload_s
                if adaptive:
                    if not self.loaded():
                        limits.clear()
                        previous = None
                        continue
                    try:
                        from serve.telemetry import _CpuRamFallback
                        used, total = _CpuRamFallback.ram()
                        if not (0 <= used <= total and total > 0):
                            raise ValueError("invalid memory reading")
                        free = (total - used) // 1048576
                        limits.append(900 if free >= 4096 else 300 if free >= 3072 else 120 if free >= 2048 else 60)
                        timeout = max(limits) if len(limits) == 4 else 900
                    except (ImportError, AttributeError, OSError, TypeError, ValueError):
                        limits.clear()
                        free = "unknown"
                    if timeout != previous:
                        print(f"[strata] adaptive idle: {free} MiB available, timeout {timeout:g} s", flush=True)
                        previous = timeout
                    if timeout <= 120:
                        try:
                            # Give Windows one sample to return the reader's RAM before evicting the model.
                            if self._vision_idle_down(pressure=True) == "down":
                                continue
                        except Exception as e:
                            print(f"[strata] images: early release failed: {e}", flush=True)
                try:
                    self.unload(idle_for=timeout)'''


VISION = [
    ('def _vision_idle_down(self, force: bool = False) -> str:',
     'def _vision_idle_down(self, force: bool = False, *, pressure: bool = False) -> str:'),
    ('''        if not force and time.time() - self.last_image_at < v.elastic_idle_s:
            return "busy"
        if not self.fifo.acquire(blocking=False):
            return "busy"
        try:
            v.unload()''',
     '''        if not self.fifo.acquire(blocking=False):
            return "busy"
        try:
            # A second picture may have finished while we were acquiring the turn.
            if not (self.vision_held or v.alive()):
                return "nothing"
            idle_s = min(30, v.elastic_idle_s) if pressure else v.elastic_idle_s
            if not force:
                with self.status_lock:
                    if self.status.get("busy") or self.status.get("queued"):
                        return "busy"
                if time.time() - self.last_image_at < idle_s:
                    return "busy"
            v.unload()'''),
    ('after {v.elastic_idle_s:g} s without a picture{back}',
     "after {idle_s:g} s without a picture{back}{' (low RAM)' if pressure else ''}"),
    ('''                                self._vision_up()         # an elastic encoder is not running until a picture needs it
                                self.vision.encode(src)''',
     '''                                self._vision_up()         # an elastic encoder is not running until a picture needs it
                                try:
                                    self.vision.encode(src)
                                finally:
                                    self.last_image_at = time.time()'''),
]


def apply(data, undo=False):
    newline = b'\r\n' if b'\r\n' in data else b'\n'
    for before, after in [(SETTING, ENABLED), (OLD, NEW), *VISION]:
        old, new = (x.encode().replace(b'\n', newline) for x in (before, after))
        if data.count(new) == 1:
            if undo:
                data = data.replace(new, old, 1)
        elif data.count(old) == 1:
            if not undo:
                data = data.replace(old, new, 1)
        else:
            raise ValueError('终端包的空闲逻辑不匹配，未写入')
    compile(data, str(TARGET), 'exec')
    return data


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--undo', action='store_true')
    args = parser.parse_args()
    original = TARGET.read_bytes()
    updated = apply(original, args.undo)
    if original != updated:
        if TARGET.read_bytes() != original:
            raise RuntimeError('文件已变动，停止写入')
        TARGET.write_bytes(updated)
    print('已更新' if original != updated else '无需重复修改')
