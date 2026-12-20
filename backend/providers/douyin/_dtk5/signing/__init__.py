"""A-Bogus signing, copied from Douyin_TikTok_Download_API (Apache-2.0, see ../NOTICE).

``abogus.py`` and ``sm3.py`` are ``src/dtk/signing/native/{abogus,sm3}.py`` at
upstream commit f8333fe; the only change is the relative ``sm3`` import.
``tokens.py`` is ``src/dtk/signing/native/tokens.py`` at the same commit, made
synchronous and cut to the Douyin guest tokens (its docstring lists the changes).
Douyin changes this algorithm every few months: refresh both files from upstream
when signed calls start coming back empty.
"""

from .abogus import ABogus, browser_info_from_screen
from .tokens import TokenError, gen_false_ms_token, gen_s_v_web_id, gen_ttwid, gen_verify_fp

__all__ = ["ABogus", "TokenError", "browser_info_from_screen", "gen_false_ms_token", "gen_s_v_web_id",
           "gen_ttwid", "gen_verify_fp"]
