#!/usr/bin/env python3
"""TW220 power-key handler: short press = suspend, long press >=1.5s = shutdown dialog.

Reads the PMIC pwrkey input device directly (needs root; the device has no user
ACL). To make this the sole handler, GNOME's power-button-action is set to
'nothing' and logind HandlePowerKey/HandlePowerKeyLongPress to 'ignore'.

  release before LONG_SEC  -> systemctl suspend (s2idle; no swap => not hibernate)
  held >= LONG_SEC         -> gnome-session-quit --power-off (confirmation dialog)
                              run inside the graphical user's session bus.

Env: PWRKEY_DEV (override device path; default = auto-discover by name),
     PWRKEY_LONG_SEC (1.5), PWRKEY_USER (tw220),
     PWRKEY_DRY=1 (log actions, do not execute).

The pwrkey input event number is NOT stable across boots/resumes (was event6,
became event5 after a reboot while event6 turned into pmic_resin). So we discover
the device by its name "pmic_pwrkey" under /sys/class/input and re-check while
idle, reopening if it moved to another event node.
"""
import os, pwd, struct, select, subprocess, sys, time, glob

DEV_OVERRIDE = os.environ.get("PWRKEY_DEV")
LONG_SEC = float(os.environ.get("PWRKEY_LONG_SEC", "1.5"))
USER = os.environ.get("PWRKEY_USER", "tw220")
DRY = os.environ.get("PWRKEY_DRY") == "1"

EV_KEY, KEY_POWER = 0x01, 116
# arm64 内核 input_event = timeval(2x8)+u16+u16+s32 = 24B。必须用 q(8B)：
# struct 的 '<' 前缀走标准尺寸，l 只有 4B → '<llHHi' 仅 16B 会错位读不到按键。
FMT = "<qqHHi"
SZ = struct.calcsize(FMT)
assert SZ == 24, "input_event must be 24 bytes on arm64, got %d" % SZ
ACTIONS = []


def log(msg):
    print("tw220-powerkey: " + msg, flush=True)


def find_pwrkey():
    """Return /dev/input/eventN whose device name is pmic_pwrkey, or None."""
    if DEV_OVERRIDE:
        return DEV_OVERRIDE
    best = None
    for name_path in sorted(glob.glob("/sys/class/input/event*/device/name")):
        try:
            with open(name_path) as f:
                name = f.read().strip()
        except OSError:
            continue
        event = name_path.split("/")[4]          # .../eventN/device/name
        dev = "/dev/input/" + event
        if name == "pmic_pwrkey":
            return dev
        if best is None and "pwrkey" in name.lower():
            best = dev
    return best


def suspend():
    ACTIONS.append("suspend")
    log("short press -> suspend")
    if not DRY:
        subprocess.run(["systemctl", "suspend"], check=False)


def dialog():
    ACTIONS.append("dialog")
    log("long press -> shutdown dialog")
    if DRY:
        return
    try:
        uid = pwd.getpwnam(USER).pw_uid
    except KeyError:
        uid = 1000
    # sudo 的 env_reset 会剥掉 DBUS_SESSION_BUS_ADDRESS，gnome-session-quit 遂报
    # "Cannot autolaunch D-Bus without X11 $DISPLAY"。用 env 在子进程里强制设回。
    subprocess.run(["sudo", "-u", USER, "env",
                    "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%d/bus" % uid,
                    "XDG_RUNTIME_DIR=/run/user/%d" % uid,
                    "gnome-session-quit", "--power-off"], check=False)


def loop(fd, dev=None, stop_on_eof=False):
    held = False
    fired = False
    t0 = 0.0
    buf = b""
    while True:
        if held and not fired:
            timeout = max(0.0, LONG_SEC - (time.monotonic() - t0))
        else:
            timeout = 2.0          # wake periodically to re-check device identity
        r, _, _ = select.select([fd], [], [], timeout)
        if not r:
            # held past the threshold: fire the dialog once
            if held and not fired:
                fired = True
                dialog()
            elif dev is not None and find_pwrkey() != dev:
                # device renumbered (boot/resume): reopen the new node
                log("device moved: %s -> %s; reopening" % (dev, find_pwrkey()))
                return
            continue
        data = os.read(fd, SZ * 64)
        if not data:
            if stop_on_eof:
                return
            raise EOFError("device closed")
        buf += data
        while len(buf) >= SZ:
            _, _, typ, code, val = struct.unpack(FMT, buf[:SZ])
            buf = buf[SZ:]
            if typ != EV_KEY or code != KEY_POWER:
                continue
            if val == 1:            # press
                held = True
                fired = False
                t0 = time.monotonic()
            elif val == 0:          # release
                if held and not fired:
                    suspend()
                held = False
                fired = False
            # val == 2 (autorepeat): ignore


def selftest():
    global DRY
    DRY = True
    import threading
    r, w = os.pipe()

    def ev(v):
        return struct.pack(FMT, 0, 0, EV_KEY, KEY_POWER, v)

    def feed():
        os.write(w, ev(1)); time.sleep(0.3); os.write(w, ev(0))   # short -> suspend
        time.sleep(0.4)
        os.write(w, ev(1)); time.sleep(2.3); os.write(w, ev(0))   # long -> dialog only
        time.sleep(0.2); os.close(w)

    threading.Thread(target=feed, daemon=True).start()
    loop(r, stop_on_eof=True)
    ok = ACTIONS == ["suspend", "dialog"]
    log("selftest actions=%s -> %s" % (ACTIONS, "PASS" if ok else "FAIL"))
    return 0 if ok else 1


def main():
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    log("start long=%.1fs user=%s dry=%s override=%s" % (LONG_SEC, USER, DRY, DEV_OVERRIDE))
    while True:
        dev = find_pwrkey()
        if not dev:
            log("pmic_pwrkey device not found; retry in 2s")
            time.sleep(2)
            continue
        log("using dev=%s" % dev)
        try:
            fd = os.open(dev, os.O_RDONLY)
            try:
                loop(fd, dev=dev)
            finally:
                os.close(fd)
        except (EOFError, OSError) as e:
            log("read error %s; reopen in 1s" % e)
            time.sleep(1)


if __name__ == "__main__":
    main()