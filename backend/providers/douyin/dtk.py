"""Loopback client for DTK 5.2.0. Persist task receipts, never keys or media links."""
import hashlib
import json
import time
from contextlib import AbstractContextManager
from pathlib import Path
from urllib.parse import quote

import httpx

from .base import DouyinAuthError, DouyinFetchError


def failure(error):
    code = error.get("code", "UNKNOWN") if isinstance(error, dict) else "UNKNOWN"
    if code in ("FORBIDDEN_SCOPE", "UNAUTHENTICATED", "IDENTITY_LOGIN_REQUIRED"):
        return DouyinAuthError(f"Kiểm tra khóa và quyền DTK ({code})")
    reason = {
        "RATE_LIMITED": "Đã vượt giới hạn lượt gọi",
        "UPSTREAM_CHANGED": "Douyin đã đổi cấu trúc dữ liệu",
        "UPSTREAM_RISK_CONTROL": "Douyin yêu cầu xác minh",
    }.get(code, "Không đọc được nguồn")
    return DouyinFetchError(f"DTK: {reason} ({code})")


class Dtk(AbstractContextManager):
    def __init__(self, url: str, key: str, work_dir: Path, transport=None):
        base = httpx.URL(url)
        if (base.scheme not in ("http", "https") or base.host not in ("127.0.0.1", "localhost", "::1")
                or base.userinfo or base.query or base.fragment or base.path.rstrip("/") not in ("", "/api/v1")):
            raise ValueError("DTK chỉ hỗ trợ địa chỉ loopback trên Mac")
        self.tasks = work_dir / "dtk-tasks"
        self.tasks.mkdir(parents=True, exist_ok=True)
        self.client = httpx.Client(
            base_url=base.copy_with(path="/api/v1/"), headers={"X-API-Key": key},
            transport=transport, trust_env=False, timeout=45,
        )

    def __exit__(self, *args):
        self.client.close()

    def _request(self, path, **kwargs):
        payload = kwargs.pop("json", None)
        response = self.client.request("POST" if payload else "GET", path, json=payload, **kwargs)
        try:
            body = response.json()
        except ValueError as exc:
            raise DouyinFetchError(f"Kiểm tra cổng DTK (HTTP {response.status_code})") from exc
        if response.is_error or body.get("error"):
            raise failure(body.get("error"))
        return response.status_code, body["data"]

    def _receipt(self, path, params):
        identity = json.dumps([str(self.client.base_url), path, params], sort_keys=True)
        return self.tasks / hashlib.sha256(identity.encode()).hexdigest()

    def _run(self, path, params, *, download=False):
        receipt = self._receipt(path, params)
        if receipt.exists():
            ticket = json.loads(receipt.read_text())
        else:
            args = {"json": params} if download else {"params": {**params, "wait": 10}}
            status, ticket = self._request(path, **args)
            if status == 200 and not download:
                return ticket
            temporary = receipt.with_suffix(".tmp")
            temporary.write_text(json.dumps(ticket))
            temporary.replace(receipt)
        target = ("downloads/" + ticket["download_id"] if download else "tasks/" + ticket["task_id"])
        deadline = time.monotonic() + (600 if download else 90)
        while time.monotonic() < deadline:
            try:
                _, result = self._request(target)
            except DouyinFetchError as exc:
                if "TASK_NOT_FOUND" in str(exc):
                    receipt.unlink(missing_ok=True)
                raise
            if result["state"] in ("queued", "pending", "running", "downloading"):
                time.sleep(1)
                continue
            receipt.unlink(missing_ok=True)
            if result["state"] != "done":
                raise failure(result.get("error"))
            return result if download else result["data"]
        raise DouyinFetchError("DTK vẫn đang xử lý. Lần chạy sau sẽ tiếp tục.")

    def get(self, endpoint, **params):
        return self._run("douyin/" + endpoint, params)

    def download(self, video_id: str, dest: Path) -> bool:
        try:
            record = self._run("downloads", dict(platform="douyin", content_id=video_id,
                                                 skip_existing=True), download=True)
        except DouyinFetchError as exc:
            if "NOT_CONFIGURED" in str(exc):
                return False
            raise
        for item in record["files"]:
            if item["kind"] == "video" and item["state"] == "done":
                path = f"downloads/{record['id']}/files/{quote(item['name'], safe='')}"
                with self.client.stream("GET", path) as response:
                    response.raise_for_status()
                    with dest.open("wb") as file:
                        for chunk in response.iter_bytes():
                            file.write(chunk)
                return dest.stat().st_size > 0
        raise DouyinFetchError("DTK không có tệp video")
