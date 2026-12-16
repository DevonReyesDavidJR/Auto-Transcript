from backend.models import AppSettings
from backend.providers.douyin.api_provider import ApiDouyinProvider
from backend.providers.douyin.base import (
    ChannelFeedPage,
    DouyinAuthError,
    DouyinFetchError,
    DouyinProvider,
)
from backend.providers.douyin.cookie_provider import CookieDouyinProvider


def get_douyin_provider(settings: AppSettings) -> DouyinProvider:
    if settings.douyin_provider == "cookie":
        return CookieDouyinProvider(cookie=settings.douyin_cookie)
    if settings.douyin_provider == "api":
        return ApiDouyinProvider(
            base_url=settings.douyin_api_base_url,
            api_key=settings.douyin_api_key,
        )
    raise ValueError(f"Unsupported Douyin provider: {settings.douyin_provider}")


__all__ = [
    "ApiDouyinProvider",
    "ChannelFeedPage",
    "CookieDouyinProvider",
    "DouyinAuthError",
    "DouyinFetchError",
    "DouyinProvider",
    "get_douyin_provider",
]
