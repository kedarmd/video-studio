"""Linux /dev/uinput relative pointer & wheel helper for Wayland/Hyprland.

Uses REL_X/REL_Y with hyprctl monitor origin + cursorpos closed-loop
calibration so monitor-local (x, y) coordinates land accurately even with
multi-monitor layouts and negative monitor offsets.
"""
import fcntl
import json
import os
import struct
import subprocess
import time

UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_RELBIT = 0x40045566
UI_DEV_SETUP = 0x405C5503
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502

EV_SYN, EV_KEY, EV_REL = 0x00, 0x01, 0x02
SYN_REPORT = 0x00
BTN_LEFT, BTN_RIGHT = 0x110, 0x111
REL_X, REL_Y, REL_WHEEL = 0x00, 0x01, 0x08
BUS_USB = 0x03


def _hypr_json(cmd):
    out = subprocess.check_output(["hyprctl", cmd, "-j"], text=True)
    return json.loads(out)


def _cursor_pos():
    out = subprocess.check_output(["hyprctl", "cursorpos"], text=True).strip()
    x, y = (int(v.strip()) for v in out.split(","))
    return x, y


def _resolve_monitor(monitor=None, workspace=None):
    monitors = _hypr_json("monitors")
    if workspace is not None:
        for ws in _hypr_json("workspaces"):
            if ws.get("id") == workspace:
                monitor = ws.get("monitor")
                break
    if monitor is not None:
        for m in monitors:
            if m.get("name") == monitor:
                return m
    for m in monitors:
        if m.get("focused"):
            return m
    return monitors[0]


class UInputMouse:
    def __init__(self, width=1920, height=1080, monitor=None, workspace=None):
        mon = _resolve_monitor(monitor=monitor, workspace=workspace)
        self.origin_x = int(mon.get("x", 0))
        self.origin_y = int(mon.get("y", 0))
        self.width = int(mon.get("width", width))
        self.height = int(mon.get("height", height))

        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
        fcntl.ioctl(self.fd, UI_SET_KEYBIT, BTN_LEFT)
        fcntl.ioctl(self.fd, UI_SET_KEYBIT, BTN_RIGHT)
        fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_REL)
        fcntl.ioctl(self.fd, UI_SET_RELBIT, REL_X)
        fcntl.ioctl(self.fd, UI_SET_RELBIT, REL_Y)
        fcntl.ioctl(self.fd, UI_SET_RELBIT, REL_WHEEL)

        fcntl.ioctl(
            self.fd,
            UI_DEV_SETUP,
            struct.pack("4H80sI", BUS_USB, 0x1234, 0x5679, 1, b"video-studio-mouse", 0),
        )
        fcntl.ioctl(self.fd, UI_DEV_CREATE)
        time.sleep(0.2)

    def _emit(self, ev_type, code, value):
        now = time.time()
        os.write(self.fd, struct.pack("llHHi", int(now), int((now % 1) * 1_000_000), ev_type, code, value))

    def _syn(self):
        self._emit(EV_SYN, SYN_REPORT, 0)

    def _move_rel(self, dx, dy):
        if dx == 0 and dy == 0:
            return
        if dx:
            self._emit(EV_REL, REL_X, int(dx))
        if dy:
            self._emit(EV_REL, REL_Y, int(dy))
        self._syn()

    def move_to(self, x, y, duration=0.35, steps=24):
        target_x = self.origin_x + int(round(x))
        target_y = self.origin_y + int(round(y))
        cur_x, cur_y = _cursor_pos()

        last_x, last_y = cur_x, cur_y
        for i in range(1, steps + 1):
            t = i / steps
            e = t * t * (3 - 2 * t)
            nx = int(round(cur_x + (target_x - cur_x) * e))
            ny = int(round(cur_y + (target_y - cur_y) * e))
            self._move_rel(nx - last_x, ny - last_y)
            last_x, last_y = nx, ny
            time.sleep(duration / steps)

        # Closed-loop correction in case compositor acceleration scaled any step
        for _ in range(4):
            time.sleep(0.02)
            ax, ay = _cursor_pos()
            err_x, err_y = target_x - ax, target_y - ay
            if abs(err_x) <= 1 and abs(err_y) <= 1:
                break
            self._move_rel(err_x, err_y)

    def click(self, x=None, y=None, duration=0.3, button=BTN_LEFT):
        if x is not None and y is not None:
            self.move_to(x, y, duration=duration)
        time.sleep(0.06)
        self._emit(EV_KEY, button, 1)
        self._syn()
        time.sleep(0.05)
        self._emit(EV_KEY, button, 0)
        self._syn()

    def scroll(self, delta, steps=1, delay=0.06):
        for _ in range(steps):
            self._emit(EV_REL, REL_WHEEL, delta)
            self._syn()
            time.sleep(delay)

    def close(self):
        try:
            fcntl.ioctl(self.fd, UI_DEV_DESTROY)
        finally:
            os.close(self.fd)
