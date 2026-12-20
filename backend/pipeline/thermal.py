"""Keep the graphics card out of its hottest range during long runs (a series exported overnight).

Only NVIDIA cards report their temperature to a program without administrator rights (nvidia-smi
comes with the driver). Other cards and the CPU protect themselves by slowing down; nothing here
reads them.
"""

import shutil
import subprocess
import time
from collections.abc import Callable

HOT_C = 83  # most NVIDIA cards start slowing themselves down a few degrees above this
COOL_C = 75
POLL_SEC = 10
LONGEST_WAIT_SEC = 600  # a card that never cools (a broken fan, a hot room) still gets its work done

_absent = False


def gpu_temperature() -> int | None:
    """The hottest NVIDIA card's temperature in °C, or None without nvidia-smi."""
    global _absent
    if _absent:
        return None
    tool = shutil.which("nvidia-smi")
    if tool is None:
        _absent = True
        return None
    try:
        out = subprocess.run([tool, "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, check=True).stdout
        return max(int(line) for line in out.split() if line.strip().isdigit())
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def wait_until_cool(on_wait: Callable[[int], None] = lambda celsius: None,
                    read: Callable[[], int | None] = gpu_temperature,
                    sleep: Callable[[float], None] = time.sleep) -> None:
    """Before a heavy step: when the card is at HOT_C or more, wait for COOL_C (at most LONGEST_WAIT_SEC)."""
    celsius = read()
    if celsius is None or celsius < HOT_C:
        return
    waited = 0.0
    while celsius is not None and celsius > COOL_C and waited < LONGEST_WAIT_SEC:
        on_wait(celsius)
        sleep(POLL_SEC)
        waited += POLL_SEC
        celsius = read()
