"""X/Twitter 视频下载逻辑。

界面层只接收结构化事件；网络请求和文件写入均在工作线程中完成。
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Callable, Mapping
from urllib.parse import urlsplit, urlunsplit

import yt_dlp
from curl_cffi import requests as curl_requests
from yt_dlp.networking.impersonate import ImpersonateTarget


APP_NAME = "X视频下载器"
SUPPORTED_HOSTS = {
    "x.com",
    "twitter.com",
    "mobile.twitter.com",
    "m.twitter.com",
}
STATUS_PATH_RE = re.compile(r"/(?:[^/]+/)?status/(\d+)(?:/|$)", re.IGNORECASE)
ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
NO_VIDEO_TOKENS = (
    "no video could be found",
    "no video formats found",
    "requested format is not available",
    "there is no video",
)
GETXBOT_PARSE_URL = "https://www.getxbot.com/api/parse"


class InvalidXUrl(ValueError):
    """输入不是可识别的 X/Twitter 帖子链接。"""


class DownloadCancelled(RuntimeError):
    """用户主动取消下载。"""


def normalize_x_url(raw_url: str) -> str:
    """校验并规范化公开的 X/Twitter 帖子链接。"""
    value = raw_url.strip().strip("<>\"'")
    if not value:
        raise InvalidXUrl("请先粘贴 X/Twitter 视频链接")

    if "://" not in value:
        value = "https://" + value

    try:
        parts = urlsplit(value)
    except ValueError as exc:
        raise InvalidXUrl("链接格式不正确") from exc

    host = (parts.hostname or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    if parts.scheme.lower() not in {"http", "https"} or host not in SUPPORTED_HOSTS:
        raise InvalidXUrl("仅支持 x.com 或 twitter.com 的帖子链接")
    if not STATUS_PATH_RE.search(parts.path):
        raise InvalidXUrl("请粘贴包含 /status/ 的帖子链接")

    # 统一为 HTTPS；保留查询参数（个别分享链接会用到），移除页面锚点。
    netloc = host
    return urlunsplit(("https", netloc, parts.path, parts.query, ""))


def is_valid_x_url(raw_url: str) -> bool:
    try:
        normalize_x_url(raw_url)
    except InvalidXUrl:
        return False
    return True


def get_downloads_folder() -> Path:
    """获取 Windows 系统配置的“下载”目录，兼容目录重定向。"""
    if os.name == "nt":
        try:
            import winreg

            key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
            downloads_id = "{374DE290-123F-4565-9164-39C4925E467B}"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                configured_path, _ = winreg.QueryValueEx(key, downloads_id)
            if configured_path:
                return Path(os.path.expandvars(str(configured_path)))
        except (OSError, ValueError):
            pass

    fallback = Path.home() / "Downloads"
    return fallback


def bundled_ffmpeg_path() -> Path | None:
    """返回打包进程序的 FFmpeg；开发环境下允许使用 assets 目录。"""
    candidates: list[Path] = []
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidates.append(Path(sys._MEIPASS) / "ffmpeg.exe")
    candidates.append(Path(__file__).resolve().parent / "assets" / "ffmpeg.exe")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def format_bytes(value: float | int | None) -> str:
    if value is None:
        return "--"
    size = float(value)
    units = ("B", "KB", "MB", "GB", "TB")
    for unit in units:
        if abs(size) < 1024.0 or unit == units[-1]:
            if unit == "B":
                return f"{size:.0f} {unit}"
            return f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{size:.1f} TB"


def format_duration(seconds: float | int | None) -> str:
    if seconds is None:
        return "--"
    total = max(0, int(seconds))
    minutes, secs = divmod(total, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _fallback_variant_score(variant: Mapping[str, object]) -> tuple[int, int, int]:
    """按像素面积、码率和宽度选择最高质量版本。"""
    size = str(variant.get("size") or "")
    match = re.fullmatch(r"(\d+)x(\d+)", size)
    width, height = (int(match.group(1)), int(match.group(2))) if match else (0, 0)
    try:
        bitrate = int(variant.get("bitrate") or 0)
    except (TypeError, ValueError):
        bitrate = 0
    return width * height, bitrate, width


def select_best_fallback_variants(data: object) -> list[dict[str, object]]:
    """从 GetXBot 返回的每组视频中选择一个最高质量 MP4。"""
    if not isinstance(data, Mapping):
        return []
    selected: list[dict[str, object]] = []
    for group_name, variants in data.items():
        if not isinstance(variants, list):
            continue
        candidates = [
            item
            for item in variants
            if isinstance(item, Mapping)
            and str(item.get("url") or "").startswith("https://video.twimg.com/")
            and str(item.get("content_type") or "video/mp4") == "video/mp4"
        ]
        if not candidates:
            continue
        best = max(candidates, key=_fallback_variant_score)
        selected.append({"group": str(group_name), **dict(best)})
    return selected


def friendly_error(error: BaseException | str) -> str:
    text = ANSI_ESCAPE_RE.sub("", str(error))
    text = re.sub(r"^ERROR:\s*", "", text, flags=re.IGNORECASE).strip()
    lower = text.lower()

    if "cancel" in lower or "取消" in text:
        return "下载已取消"
    if any(token in lower for token in ("unsupported url", "not a valid url")):
        return "无法识别这个链接，请粘贴 X/Twitter 帖子的完整链接"
    if any(token in lower for token in NO_VIDEO_TOKENS):
        return "这个帖子中没有找到可下载的视频"
    if any(
        token in lower
        for token in (
            "login required",
            "private",
            "not available",
            "unavailable",
            "suspended",
            "age-restricted",
            "age restricted",
        )
    ):
        return "该帖子不可访问，可能是私密、需登录、受限或已经删除"
    if any(token in lower for token in ("timed out", "timeout", "network", "connection")):
        return "网络连接超时，请检查网络后重试"
    if any(
        token in lower
        for token in (
            "ssl",
            "tls",
            "unexpected_eof_while_reading",
            "eof occurred in violation of protocol",
            "certificate verify failed",
        )
    ):
        return "与 X 的安全连接中断，请检查代理/VPN 后重试"
    if any(token in lower for token in ("http error 403", "forbidden")):
        return "X 拒绝了本次访问，请稍后重试或更新软件"
    if "ffmpeg" in lower:
        return "视频合并失败，请重新下载或检查磁盘空间"
    if "disk" in lower or "no space" in lower:
        return "磁盘空间不足，无法保存视频"

    # 避免把冗长的解析器日志直接显示给普通用户。
    if len(text) > 180:
        text = text[:177].rstrip() + "…"
    return text or "下载失败，请稍后重试"


EventCallback = Callable[[str, Mapping[str, object]], None]


class _YtdlpLogger:
    def __init__(self) -> None:
        self.last_error = ""

    def debug(self, message: str) -> None:
        return None

    def info(self, message: str) -> None:
        return None

    def warning(self, message: str) -> None:
        return None

    def error(self, message: str) -> None:
        self.last_error = message


class XVideoDownloader:
    """下载一个公开 X/Twitter 帖子里的最高画质视频。"""

    def __init__(
        self,
        download_dir: Path,
        callback: EventCallback,
        cancel_event: threading.Event,
    ) -> None:
        self.download_dir = Path(download_dir)
        self.callback = callback
        self.cancel_event = cancel_event
        self.logger = _YtdlpLogger()

    def _emit(self, event: str, **payload: object) -> None:
        self.callback(event, payload)

    def _check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise DownloadCancelled("下载已取消")

    def _progress_hook(self, data: dict[str, object]) -> None:
        self._check_cancelled()
        status = data.get("status")
        if status == "downloading":
            downloaded = int(data.get("downloaded_bytes") or 0)
            total_raw = data.get("total_bytes") or data.get("total_bytes_estimate")
            total = int(total_raw) if total_raw else 0
            percent = min(100.0, downloaded * 100.0 / total) if total else None
            self._emit(
                "progress",
                percent=percent,
                downloaded=format_bytes(downloaded),
                total=format_bytes(total) if total else "--",
                speed=format_bytes(data.get("speed")) + "/s" if data.get("speed") else "--",
                eta=format_duration(data.get("eta")),
            )
        elif status == "finished":
            self._emit("processing", message="视频已下载，正在合并最高画质音视频…")

    def _postprocessor_hook(self, data: dict[str, object]) -> None:
        self._check_cancelled()
        if data.get("status") == "started":
            self._emit("processing", message="正在处理视频，请稍候…")

    def _build_options(self) -> dict[str, object]:
        ffmpeg = bundled_ffmpeg_path()
        options: dict[str, object] = {
            # 优先选择最高画质视频流与最佳音频流，不能拆分时退回最佳单文件。
            "format": "bestvideo*+bestaudio/best",
            # 使用 curl_cffi 模拟浏览器 TLS 指纹，兼容 X 及本机 HTTP(S) 代理。
            "impersonate": ImpersonateTarget.from_str("chrome"),
            "merge_output_format": "mp4",
            "outtmpl": str(
                self.download_dir
                / "%(title).120B [%(uploader).40B] [%(id)s].%(ext)s"
            ),
            "windowsfilenames": True,
            "overwrites": False,
            "continuedl": True,
            "retries": 5,
            "fragment_retries": 5,
            "concurrent_fragment_downloads": 4,
            "quiet": True,
            "no_warnings": True,
            "logger": self.logger,
            "progress_hooks": [self._progress_hook],
            "postprocessor_hooks": [self._postprocessor_hook],
            "noplaylist": False,
        }
        if ffmpeg:
            options["ffmpeg_location"] = str(ffmpeg)
        return options

    @staticmethod
    def _is_no_video_error(detail: str) -> bool:
        lower = ANSI_ESCAPE_RE.sub("", detail).lower()
        return any(token in lower for token in NO_VIDEO_TOKENS)

    @staticmethod
    def _system_https_proxy() -> str | None:
        proxies = urllib.request.getproxies()
        return proxies.get("https") or proxies.get("http")

    def _get_fallback_variants(self, url: str) -> list[dict[str, object]]:
        """通过用户指定的 GetXBot 服务解析 X 未公开返回的媒体。"""
        self._check_cancelled()
        self._emit("analyzing", message="正在使用备用通道查找最高画质视频…")
        response = None
        try:
            response = curl_requests.post(
                GETXBOT_PARSE_URL,
                json={"videoId": url, "p": 1},
                impersonate="chrome",
                proxy=self._system_https_proxy(),
                timeout=45,
            )
            response.raise_for_status()
            payload = response.json()
        except BaseException as exc:
            if self.cancel_event.is_set():
                raise DownloadCancelled("下载已取消") from exc
            raise RuntimeError(friendly_error(exc)) from exc
        finally:
            if response is not None:
                response.close()

        if not isinstance(payload, Mapping) or payload.get("code") != 0:
            message = payload.get("message") if isinstance(payload, Mapping) else None
            raise RuntimeError(friendly_error(str(message or "备用解析失败")))
        selected = select_best_fallback_variants(payload.get("data"))
        if not selected:
            raise RuntimeError("这个帖子中没有找到可下载的视频")
        return selected

    def _unique_fallback_target(self, tweet_id: str, index: int, count: int) -> Path:
        suffix = f"_{index}" if count > 1 else ""
        stem = f"X视频_{tweet_id}{suffix}"
        candidate = self.download_dir / f"{stem}.mp4"
        number = 2
        while candidate.exists() or candidate.with_suffix(".mp4.part").exists():
            candidate = self.download_dir / f"{stem} ({number}).mp4"
            number += 1
        return candidate

    def _remove_partial_file(self, path: Path) -> None:
        """只清理本次任务在下载目录内创建的普通 .part 文件。"""
        try:
            if (
                path.suffix == ".part"
                and path.parent.resolve() == self.download_dir.resolve()
                and path.is_file()
                and not path.is_symlink()
            ):
                path.unlink()
        except OSError:
            pass

    def _download_fallback(
        self, url: str, variants: list[dict[str, object]] | None = None
    ) -> dict[str, object]:
        variants = variants or self._get_fallback_variants(url)
        match = STATUS_PATH_RE.search(urlsplit(url).path)
        tweet_id = match.group(1) if match else "video"
        saved_files: list[str] = []
        count = len(variants)

        for index, variant in enumerate(variants, start=1):
            self._check_cancelled()
            media_url = str(variant.get("url") or "")
            target = self._unique_fallback_target(tweet_id, index, count)
            part_path = target.with_suffix(target.suffix + ".part")
            response = None
            try:
                response = curl_requests.get(
                    media_url,
                    impersonate="chrome",
                    proxy=self._system_https_proxy(),
                    stream=True,
                    timeout=300,
                )
                response.raise_for_status()
                total = int(response.headers.get("content-length") or 0)
                downloaded = 0
                started = time.monotonic()
                with part_path.open("xb") as output:
                    for chunk in response.iter_content():
                        self._check_cancelled()
                        if not chunk:
                            continue
                        output.write(chunk)
                        downloaded += len(chunk)
                        elapsed = max(0.001, time.monotonic() - started)
                        speed = downloaded / elapsed
                        file_percent = downloaded * 100.0 / total if total else None
                        overall_percent = (
                            ((index - 1) + file_percent / 100.0) * 100.0 / count
                            if file_percent is not None
                            else None
                        )
                        eta = (total - downloaded) / speed if total and speed else None
                        self._emit(
                            "progress",
                            percent=overall_percent,
                            downloaded=format_bytes(downloaded),
                            total=format_bytes(total) if total else "--",
                            speed=format_bytes(speed) + "/s",
                            eta=format_duration(eta),
                        )
                part_path.replace(target)
                saved_files.append(str(target))
            except DownloadCancelled:
                self._remove_partial_file(part_path)
                raise
            except BaseException as exc:
                self._remove_partial_file(part_path)
                if self.cancel_event.is_set():
                    raise DownloadCancelled("下载已取消") from exc
                raise RuntimeError(friendly_error(exc)) from exc
            finally:
                if response is not None:
                    response.close()

        return {
            "title": f"X 视频 {tweet_id}" + (f"（共 {count} 个）" if count > 1 else ""),
            "download_dir": str(self.download_dir),
            "url": url,
            "files": saved_files,
            "fallback": True,
        }

    def probe(self, raw_url: str) -> dict[str, object]:
        """仅解析链接，用于发布包的网络自检，不写入视频文件。"""
        url = normalize_x_url(raw_url)
        self._check_cancelled()
        options = self._build_options()
        options.update({"skip_download": True, "noplaylist": True})

        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(url, download=False)
        except BaseException as exc:
            if self.cancel_event.is_set():
                raise DownloadCancelled("下载已取消") from exc
            detail = self.logger.last_error or str(exc)
            if self._is_no_video_error(detail):
                variants = self._get_fallback_variants(url)
                return {
                    "id": STATUS_PATH_RE.search(urlsplit(url).path).group(1),
                    "title": "GetXBot 备用解析",
                    "formats": variants,
                    "fallback": True,
                }
            raise RuntimeError(friendly_error(detail)) from exc
        if not info:
            raise RuntimeError("这个帖子中没有找到可下载的视频")
        return info

    def download(self, raw_url: str) -> dict[str, object]:
        url = normalize_x_url(raw_url)
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self._check_cancelled()
        self._emit("analyzing", message="正在解析链接并寻找最高画质…")

        options = self._build_options()

        try:
            with yt_dlp.YoutubeDL(options) as ydl:
                info = ydl.extract_info(url, download=True)
        except DownloadCancelled:
            raise
        except BaseException as exc:
            if self.cancel_event.is_set():
                raise DownloadCancelled("下载已取消") from exc
            detail = self.logger.last_error or str(exc)
            if self._is_no_video_error(detail):
                return self._download_fallback(url)
            raise RuntimeError(friendly_error(detail)) from exc

        self._check_cancelled()
        if not info:
            raise RuntimeError("这个帖子中没有找到可下载的视频")

        title = str(info.get("title") or "视频") if isinstance(info, dict) else "视频"
        return {
            "title": title,
            "download_dir": str(self.download_dir),
            "url": url,
        }
