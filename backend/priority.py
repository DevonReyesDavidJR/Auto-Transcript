"""Run the heavy work at a lower priority, so the computer stays smooth while every core is busy.

Lower priority takes nothing away when the machine is otherwise idle: speech recognition, the screen
scan and FFmpeg still use all of it. When you click, type or watch a video, those get the CPU first.
The window itself runs in another process and keeps its normal priority. Child processes (FFmpeg)
inherit the lower priority on Windows, macOS and Linux alike.
"""

import logging
import os
import platform

BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
NICE = 5  # macOS and Linux: a little below normal, like Windows' "below normal"

logger = logging.getLogger(__name__)


def lower_priority() -> bool:
    """Lower this process to below-normal priority; False when the system refused."""
    try:
        if platform.system() == "Windows":
            import ctypes

            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            return bool(kernel32.SetPriorityClass(kernel32.GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS))
        current = os.getpriority(os.PRIO_PROCESS, 0)
        if current < NICE:
            os.setpriority(os.PRIO_PROCESS, 0, NICE)
        return True
    except Exception:
        logger.info("Could not lower the process priority", exc_info=True)
        return False
