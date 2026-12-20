"""A-Bogus signing, copied from Douyin_TikTok_Download_API (Apache-2.0, see ../NOTICE).

``abogus.py`` and ``sm3.py`` are ``src/dtk/signing/native/{abogus,sm3}.py`` at
upstream commit f8333fe; the only change is the relative ``sm3`` import.
Douyin changes this algorithm every few months: refresh both files from upstream
when signed calls start coming back empty.
"""

from .abogus import ABogus, browser_info_from_screen

__all__ = ["ABogus", "browser_info_from_screen"]
