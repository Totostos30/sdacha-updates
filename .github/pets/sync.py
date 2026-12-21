#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Автономная синхронизация публичного каталога питомцев (catalog/v1)
по HTTP-снимку одобренных релизов Cloudflare Worker.

    python scripts/pet-sync/sync.py \
        --origin https://<worker>.<account>.workers.dev \
        --catalog catalog/v1

Скрипт читает только два публичных эндпоинта Worker:
  GET /v1/catalog/releases
  GET /v1/catalog/releases/<id>/<revision>/pet.sdpack

Локальный каталог создаётся строго в формате scripts/stage-pet-catalog.mjs и
src/features/pets/catalog/model.ts: index.json и пары
<id>/<revision>/{pet.sdpack,preview.png}. Внешние зависимости — только Pillow.
Скрипт ничего не публикует и не запускает git; замена каталога выполняется
атомарно через временную папку рядом с целевой. При любой ошибке исходный
каталог остаётся нетронутым.
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import http.client
import io
import json
import math
import os
import re
import secrets
import shutil
import socket
import stat
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

try:  # Pillow — единственная разрешённая внешняя зависимость.
    from PIL import Image
except ImportError:  # pragma: no cover - проверяется в _require_pillow()
    Image = None  # type: ignore[assignment]

# ---------------------------------------------------------------------------
# Лимиты: зеркало src/features/pets/catalog/model.ts, transport.ts,
# archiveValidation.ts, workers/pets/validate.mjs и stage-pet-catalog.mjs.
# ---------------------------------------------------------------------------
INDEX_MAX_BYTES = 512 * 1024
PREVIEW_MAX_BYTES = 256 * 1024
PREVIEW_MAX_SIDE = 512
EXISTING_PREVIEW_MAX_SIDE = 1024
PACK_MAX_BYTES = 64 * 1024 * 1024
FILE_MAX_BYTES = 20 * 1024 * 1024
MANIFEST_MAX_BYTES = 256 * 1024
PNG_MAX_SIDE = 8192
PNG_MAX_PIXELS = 16 * 1024 * 1024
MAX_ITEMS = 200
MAX_POSES = 36
MAX_ENTRIES = 1 + MAX_POSES  # manifest.json + poses/*.png, sources запрещены
MAX_NAME = 64
MAX_AUTHOR = 64
MAX_DESCRIPTION = 500
MAX_TAGS = 8
MAX_TAG = 24
MAX_LANGUAGE = 19
MAX_SAFE_INTEGER = 2**53 - 1

LANGUAGE_RE = re.compile(r"^[a-z]{2,3}(?:-[a-z0-9]{1,8})*$")
UNKNOWN_LANGUAGE = "und"
LANG_TAG_PREFIX = "lang:"
LEGACY_LANGUAGE_TAGS = {"ru": "Русский", "en": "English"}

NEW_AUTHOR = "Сообщество"
NEW_DESCRIPTION = ""
NEW_TAGS: Tuple[str, ...] = ()

ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,47}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SHA256_ANY_RE = re.compile(r"^[0-9a-fA-F]{64}$")
CONTENT_LENGTH_RE = re.compile(r"^[0-9]+$")
UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)
SHA256_LIKE_RE = re.compile(r"^[0-9a-fA-F]{64}$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
POSE_ENTRY_RE = re.compile(
    r"^poses/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.png$",
    re.IGNORECASE,
)
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Пробелы, которые удаляет String.prototype.trim в JavaScript.
JS_WHITESPACE = (
    "\u0009\u000a\u000b\u000c\u000d\u0020\u00a0\u1680"
    "\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a"
    "\u2028\u2029\u202f\u205f\u3000\ufeff"
)

SNAPSHOT_KEYS = ("version", "items")
SNAPSHOT_ITEM_KEYS = ("id", "revision", "name", "sha256", "size")
SNAPSHOT_ITEM_ALLOWED_KEYS = SNAPSHOT_ITEM_KEYS + ("language",)
INDEX_KEYS = ("version", "items")
INDEX_ITEM_KEYS = (
    "id",
    "revision",
    "name",
    "author",
    "description",
    "tags",
    "bytes",
    "sha256",
    "previewBytes",
    "previewSha256",
)
MANIFEST_IMAGE_KEYS = ("path", "kind", "id", "sha256", "type", "size")
CONFIG_KEYS = (
    "version",
    "poses",
    "main",
    "rules",
    "look",
    "key",
    "sleepMinutes",
    "tapCount",
    "tapWindow",
)
POSE_KEYS = ("id", "name", "x", "y", "scale", "flip", "source", "rect", "key")
RULE_KEYS = (
    "enabled",
    "frames",
    "mode",
    "motion",
    "strength",
    "speed",
    "angle",
    "interval",
    "duration",
    "cooldown",
    "repeats",
    "pause",
)
LOOK_KEYS = ("x", "y", "scale", "flip", "opacity", "heightPct")
KEYING_KEYS = ("color", "remove", "sensitivity", "spill", "softness", "inset")
ROLES = (
    "idle",
    "curious",
    "sleep",
    "wake",
    "startled",
    "tap",
    "petting",
    "annoyed",
    "greeting",
    "speaking",
    "thinking",
    "hint",
    "point",
    "success",
    "warning",
    "error",
    "achievement",
    "custom",
)
MODES = ("single", "sequence", "pingpong", "random", "shuffle")
MOTIONS = (
    "still",
    "breathe",
    "float",
    "sway",
    "calm",
    "jump",
    "scare",
    "shake",
    "joy",
    "dream",
    "talk",
)
SLOT_FIELDS = (
    ("categories", "slotcat", 3 + 128 * (8 + 8)),
    ("groups", "slotgrp", 128 * 8),
    ("tags", "slottag", 128 * 16),
    ("titleWords", "slotword", 128 * 16),
)
PROFILE_SLOT_KEYS = tuple(field[0] for field in SLOT_FIELDS)
PROFILE_KEYS = ("slots", "phrases", "bubbleStyle")

DEFAULT_TIMEOUT = 30.0
DEFAULT_ATTEMPTS = 3
DEFAULT_RETRY_BACKOFF = 0.25
RETRYABLE_STATUSES = frozenset((408, 425, 429, 500, 502, 503, 504))
LOOPBACK_HOSTS = frozenset(("localhost", "127.0.0.1", "::1"))


class SyncError(Exception):
    """Постоянная ошибка синхронизации (данные, пути, протокол)."""


class _TransientFetchError(Exception):
    """Временная сетевая ошибка, которую допустимо повторить."""


def fail(message: str) -> None:
    raise SyncError(message)


# ---------------------------------------------------------------------------
# Общие проверки значений.
# ---------------------------------------------------------------------------
def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _js_len(value: str) -> int:
    """Длина строки как в JavaScript (UTF-16 code units)."""
    if any(unicodedata.category(ch) == "Cs" for ch in value):
        return len(value)
    return len(value.encode("utf-16-le")) // 2


def _has_control_or_surrogate(value: str) -> bool:
    return any(unicodedata.category(ch) in ("Cc", "Cs") for ch in value)


def _js_trim(value: str) -> str:
    return value.strip(JS_WHITESPACE)


def is_plain_record(value: Any) -> bool:
    return isinstance(value, dict)


def exact_keys(value: Any, expected: Sequence[str], label: str) -> Dict[str, Any]:
    if not is_plain_record(value):
        fail(f"{label}: ожидается объект.")
    keys = list(value.keys())
    if len(keys) != len(expected) or any(key not in expected for key in keys):
        fail(f"{label}: лишние или недостающие ключи.")
    return value


def allowed_keys(
    value: Any,
    allowed: Sequence[str],
    required: Sequence[str],
    label: str,
) -> Dict[str, Any]:
    if not is_plain_record(value):
        fail(f"{label}: ожидается объект.")
    keys = set(value.keys())
    allowed_set = set(allowed)
    if any(key not in allowed_set for key in keys):
        fail(f"{label}: лишние ключи.")
    if any(key not in keys for key in required):
        fail(f"{label}: недостающие ключи.")
    return value


def require_keys(value: Dict[str, Any], required: Sequence[str], label: str) -> None:
    for key in required:
        if key not in value:
            fail(f"{label}: недостающие ключи.")


def _is_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    return False


def _is_integral(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return math.isfinite(value) and value.is_integer()
    return False


def positive_integer(value: Any, maximum: int, label: str) -> int:
    if not _is_integral(value):
        fail(f"{label}: ожидается целое число.")
    number = int(value)
    if number < 1 or number > maximum:
        fail(f"{label}: значение вне допустимых пределов.")
    return number


def finite_number(
    value: Any,
    minimum: float,
    maximum: float,
    label: str,
    *,
    integer: bool = False,
) -> float:
    if integer:
        if not _is_integral(value):
            fail(f"{label}: ожидается целое число.")
    elif not _is_number(value):
        fail(f"{label}: ожидается число.")
    number = float(value)
    if not math.isfinite(number) or number < minimum or number > maximum:
        fail(f"{label}: значение вне допустимых пределов.")
    return number


def requirement_bool(value: Any, label: str) -> bool:
    if not isinstance(value, bool):
        fail(f"{label}: ожидается boolean.")
    return value


def requirement_text(value: Any, label: str) -> str:
    if not isinstance(value, str):
        fail(f"{label}: ожидается строка.")
    return value


def catalog_string(value: Any, maximum: int, allow_empty: bool, label: str) -> str:
    if not isinstance(value, str):
        fail(f"{label}: ожидается строка.")
    if (
        _js_len(value) > maximum
        or _has_control_or_surrogate(value)
        or _js_trim(value) != value
    ):
        fail(f"{label}: недопустимая строка.")
    if not allow_empty and len(value) == 0:
        fail(f"{label}: пустое значение.")
    return value


def validate_language(value: Any, label: str) -> str:
    """Строгая проверка кода языка фраз (формат BCP 47-подобного тега)."""
    if not isinstance(value, str):
        fail(f"{label}: ожидается строка.")
    if len(value) == 0 or len(value) > MAX_LANGUAGE:
        fail(f"{label}: недопустимая длина кода языка.")
    if not LANGUAGE_RE.fullmatch(value):
        fail(f"{label}: некорректный код языка.")
    if value == UNKNOWN_LANGUAGE:
        fail(f"{label}: неизвестный язык должен отсутствовать.")
    return value


def normalize_sha256(value: Any, label: str) -> str:
    if not isinstance(value, str) or not SHA256_ANY_RE.fullmatch(value):
        fail(f"{label}: некорректный SHA-256.")
    return value.lower()


def parse_json_strict(text: str, label: str) -> Any:
    def _reject_constant(value: str) -> Any:
        fail(f"{label}: некорректный JSON.")

    try:
        return json.loads(text, parse_constant=_reject_constant)
    except SyncError:
        raise
    except (ValueError, TypeError):
        fail(f"{label}: некорректный JSON.")


def decode_utf8_strict(data: bytes, label: str) -> str:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        fail(f"{label}: файл не в UTF-8.")
    if text.startswith("\ufeff"):
        text = text[1:]
    return text


# ---------------------------------------------------------------------------
# HTTP-клиент: только GET, без redirect, с таймаутом и повторами временных сбоев.
# ---------------------------------------------------------------------------
class _ForbidRedirectHandler(urllib.request.HTTPRedirectHandler):
    def _deny(self, code: int) -> None:
        raise SyncError(f"Редирект запрещён (HTTP {code}).")

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        self._deny(code)

    def http_error_301(self, req, fp, code, msg, headers):
        self._deny(code)

    def http_error_302(self, req, fp, code, msg, headers):
        self._deny(code)

    def http_error_303(self, req, fp, code, msg, headers):
        self._deny(code)

    def http_error_307(self, req, fp, code, msg, headers):
        self._deny(code)

    def http_error_308(self, req, fp, code, msg, headers):
        self._deny(code)


def normalize_origin(value: str) -> str:
    if not isinstance(value, str) or value == "":
        fail("Не указан --origin.")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        fail("Некорректный --origin.")
    if "?" in value or "#" in value:
        fail("--origin не должен содержать query или fragment.")
    try:
        parsed = urllib.parse.urlsplit(value)
        port = parsed.port
    except ValueError:
        fail("Некорректный --origin.")
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        fail("--origin должен быть http(s).")
    if parsed.username is not None or parsed.password is not None:
        fail("Учётные данные в --origin запрещены.")
    if parsed.path not in ("", "/"):
        fail("--origin не должен содержать путь.")
    if parsed.query or parsed.fragment:
        fail("--origin не должен содержать query или fragment.")
    hostname = parsed.hostname
    if not hostname:
        fail("Некорректный --origin.")
    host = hostname.lower()
    if scheme == "http" and host not in LOOPBACK_HOSTS:
        fail("Разрешён только https (или http для loopback).")
    if port is not None and not (1 <= port <= 65535):
        fail("Некорректный порт в --origin.")
    netloc = host
    if ":" in host and not host.startswith("["):
        netloc = f"[{host}]"
    if port is not None:
        netloc = f"{netloc}:{port}"
    return f"{scheme}://{netloc}"


def _set_response_timeout(response: Any, timeout: float) -> None:
    """По возможности обновляет таймаут сокета для оставшегося времени."""
    try:
        raw = getattr(response, "fp", None)
        raw = getattr(raw, "raw", None)
        sock = getattr(raw, "_sock", None)
        if sock is not None and hasattr(sock, "settimeout"):
            sock.settimeout(max(0.001, timeout))
    except (OSError, AttributeError, ValueError):
        pass


class HttpClient:
    def __init__(
        self,
        origin: str,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        attempts: int = DEFAULT_ATTEMPTS,
        backoff: float = DEFAULT_RETRY_BACKOFF,
        sleep: Callable[[float], None] = time.sleep,
        opener: Any = None,
    ) -> None:
        if not (isinstance(timeout, (int, float)) and not isinstance(timeout, bool)):
            fail("Некорректный таймаут.")
        if not math.isfinite(float(timeout)) or timeout <= 0:
            fail("Таймаут должен быть положительным числом.")
        if not isinstance(attempts, int) or isinstance(attempts, bool) or attempts < 1:
            fail("Некорректное число попыток.")
        self.origin = normalize_origin(origin)
        self.timeout = float(timeout)
        self.attempts = attempts
        self.backoff = max(0.0, float(backoff))
        self.sleep = sleep
        self.opener = opener or urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            _ForbidRedirectHandler(),
        )

    def _request_once(
        self,
        url: str,
        *,
        max_bytes: int,
        expected_size: Optional[int],
        accept: str,
    ) -> bytes:
        deadline = time.monotonic() + self.timeout
        request = urllib.request.Request(
            url,
            method="GET",
            headers={
                "Accept": accept,
                "Accept-Encoding": "identity",
                "Cache-Control": "no-store",
                "User-Agent": "sdacha-pet-sync/1",
            },
        )
        try:
            response = self.opener.open(request, timeout=self.timeout)
        except SyncError:
            raise
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            try:
                exc.close()
            except Exception:
                pass
            if 300 <= status < 400:
                raise SyncError(f"Редирект запрещён (HTTP {status}).")
            if status in RETRYABLE_STATUSES:
                raise _TransientFetchError(f"HTTP {status}")
            raise SyncError(f"Сервер каталога ответил ошибкой HTTP {status}.")
        except (urllib.error.URLError, TimeoutError, socket.timeout, ConnectionError,
                http.client.HTTPException, OSError) as exc:
            raise _TransientFetchError("сетевая ошибка или таймаут") from exc

        try:
            status = getattr(response, "status", None)
            if status is None:
                status = response.getcode()
            if status != 200:
                if status is not None and 300 <= int(status) < 400:
                    raise SyncError(f"Редирект запрещён (HTTP {status}).")
                raise SyncError(f"Ожидался HTTP 200, получен {status}.")
            headers = response.headers
            encoding = headers.get("Content-Encoding") if headers is not None else None
            if encoding is not None and encoding.strip().lower() not in ("", "identity"):
                raise SyncError("Сжатые HTTP-ответы запрещены.")
            declared: Optional[int] = None
            if headers is not None:
                content_length = headers.get("Content-Length")
                if content_length is not None:
                    text = content_length.strip()
                    if not CONTENT_LENGTH_RE.fullmatch(text):
                        raise SyncError("Некорректный Content-Length.")
                    declared = int(text)
                    if declared > max_bytes:
                        raise SyncError("Ответ больше допустимого размера.")
                    if expected_size is not None and declared != expected_size:
                        raise SyncError("Размер ответа не совпадает с ожидаемым.")
            read_once = getattr(response, "read1", None)
            if read_once is None:
                read_once = response.read
            chunks: List[bytes] = []
            total = 0
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise _TransientFetchError("таймаут")
                _set_response_timeout(response, remaining)
                try:
                    chunk = read_once(65536)
                except (TimeoutError, socket.timeout, ConnectionError, OSError,
                        http.client.HTTPException, EOFError) as exc:
                    raise _TransientFetchError("ошибка чтения ответа") from exc
                if not chunk:
                    break
                if not isinstance(chunk, (bytes, bytearray)):
                    raise SyncError("Некорректный ответ сервера.")
                total += len(chunk)
                if total > max_bytes:
                    raise SyncError("Ответ больше допустимого размера.")
                if expected_size is not None and total > expected_size:
                    raise SyncError("Размер ответа не совпадает с ожидаемым.")
                chunks.append(bytes(chunk))
            if time.monotonic() > deadline:
                raise _TransientFetchError("таймаут")
            if declared is not None and total != declared:
                raise _TransientFetchError("ответ оборвался")
            if expected_size is not None and total != expected_size:
                raise SyncError("Размер ответа не совпадает с ожидаемым.")
            return b"".join(chunks)
        finally:
            try:
                response.close()
            except Exception:
                pass

    def _get(
        self,
        path: str,
        *,
        max_bytes: int,
        expected_size: Optional[int] = None,
        accept: str,
    ) -> bytes:
        url = self.origin + path
        last_error: Optional[Exception] = None
        for attempt in range(self.attempts):
            try:
                return self._request_once(
                    url,
                    max_bytes=max_bytes,
                    expected_size=expected_size,
                    accept=accept,
                )
            except _TransientFetchError as exc:
                last_error = exc
                if attempt + 1 >= self.attempts:
                    break
                delay = self.backoff * (2 ** attempt)
                if delay > 0:
                    self.sleep(delay)
        message = str(last_error) if last_error is not None else "неизвестная ошибка"
        raise SyncError(f"Не удалось получить {path}: {message}.")

    def fetch_snapshot(self) -> "Snapshot":
        data = self._get(
            "/v1/catalog/releases",
            max_bytes=INDEX_MAX_BYTES,
            accept="application/json",
        )
        return parse_snapshot_bytes(data)

    def fetch_pack(self, item: "SnapshotItem") -> bytes:
        path = (
            f"/v1/catalog/releases/{item.id}/{item.revision}/pet.sdpack"
        )
        return self._get(
            path,
            max_bytes=item.size,
            expected_size=item.size,
            accept="application/octet-stream",
        )


# ---------------------------------------------------------------------------
# Снимок Worker.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SnapshotItem:
    id: str
    revision: int
    name: str
    sha256: str
    size: int
    language: Optional[str] = None


@dataclass(frozen=True)
class Snapshot:
    items: Tuple[SnapshotItem, ...]


def parse_snapshot_value(value: Any) -> Snapshot:
    raw = exact_keys(value, SNAPSHOT_KEYS, "Снимок каталога")
    if not _is_integral(raw["version"]) or int(raw["version"]) != 1:
        fail("Снимок каталога: version должен быть 1.")
    raw_items = raw["items"]
    if not isinstance(raw_items, list) or len(raw_items) > MAX_ITEMS:
        fail(f"Снимок каталога: items должен быть массивом до {MAX_ITEMS} позиций.")
    seen_ids = set()
    items: List[SnapshotItem] = []
    for index, entry in enumerate(raw_items):
        label = f"Снимок каталога: items[{index}]"
        record = allowed_keys(
            entry,
            SNAPSHOT_ITEM_ALLOWED_KEYS,
            SNAPSHOT_ITEM_KEYS,
            label,
        )
        item_id = record["id"]
        if not isinstance(item_id, str) or not ID_RE.fullmatch(item_id):
            fail(f"{label}: некорректный id.")
        if item_id in seen_ids:
            fail(f"Снимок каталога: повторяющийся id {item_id}.")
        seen_ids.add(item_id)
        revision = positive_integer(record["revision"], MAX_SAFE_INTEGER, f"{label}.revision")
        name = catalog_string(record["name"], MAX_NAME, False, f"{label}.name")
        digest = normalize_sha256(record["sha256"], f"{label}.sha256")
        size = positive_integer(record["size"], PACK_MAX_BYTES, f"{label}.size")
        language = (
            validate_language(record["language"], f"{label}.language")
            if "language" in record
            else None
        )
        items.append(SnapshotItem(item_id, revision, name, digest, size, language))
    items.sort(key=lambda item: item.id)
    return Snapshot(tuple(items))


def parse_snapshot_bytes(data: bytes) -> Snapshot:
    if not isinstance(data, (bytes, bytearray)):
        fail("Снимок каталога: ожидаются байты.")
    if len(data) <= 0 or len(data) > INDEX_MAX_BYTES:
        fail(f"Снимок каталога больше допустимого размера ({INDEX_MAX_BYTES} байт).")
    text = decode_utf8_strict(bytes(data), "Снимок каталога")
    value = parse_json_strict(text, "Снимок каталога")
    return parse_snapshot_value(value)


# ---------------------------------------------------------------------------
# Проверка PNG и архива .sdpack.
# ---------------------------------------------------------------------------
def validate_png_structure(
    data: bytes,
    *,
    max_side: int,
    max_pixels: int,
    label: str,
) -> Tuple[int, int]:
    if not isinstance(data, (bytes, bytearray)) or len(data) < 8 + 25 + 12:
        fail(f"{label}: файл не является PNG.")
    if bytes(data[:8]) != PNG_SIGNATURE:
        fail(f"{label}: неверная сигнатура PNG.")
    position = 8
    saw_ihdr = False
    saw_idat = False
    width = height = 0
    length_total = len(data)
    while position < length_total:
        if position + 12 > length_total:
            fail(f"{label}: повреждённый блок PNG.")
        length = int.from_bytes(data[position:position + 4], "big")
        if length > 0x7FFFFFFF:
            fail(f"{label}: недопустимая длина блока PNG.")
        end = position + 12 + length
        if end > length_total:
            fail(f"{label}: блок PNG выходит за границы файла.")
        chunk_type = bytes(data[position + 4:position + 8])
        expected_crc = int.from_bytes(data[position + 8 + length:position + 12 + length], "big")
        actual_crc = zlib.crc32(bytes(data[position + 4:position + 8 + length])) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            fail(f"{label}: неверная контрольная сумма PNG.")
        if not saw_ihdr:
            if length != 13 or chunk_type != b"IHDR":
                fail(f"{label}: неверный заголовок PNG.")
            width = int.from_bytes(data[position + 8:position + 12], "big")
            height = int.from_bytes(data[position + 12:position + 16], "big")
            if (
                width < 1
                or height < 1
                or width > max_side
                or height > max_side
                or width * height > max_pixels
            ):
                fail(f"{label}: недопустимые размеры PNG.")
            saw_ihdr = True
        else:
            if chunk_type == b"IHDR":
                fail(f"{label}: повторный заголовок PNG.")
            if chunk_type == b"IDAT":
                saw_idat = True
        if chunk_type == b"IEND":
            if length != 0 or end != length_total:
                fail(f"{label}: неверный конец PNG.")
            if not saw_idat:
                fail(f"{label}: в PNG нет данных изображения.")
            return width, height
        position = end
    fail(f"{label}: в PNG отсутствует конец файла.")


def _require_pillow() -> Any:
    if Image is None:
        fail("Требуется Pillow (pip install Pillow).")
    return Image


def validate_preview_bytes(data: bytes, label: str) -> Tuple[int, int]:
    if not isinstance(data, (bytes, bytearray)) or len(data) <= 0 or len(data) > PREVIEW_MAX_BYTES:
        fail(f"{label}: обложка больше {PREVIEW_MAX_BYTES} байт или пуста.")
    image_module = _require_pillow()
    image_module.MAX_IMAGE_PIXELS = PNG_MAX_PIXELS * 2
    width, height = validate_png_structure(
        bytes(data),
        max_side=EXISTING_PREVIEW_MAX_SIDE,
        max_pixels=EXISTING_PREVIEW_MAX_SIDE * EXISTING_PREVIEW_MAX_SIDE,
        label=label,
    )
    try:
        with image_module.open(io.BytesIO(bytes(data)), formats=["PNG"]) as image:
            image.load()
            if image.size != (width, height):
                fail(f"{label}: размеры обложки не совпадают с заголовком PNG.")
    except SyncError:
        raise
    except Exception:
        fail(f"{label}: обложка не декодируется как PNG.")
    return width, height


def _is_record(value: Any) -> bool:
    return isinstance(value, dict)


def _num(value: Any, minimum: float, maximum: float, label: str, *, integer: bool = False) -> float:
    return finite_number(value, minimum, maximum, label, integer=integer)


def _bool(value: Any, label: str) -> bool:
    return requirement_bool(value, label)


def _text(value: Any, label: str) -> str:
    return requirement_text(value, label)


def _uuid(value: Any, label: str) -> str:
    if not isinstance(value, str) or not UUID_RE.fullmatch(value):
        fail(f"{label}: некорректный UUID.")
    return value


def _rect(value: Any, label: str) -> Tuple[float, float, float, float]:
    if not isinstance(value, list) or len(value) != 4:
        fail(f"{label}: некорректный прямоугольник.")
    result = [
        _num(value[0], 0, 1, label),
        _num(value[1], 0, 1, label),
        _num(value[2], 0, 1, label),
        _num(value[3], 0, 1, label),
    ]
    if result[2] <= result[0] or result[3] <= result[1]:
        fail(f"{label}: некорректный прямоугольник.")
    return result[0], result[1], result[2], result[3]


def _keying(value: Any, label: str) -> Dict[str, Any]:
    record = exact_keys(value, KEYING_KEYS, label)
    color = record["color"]
    if not isinstance(color, str) or not COLOR_RE.fullmatch(color):
        fail(f"{label}: некорректный цвет ключа.")
    return {
        "color": color,
        "remove": _bool(record["remove"], label),
        "sensitivity": _num(record["sensitivity"], 0, 100, label),
        "spill": _num(record["spill"], 0, 100, label),
        "softness": _num(record["softness"], 0, 2, label),
        "inset": _num(record["inset"], 0, 3, label, integer=True),
    }


def _pose(value: Any, label: str) -> Dict[str, Any]:
    allowed_keys(value, POSE_KEYS, POSE_KEYS[:6], label)
    record = value
    result: Dict[str, Any] = {
        "id": _uuid(record["id"], label),
        "name": _text(record["name"], label),
        "x": _num(record["x"], -50, 50, label),
        "y": _num(record["y"], -50, 50, label),
        "scale": _num(record["scale"], 0.5, 2, label),
        "flip": _bool(record["flip"], label),
    }
    if "source" in record:
        result["source"] = _uuid(record["source"], label)
    if "rect" in record:
        result["rect"] = _rect(record["rect"], label)
    if "key" in record:
        result["key"] = _keying(record["key"], label)
    return result


def _rule(value: Any, pose_ids: set, label: str) -> Dict[str, Any]:
    record = exact_keys(value, RULE_KEYS, label)
    frames = record["frames"]
    if not isinstance(frames, list):
        fail(f"{label}: frames должен быть массивом.")
    parsed_frames = [_uuid(frame, label) for frame in frames]
    if len(set(parsed_frames)) != len(parsed_frames):
        fail(f"{label}: повторяющиеся frames.")
    for frame in parsed_frames:
        if frame not in pose_ids:
            fail(f"{label}: frame не ссылается на позу.")
    mode = record["mode"]
    if not isinstance(mode, str) or mode not in MODES:
        fail(f"{label}: некорректный mode.")
    motion = record["motion"]
    if not isinstance(motion, str) or motion not in MOTIONS:
        fail(f"{label}: некорректный motion.")
    return {
        "enabled": _bool(record["enabled"], label),
        "frames": parsed_frames,
        "mode": mode,
        "motion": motion,
        "strength": _num(record["strength"], 0, 200, label),
        "speed": _num(record["speed"], 25, 250, label),
        "angle": _num(record["angle"], 0, 12, label),
        "interval": _num(record["interval"], 80, 3000, label),
        "duration": _num(record["duration"], 300, 15000, label),
        "cooldown": _num(record["cooldown"], 0, 120, label),
        "repeats": _num(record["repeats"], 1, 8, label, integer=True),
        "pause": _num(record["pause"], 0, 3000, label),
    }


def _rules(value: Any, pose_ids: set, label: str) -> Dict[str, Any]:
    record = exact_keys(value, ROLES, label)
    return {
        role: _rule(record[role], pose_ids, f"{label}.{role}")
        for role in ROLES
    }


def _look(value: Any, label: str) -> Dict[str, Any]:
    allowed_keys(value, LOOK_KEYS, LOOK_KEYS[:5], label)
    record = value
    result: Dict[str, Any] = {
        "x": _num(record["x"], 0, 1, label),
        "y": _num(record["y"], 0, 1, label),
        "scale": _num(record["scale"], 0.5, 3, label),
        "flip": _bool(record["flip"], label),
        "opacity": _num(record["opacity"], 0.3, 1, label),
    }
    if "heightPct" in record:
        result["heightPct"] = _num(record["heightPct"], 10, 50, label)
    return result


def _validate_config(value: Any, label: str) -> Tuple[int, set, set]:
    record = exact_keys(value, CONFIG_KEYS, label)
    if not _is_integral(record["version"]) or int(record["version"]) != 1:
        fail(f"{label}: version должен быть 1.")
    raw_poses = record["poses"]
    if not isinstance(raw_poses, list) or not (1 <= len(raw_poses) <= MAX_POSES):
        fail(f"{label}: poses должен содержать от 1 до {MAX_POSES} поз.")
    poses = [_pose(item, f"{label}.poses[{index}]") for index, item in enumerate(raw_poses)]
    pose_ids = set()
    for pose in poses:
        if pose["id"] in pose_ids:
            fail(f"{label}: повторяющийся id позы.")
        pose_ids.add(pose["id"])
    for pose in poses:
        if pose.get("source") and pose["source"] in pose_ids:
            fail(f"{label}: source совпадает с id позы.")
    main = _uuid(record["main"], f"{label}.main")
    if main not in pose_ids:
        fail(f"{label}: main не ссылается на позу.")
    reaction = _rules(record["rules"], pose_ids, f"{label}.rules")
    if not reaction["idle"]["enabled"] or main not in reaction["idle"]["frames"]:
        fail(f"{label}: idle должен быть включён и содержать main.")
    _look(record["look"], f"{label}.look")
    _keying(record["key"], f"{label}.key")
    _num(record["sleepMinutes"], 1, 30, f"{label}.sleepMinutes", integer=True)
    _num(record["tapCount"], 2, 10, f"{label}.tapCount", integer=True)
    _num(record["tapWindow"], 1, 5, f"{label}.tapWindow", integer=True)
    sources = {pose["source"] for pose in poses if pose.get("source")}
    return len(poses), pose_ids, sources


def _extension_for(image_type: str) -> str:
    if image_type == "image/png":
        return "png"
    if image_type == "image/jpeg":
        return "jpg"
    return "webp"


def _manifest_image(value: Any, label: str) -> Dict[str, Any]:
    record = exact_keys(value, MANIFEST_IMAGE_KEYS, label)
    path = record["path"]
    if not isinstance(path, str):
        fail(f"{label}: path должен быть строкой.")
    kind = record["kind"]
    if kind not in ("pose", "source"):
        fail(f"{label}: некорректный kind.")
    image_id = _uuid(record["id"], label)
    digest = normalize_sha256(record["sha256"], f"{label}.sha256")
    image_type = record["type"]
    if image_type not in ("image/png", "image/jpeg", "image/webp"):
        fail(f"{label}: некорректный type.")
    size = positive_integer(record["size"], FILE_MAX_BYTES, f"{label}.size")
    expected_path = (
        f"poses/{image_id}.png"
        if kind == "pose"
        else f"sources/{image_id}.{_extension_for(image_type)}"
    )
    if path != expected_path:
        fail(f"{label}: path не соответствует id/типу.")
    if kind == "pose" and image_type != "image/png":
        fail(f"{label}: поза должна быть PNG.")
    return {
        "path": path,
        "kind": kind,
        "id": image_id,
        "sha256": digest,
        "type": image_type,
        "size": size,
    }


def _validate_profile_extension(value: Any, label: str) -> None:
    allowed_keys(value, PROFILE_KEYS, ("slots",), label)
    record = value
    slots = exact_keys(record["slots"], PROFILE_SLOT_KEYS, f"{label}.slots")
    has_any_slot = False
    for field_name, prefix, maximum in SLOT_FIELDS:
        entries = slots[field_name]
        if not isinstance(entries, list) or len(entries) > maximum:
            fail(f"{label}.slots.{field_name}: некорректный список.")
        for index, entry in enumerate(entries):
            if entry != f"{prefix}{index + 1}":
                fail(f"{label}.slots.{field_name}: некорректное значение.")
        if entries:
            has_any_slot = True
    if "phrases" in record:
        if not _is_record(record["phrases"]):
            fail(f"{label}: phrases должен быть объектом.")
    elif has_any_slot:
        fail(f"{label}: slots без phrases запрещены.")
    if "bubbleStyle" in record and not _is_record(record["bubbleStyle"]):
        fail(f"{label}: bubbleStyle должен быть объектом.")


def _validate_manifest(value: Any, label: str) -> Dict[str, Any]:
    if not _is_record(value):
        fail(f"{label}: ожидается объект манифеста.")
    raw = value
    version = raw.get("version")
    if raw.get("format") != "sdacha-pet":
        fail(f"{label}: неверный format.")
    if not _is_integral(version) or int(version) not in (1, 2):
        fail(f"{label}: неверная version.")
    version = int(version)
    if version == 1:
        exact_keys(raw, ("format", "version", "name", "config", "images"), label)
    else:
        exact_keys(raw, ("format", "version", "name", "config", "images", "profile"), label)
    name = raw["name"]
    if (
        not isinstance(name, str)
        or len(name) == 0
        or _js_len(name) > MAX_NAME
        or _js_trim(name) != name
        or _has_control_or_surrogate(name)
    ):
        fail(f"{label}: некорректное имя питомца.")
    pose_count, pose_ids, sources = _validate_config(raw["config"], f"{label}.config")
    raw_images = raw["images"]
    if not isinstance(raw_images, list) or len(raw_images) > MAX_POSES * 2:
        fail(f"{label}: некорректный список images.")
    paths = set()
    pose_images = set()
    source_images = set()
    images: List[Dict[str, Any]] = []
    for index, entry in enumerate(raw_images):
        image = _manifest_image(entry, f"{label}.images[{index}]")
        if image["path"] in paths:
            fail(f"{label}: повторяющийся путь изображения.")
        paths.add(image["path"])
        if image["kind"] == "pose":
            if image["id"] not in pose_ids or image["id"] in pose_images:
                fail(f"{label}: изображение не соответствует позам.")
            pose_images.add(image["id"])
        else:
            if image["id"] not in sources or image["id"] in source_images:
                fail(f"{label}: изображение не соответствует исходникам.")
            source_images.add(image["id"])
        images.append(image)
    if len(pose_images) != len(pose_ids) or len(source_images) != len(sources):
        fail(f"{label}: не все изображения перечислены в манифесте.")
    if sources or any(image["kind"] != "pose" for image in images):
        fail(f"{label}: исходники (sources) в архиве каталога запрещены.")
    if len(images) != pose_count:
        fail(f"{label}: число изображений не совпадает с числом поз.")
    if version == 2:
        _validate_profile_extension(raw["profile"], f"{label}.profile")
    return {"version": version, "name": name, "images": images}


def _read_zip_entry(zf: zipfile.ZipFile, info: zipfile.ZipInfo, max_bytes: int, label: str) -> bytes:
    if info.file_size < 0 or info.file_size > max_bytes:
        fail(f"{label}: файл в архиве слишком большой.")
    chunks: List[bytes] = []
    total = 0
    try:
        with zf.open(info, "r") as stream:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    fail(f"{label}: файл в архиве слишком большой.")
                chunks.append(chunk)
    except SyncError:
        raise
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError,
            EOFError, ValueError, zlib.error):
        fail(f"{label}: архив повреждён или использует недопустимый формат.")
    data = b"".join(chunks)
    if len(data) != info.file_size:
        fail(f"{label}: размер файла в архиве не совпадает с заголовком.")
    return data


def safe_zip_entry_name(name: Any) -> bool:
    if not isinstance(name, str):
        return False
    if not name or len(name) > 200 or "\\" in name or "\x00" in name or name.startswith("/"):
        return False
    return all(part not in ("", ".", "..") for part in name.split("/"))


@dataclass
class PackVerification:
    name: str
    first_png: Optional[bytes] = None
    images: Tuple[Dict[str, Any], ...] = field(default_factory=tuple)


def verify_pack(
    pack_bytes: bytes,
    *,
    expected_size: Optional[int] = None,
    expected_sha256: Optional[str] = None,
    expected_name: Optional[str] = None,
    keep_first_png: bool = False,
) -> PackVerification:
    if not isinstance(pack_bytes, (bytes, bytearray)):
        fail("Архив должен быть набором байтов.")
    data = bytes(pack_bytes)
    if len(data) <= 0 or len(data) > PACK_MAX_BYTES:
        fail(f"Архив больше допустимого размера ({PACK_MAX_BYTES} байт) или пуст.")
    if expected_size is not None and len(data) != expected_size:
        fail("Размер архива не совпадает со снимком.")
    actual_sha = sha256_bytes(data)
    if expected_sha256 is not None:
        if not hmac.compare_digest(actual_sha, expected_sha256.lower()):
            fail("SHA-256 архива не совпадает со снимком.")

    try:
        zf = zipfile.ZipFile(io.BytesIO(data), "r")
    except (zipfile.BadZipFile, zipfile.LargeZipFile, OSError, ValueError, EOFError):
        fail("Архив повреждён или не является ZIP.")
    with zf:
        infos = zf.infolist()
        if len(infos) == 0 or len(infos) > MAX_ENTRIES:
            fail("Архив содержит недопустимое число файлов.")
        by_name: Dict[str, zipfile.ZipInfo] = {}
        total_size = 0
        for info in infos:
            entry_name = info.filename
            if not safe_zip_entry_name(entry_name):
                fail("Архив содержит небезопасный путь.")
            if entry_name in by_name:
                fail("Архив содержит повторяющиеся пути.")
            if info.is_dir():
                fail("Архив не должен содержать папки.")
            mode = info.external_attr >> 16
            fmt = stat.S_IFMT(mode)
            if fmt == stat.S_IFLNK:
                fail("Симлинки в архиве запрещены.")
            if fmt not in (0, stat.S_IFREG):
                fail("Архив содержит специальный файл.")
            if info.flag_bits & ~0x0800:
                fail("Зашифрованные или неподдерживаемые флаги ZIP запрещены.")
            if info.extract_version > 20:
                fail("ZIP64 и неподдерживаемые версии ZIP запрещены.")
            if info.compress_type != zipfile.ZIP_STORED:
                fail("Архив питомца должен быть без сжатия.")
            if info.compress_size != info.file_size:
                fail("Архив повреждён: размеры записи не совпадают.")
            if info.file_size < 0 or info.file_size > FILE_MAX_BYTES:
                fail("Файл в архиве слишком большой.")
            if entry_name == "manifest.json":
                if info.file_size > MANIFEST_MAX_BYTES:
                    fail("Манифест архива больше 256 КБ.")
            elif entry_name.startswith("sources/"):
                fail("В архиве каталога запрещены исходники (sources).")
            elif not POSE_ENTRY_RE.fullmatch(entry_name):
                fail("Архив содержит недопустимый файл.")
            total_size += info.file_size
            if total_size > PACK_MAX_BYTES:
                fail("Архив слишком большой.")
            by_name[entry_name] = info

        manifest_info = by_name.get("manifest.json")
        if manifest_info is None:
            fail("В архиве отсутствует manifest.json.")
        manifest_bytes = _read_zip_entry(zf, manifest_info, MANIFEST_MAX_BYTES, "Манифест")
        manifest_text = decode_utf8_strict(manifest_bytes, "Манифест")
        manifest_value = parse_json_strict(manifest_text, "Манифест")
        manifest = _validate_manifest(manifest_value, "Манифест")
        if expected_name is not None and manifest["name"] != expected_name:
            fail("Имя в manifest.json не совпадает с именем из снимка.")
        expected_entries = {"manifest.json", *(image["path"] for image in manifest["images"])}
        if len(expected_entries) != len(infos) or set(by_name.keys()) != expected_entries:
            fail("Состав файлов архива не совпадает с manifest.json.")

        first_png: Optional[bytes] = None
        for index, image in enumerate(manifest["images"]):
            info = by_name.get(image["path"])
            if info is None or info.file_size != image["size"]:
                fail("Размер файла в архиве не совпадает с manifest.json.")
            image_bytes = _read_zip_entry(zf, info, FILE_MAX_BYTES, "Изображение")
            if len(image_bytes) != image["size"]:
                fail("Размер файла в архиве не совпадает с manifest.json.")
            if not hmac.compare_digest(sha256_bytes(image_bytes), image["sha256"]):
                fail("SHA-256 файла в архиве не совпадает с manifest.json.")
            validate_png_structure(
                image_bytes,
                max_side=PNG_MAX_SIDE,
                max_pixels=PNG_MAX_PIXELS,
                label="Изображение позы",
            )
            if index == 0 and keep_first_png:
                first_png = image_bytes
        return PackVerification(
            name=manifest["name"],
            first_png=first_png,
            images=tuple(manifest["images"]),
        )


def _resampling() -> Any:
    image_module = _require_pillow()
    resampling = getattr(image_module, "Resampling", image_module)
    return resampling.LANCZOS


def _encode_preview_png(image: Any) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def make_preview(png_bytes: bytes) -> bytes:
    """Делает прозрачное RGBA-превью PNG не больше 512 px и 256 КБ."""
    image_module = _require_pillow()
    image_module.MAX_IMAGE_PIXELS = PNG_MAX_PIXELS * 2
    if not isinstance(png_bytes, (bytes, bytearray)) or len(png_bytes) <= 0:
        fail("Не удалось получить PNG для превью.")
    validate_png_structure(
        bytes(png_bytes),
        max_side=PNG_MAX_SIDE,
        max_pixels=PNG_MAX_PIXELS,
        label="PNG позы",
    )
    try:
        with image_module.open(io.BytesIO(bytes(png_bytes)), formats=["PNG"]) as source:
            source.load()
            rgba = source.convert("RGBA")
    except SyncError:
        raise
    except Exception:
        fail("PNG позы не декодируется.")
    if max(rgba.size) > PREVIEW_MAX_SIDE:
        rgba.thumbnail((PREVIEW_MAX_SIDE, PREVIEW_MAX_SIDE), _resampling())
    data = _encode_preview_png(rgba)
    while len(data) > PREVIEW_MAX_BYTES:
        width, height = rgba.size
        if width <= 1 and height <= 1:
            fail("Не удалось ужать превью до 256 КБ.")
        next_width = max(1, int(width * 0.8))
        next_height = max(1, int(height * 0.8))
        if next_width == width:
            next_width = max(1, width - 1)
        if next_height == height:
            next_height = max(1, height - 1)
        rgba = rgba.resize((next_width, next_height), _resampling())
        data = _encode_preview_png(rgba)
    if len(data) > PREVIEW_MAX_BYTES:
        fail("Превью больше допустимого размера (256 КБ).")
    validate_png_structure(
        data,
        max_side=PREVIEW_MAX_SIDE,
        max_pixels=PREVIEW_MAX_SIDE * PREVIEW_MAX_SIDE,
        label="Превью",
    )
    return data


# ---------------------------------------------------------------------------
# Локальный индекс и существующий каталог.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CatalogItem:
    id: str
    revision: int
    name: str
    author: str
    description: str
    tags: Tuple[str, ...]
    pack_bytes: int
    sha256: str
    preview_bytes: int
    preview_sha256: str

    def index_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "revision": self.revision,
            "name": self.name,
            "author": self.author,
            "description": self.description,
            "tags": list(self.tags),
            "bytes": self.pack_bytes,
            "sha256": self.sha256,
            "previewBytes": self.preview_bytes,
            "previewSha256": self.preview_sha256,
        }


@dataclass
class ExistingCatalog:
    path: Path
    exists: bool = False
    has_index: bool = False
    index_bytes: Optional[bytes] = None
    items: List[CatalogItem] = field(default_factory=list)
    by_id: Dict[str, CatalogItem] = field(default_factory=dict)
    manifest_names: Dict[str, str] = field(default_factory=dict)


def _parse_catalog_item(value: Any, label: str) -> CatalogItem:
    record = exact_keys(value, INDEX_ITEM_KEYS, label)
    item_id = record["id"]
    if not isinstance(item_id, str) or not ID_RE.fullmatch(item_id):
        fail(f"{label}: некорректный id.")
    revision = positive_integer(record["revision"], MAX_SAFE_INTEGER, f"{label}.revision")
    name = catalog_string(record["name"], MAX_NAME, False, f"{label}.name")
    author = catalog_string(record["author"], MAX_AUTHOR, False, f"{label}.author")
    description = catalog_string(record["description"], MAX_DESCRIPTION, True, f"{label}.description")
    raw_tags = record["tags"]
    if not isinstance(raw_tags, list) or len(raw_tags) > MAX_TAGS:
        fail(f"{label}.tags: ожидается массив до {MAX_TAGS} тегов.")
    tags = tuple(
        catalog_string(tag, MAX_TAG, False, f"{label}.tags[{index}]")
        for index, tag in enumerate(raw_tags)
    )
    pack_bytes = positive_integer(record["bytes"], PACK_MAX_BYTES, f"{label}.bytes")
    digest = normalize_sha256(record["sha256"], f"{label}.sha256")
    if digest != record["sha256"]:
        fail(f"{label}.sha256: ожидается SHA-256 в нижнем регистре.")
    preview_bytes = positive_integer(record["previewBytes"], PREVIEW_MAX_BYTES, f"{label}.previewBytes")
    preview_sha = normalize_sha256(record["previewSha256"], f"{label}.previewSha256")
    if preview_sha != record["previewSha256"]:
        fail(f"{label}.previewSha256: ожидается SHA-256 в нижнем регистре.")
    return CatalogItem(
        item_id,
        revision,
        name,
        author,
        description,
        tags,
        pack_bytes,
        digest,
        preview_bytes,
        preview_sha,
    )


def parse_catalog_index_bytes(data: bytes) -> Tuple[List[CatalogItem], bytes]:
    if len(data) <= 0 or len(data) > INDEX_MAX_BYTES:
        fail(f"index.json больше допустимого размера ({INDEX_MAX_BYTES} байт).")
    text = decode_utf8_strict(data, "index.json")
    value = parse_json_strict(text, "index.json")
    raw = exact_keys(value, INDEX_KEYS, "index.json")
    if not _is_integral(raw["version"]) or int(raw["version"]) != 1:
        fail("index.json: version должен быть 1.")
    raw_items = raw["items"]
    if not isinstance(raw_items, list) or len(raw_items) > MAX_ITEMS:
        fail(f"index.json: items должен быть массивом до {MAX_ITEMS} позиций.")
    seen = set()
    items: List[CatalogItem] = []
    for index, entry in enumerate(raw_items):
        item = _parse_catalog_item(entry, f"index.json: items[{index}]")
        if item.id in seen:
            fail(f"index.json: повторяющийся id {item.id}.")
        seen.add(item.id)
        items.append(item)
    return items, data


def serialize_index(items: Sequence[CatalogItem]) -> bytes:
    ordered = sorted(items, key=lambda item: item.id)
    document = {"version": 1, "items": [item.index_dict() for item in ordered]}
    text = json.dumps(document, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    data = text.encode("utf-8")
    if len(data) > INDEX_MAX_BYTES:
        fail(f"Индекс каталога больше допустимого размера ({INDEX_MAX_BYTES} байт).")
    return data


def _lstat_or_none(path: Path) -> Optional[os.stat_result]:
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None
    except OSError:
        fail("Не удалось проверить путь каталога.")


def _read_regular_file(path: Path, max_bytes: int, label: str, expected_size: Optional[int] = None) -> bytes:
    info = _lstat_or_none(path)
    if info is None:
        fail(f"{label}: файл не найден.")
    if stat.S_ISLNK(info.st_mode):
        fail(f"{label}: симлинки запрещены.")
    if not stat.S_ISREG(info.st_mode):
        fail(f"{label}: ожидается обычный файл.")
    if info.st_size <= 0 or info.st_size > max_bytes:
        fail(f"{label}: файл пуст или больше допустимого размера ({max_bytes} байт).")
    if expected_size is not None and info.st_size != expected_size:
        fail(f"{label}: размер файла не совпадает с индексом.")
    try:
        with open(path, "rb") as handle:
            data = handle.read(max_bytes + 1)
    except OSError:
        fail(f"{label}: не удалось прочитать файл.")
    if len(data) != info.st_size:
        fail(f"{label}: файл изменился во время чтения.")
    if len(data) <= 0 or len(data) > max_bytes:
        fail(f"{label}: файл пуст или больше допустимого размера ({max_bytes} байт).")
    return data


def _walk_existing_tree(root: Path) -> Tuple[set, set]:
    dirs = set()
    files = set()

    def walk(directory: Path, prefix: str) -> None:
        try:
            with os.scandir(directory) as iterator:
                entries = list(iterator)
        except OSError:
            fail("Не удалось прочитать содержимое каталога.")
        for entry in entries:
            relative = f"{prefix}/{entry.name}" if prefix else entry.name
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                fail("Не удалось проверить элемент каталога.")
            if stat.S_ISLNK(info.st_mode):
                fail("Симлинки в каталоге запрещены.")
            if stat.S_ISDIR(info.st_mode):
                dirs.add(relative)
                walk(Path(entry.path), relative)
            elif stat.S_ISREG(info.st_mode):
                files.add(relative)
            else:
                fail("В каталоге допустимы только обычные файлы и папки.")

    walk(root, "")
    return dirs, files


def load_existing_catalog(path: Path) -> ExistingCatalog:
    info = _lstat_or_none(path)
    if info is None:
        return ExistingCatalog(path=path, exists=False)
    if stat.S_ISLNK(info.st_mode):
        fail("Каталог не может быть симлинком.")
    if not stat.S_ISDIR(info.st_mode):
        fail("--catalog должен указывать на папку.")
    try:
        with os.scandir(path) as iterator:
            entries = list(iterator)
    except OSError:
        fail("Не удалось прочитать каталог.")
    if not entries:
        return ExistingCatalog(path=path, exists=True, has_index=False)

    dirs, files = _walk_existing_tree(path)
    if "index.json" not in files:
        fail("В существующем каталоге отсутствует index.json.")
    index_bytes = _read_regular_file(path / "index.json", INDEX_MAX_BYTES, "index.json")
    items, index_bytes = parse_catalog_index_bytes(index_bytes)
    expected_dirs = set()
    expected_files = {"index.json"}
    for item in items:
        expected_dirs.add(item.id)
        expected_dirs.add(f"{item.id}/{item.revision}")
        expected_files.add(f"{item.id}/{item.revision}/pet.sdpack")
        expected_files.add(f"{item.id}/{item.revision}/preview.png")
    if dirs != expected_dirs or files != expected_files:
        fail("Структура существующего каталога не совпадает с index.json.")

    manifest_names: Dict[str, str] = {}
    by_id: Dict[str, CatalogItem] = {}
    for item in items:
        revision_dir = path / item.id / str(item.revision)
        pack_path = revision_dir / "pet.sdpack"
        preview_path = revision_dir / "preview.png"
        pack_bytes = _read_regular_file(
            pack_path,
            PACK_MAX_BYTES,
            f"Архив {item.id}/{item.revision}",
            expected_size=item.pack_bytes,
        )
        if not hmac.compare_digest(sha256_bytes(pack_bytes), item.sha256):
            fail(f"Существующий архив {item.id}/{item.revision} не совпадает с index.json.")
        pack_info = verify_pack(
            pack_bytes,
            expected_size=item.pack_bytes,
            expected_sha256=item.sha256,
            expected_name=None,
            keep_first_png=False,
        )
        manifest_names[item.id] = pack_info.name
        preview_bytes = _read_regular_file(
            preview_path,
            PREVIEW_MAX_BYTES,
            f"Обложка {item.id}/{item.revision}",
            expected_size=item.preview_bytes,
        )
        if not hmac.compare_digest(sha256_bytes(preview_bytes), item.preview_sha256):
            fail(f"Существующая обложка {item.id}/{item.revision} не совпадает с index.json.")
        validate_preview_bytes(preview_bytes, f"Обложка {item.id}/{item.revision}")
        by_id[item.id] = item
    return ExistingCatalog(
        path=path,
        exists=True,
        has_index=True,
        index_bytes=index_bytes,
        items=items,
        by_id=by_id,
        manifest_names=manifest_names,
    )


# ---------------------------------------------------------------------------
# Планирование синхронизации.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PlannedItem:
    snapshot: SnapshotItem
    action: str  # reuse | update | new
    old: Optional[CatalogItem] = None


def is_language_tag(tag: str) -> bool:
    """Распознаёт управляемые теги языка, включая исторические названия."""
    return tag.startswith(LANG_TAG_PREFIX) or tag in LEGACY_LANGUAGE_TAGS.values()


def language_tags_for(code: str) -> Tuple[str, ...]:
    """Теги языка: ровно один lang:<code> и исторический тег для ru/en."""
    tags = [f"{LANG_TAG_PREFIX}{code}"]
    legacy = LEGACY_LANGUAGE_TAGS.get(code)
    if legacy is not None:
        tags.append(legacy)
    return tuple(tags)


def apply_language_tags(
    existing_tags: Sequence[str],
    language: Optional[str],
    action: str,
) -> Tuple[str, ...]:
    """Пересчитывает теги позиции с учётом языка из снимка Worker.

    При известном языке предыдущие lang:* и исторические названия языка
    заменяются; ручные теги сохраняются. Языковые теги имеют приоритет при
    переполнении лимита: отбрасываются самые последние ручные теги.
    Без language у неизменённой позиции (reuse) теги не трогаются; у новой
    ревизии/новой позиции прежние языковые теги очищаются.
    """
    old_tags = tuple(existing_tags)
    if language is not None:
        manual = [tag for tag in old_tags if not is_language_tag(tag)]
        merged = [*language_tags_for(language), *manual]
        return tuple(merged[:MAX_TAGS])
    if action == "reuse":
        return old_tags
    return tuple(tag for tag in old_tags if not is_language_tag(tag))


def reuse_record(old: CatalogItem, language: Optional[str]) -> CatalogItem:
    tags = apply_language_tags(old.tags, language, "reuse")
    if tags == old.tags:
        return old
    return replace(old, tags=tags)


def build_plan(existing: ExistingCatalog, snapshot: Snapshot) -> List[PlannedItem]:
    planned: List[PlannedItem] = []
    for item in snapshot.items:
        old = existing.by_id.get(item.id)
        if old is None:
            planned.append(PlannedItem(item, "new"))
            continue
        if item.revision < old.revision:
            fail(f"Откат ревизии запрещён: {item.id} {old.revision} → {item.revision}.")
        if item.revision == old.revision:
            if not hmac.compare_digest(item.sha256, old.sha256):
                fail(f"Смена SHA-256 на той же ревизии запрещена: {item.id}/{item.revision}.")
            if item.size != old.pack_bytes:
                fail(f"Смена размера на той же ревизии запрещена: {item.id}/{item.revision}.")
            manifest_name = existing.manifest_names.get(item.id)
            if manifest_name is not None and manifest_name != item.name:
                fail(f"Имя в архиве не совпадает со снимком: {item.id}/{item.revision}.")
            planned.append(PlannedItem(item, "reuse", old))
        else:
            planned.append(PlannedItem(item, "update", old))
    planned.sort(key=lambda plan: plan.snapshot.id)
    return planned


def _records_for_reuse(plans: Sequence[PlannedItem]) -> List[CatalogItem]:
    records: List[CatalogItem] = []
    for plan in plans:
        old = plan.old
        if old is None:
            fail("Внутренняя ошибка планирования.")
        records.append(reuse_record(old, plan.snapshot.language))
    return records


# ---------------------------------------------------------------------------
# Атомарная замена каталога.
# ---------------------------------------------------------------------------
def _ensure_parent_dir(parent: Path) -> List[Path]:
    info = _lstat_or_none(parent)
    if info is not None:
        if stat.S_ISLNK(info.st_mode):
            fail("Родительская папка каталога не может быть симлинком.")
        if not stat.S_ISDIR(info.st_mode):
            fail("Родительский путь каталога не является папкой.")
        return []
    missing: List[Path] = []
    current = parent
    while _lstat_or_none(current) is None:
        missing.append(current)
        if current.parent == current:
            break
        current = current.parent
    ancestor = _lstat_or_none(current)
    if ancestor is None or not stat.S_ISDIR(ancestor.st_mode):
        fail("Родительский путь каталога не является папкой.")
    created: List[Path] = []
    for directory in reversed(missing):
        try:
            os.mkdir(directory)
        except OSError:
            _remove_empty_dirs(created)
            fail("Не удалось создать родительскую папку каталога.")
        created.append(directory)
    return created


def _remove_empty_dirs(directories: Sequence[Path]) -> None:
    for directory in reversed(list(directories)):
        try:
            os.rmdir(directory)
        except OSError:
            pass


def _is_retryable_rename_error(exc: OSError) -> bool:
    if exc.errno in (13, 16, 17):  # EACCES, EBUSY, EEXIST
        return True
    if getattr(exc, "winerror", None) in (5, 32, 33):
        return True
    return False


def _rename_retry(source: Path, destination: Path) -> None:
    for attempt in range(8):
        try:
            os.rename(source, destination)
            return
        except OSError as exc:
            if not _is_retryable_rename_error(exc) or attempt >= 7:
                raise
            time.sleep(0.05 * (attempt + 1))


def _remove_tree_quiet(path: Path) -> None:
    for attempt in range(8):
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError:
            if attempt >= 7:
                return
            time.sleep(0.05 * (attempt + 1))


def _recheck_target_unchanged(existing: ExistingCatalog) -> None:
    info = _lstat_or_none(existing.path)
    if not existing.exists:
        if info is not None:
            fail("Каталог появился во время синхронизации.")
        return
    if info is None or stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        fail("Каталог изменился во время синхронизации.")
    if existing.has_index:
        attempt = _lstat_or_none(existing.path / "index.json")
        if attempt is None or stat.S_ISLNK(attempt.st_mode) or not stat.S_ISREG(attempt.st_mode):
            fail("index.json изменился во время синхронизации.")
        current = _read_regular_file(existing.path / "index.json", INDEX_MAX_BYTES, "index.json")
        if current != existing.index_bytes:
            fail("index.json изменился во время синхронизации.")
    else:
        try:
            with os.scandir(existing.path) as iterator:
                if any(True for _ in iterator):
                    fail("Каталог изменился во время синхронизации.")
        except OSError:
            fail("Не удалось проверить каталог перед заменой.")


def _commit_temp(temp_dir: Path, existing: ExistingCatalog) -> None:
    target = existing.path
    if not existing.exists:
        _rename_retry(temp_dir, target)
        return
    backup = target.parent / f".{target.name}.backup-{secrets.token_hex(8)}"
    if _lstat_or_none(backup) is not None:
        fail("Не удалось подобрать временное имя для резервной копии.")
    _rename_retry(target, backup)
    try:
        _rename_retry(temp_dir, target)
    except BaseException:
        try:
            if _lstat_or_none(target) is None:
                _rename_retry(backup, target)
        except Exception:
            pass
        raise
    _remove_tree_quiet(backup)


def _copy_file_exclusive(source: Path, destination: Path) -> None:
    try:
        with open(source, "rb") as reader, open(destination, "xb") as writer:
            while True:
                chunk = reader.read(1024 * 1024)
                if not chunk:
                    break
                writer.write(chunk)
    except FileExistsError:
        fail("Повторяющийся путь в новом каталоге.")
    except OSError:
        fail("Не удалось скопировать проверенный файл каталога.")


def _write_file_exclusive(path: Path, data: bytes) -> None:
    try:
        with open(path, "xb") as handle:
            handle.write(data)
    except FileExistsError:
        fail("Повторяющийся путь в новом каталоге.")
    except OSError:
        fail("Не удалось записать файл каталога.")


def _write_item_files(
    root: Path,
    item_id: str,
    revision: int,
    pack_bytes: Optional[bytes],
    preview_bytes: Optional[bytes],
    existing: Optional[ExistingCatalog] = None,
) -> None:
    item_dir = root / item_id
    revision_dir = item_dir / str(revision)
    try:
        item_dir.mkdir(exist_ok=True)
        revision_dir.mkdir(exist_ok=True)
    except OSError:
        fail("Не удалось создать папки каталога.")
    pack_path = revision_dir / "pet.sdpack"
    preview_path = revision_dir / "preview.png"
    if pack_bytes is not None and preview_bytes is not None:
        _write_file_exclusive(pack_path, pack_bytes)
        _write_file_exclusive(preview_path, preview_bytes)
    elif existing is not None:
        source_dir = existing.path / item_id / str(revision)
        _copy_file_exclusive(source_dir / "pet.sdpack", pack_path)
        _copy_file_exclusive(source_dir / "preview.png", preview_path)
    else:
        fail("Внутренняя ошибка подготовки файлов.")


# ---------------------------------------------------------------------------
# Основная синхронизация.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SyncResult:
    changed: bool
    count: int


def sync_catalog(
    origin: str,
    catalog: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    attempts: int = DEFAULT_ATTEMPTS,
    backoff: float = DEFAULT_RETRY_BACKOFF,
    sleep: Callable[[float], None] = time.sleep,
    opener: Any = None,
) -> SyncResult:
    catalog_path = Path(os.path.abspath(os.fspath(catalog)))
    existing = load_existing_catalog(catalog_path)
    client = HttpClient(
        origin,
        timeout=timeout,
        attempts=attempts,
        backoff=backoff,
        sleep=sleep,
        opener=opener,
    )
    snapshot = client.fetch_snapshot()
    plans = build_plan(existing, snapshot)

    # Быстрый путь: все позиции уже готовы, а индекс совпадает байт в байт.
    if existing.has_index and all(plan.action == "reuse" for plan in plans):
        records = _records_for_reuse(plans)
        index_bytes = serialize_index(records)
        if index_bytes == existing.index_bytes:
            second = client.fetch_snapshot()
            if second != snapshot:
                fail("Снимок каталога изменился во время синхронизации.")
            return SyncResult(changed=False, count=len(records))

    parent = catalog_path.parent
    created_parents: List[Path] = []
    temp_dir: Optional[Path] = None
    succeeded = False
    try:
        created_parents = _ensure_parent_dir(parent)
        try:
            temp_dir = Path(
                tempfile.mkdtemp(prefix=f".{catalog_path.name}.sync-", dir=str(parent))
            )
        except OSError:
            fail("Не удалось создать временную папку рядом с каталогом.")
        records: List[CatalogItem] = []
        for plan in plans:
            item = plan.snapshot
            if plan.action == "reuse":
                old = plan.old
                if old is None:
                    fail("Внутренняя ошибка планирования.")
                _write_item_files(
                    temp_dir,
                    item.id,
                    item.revision,
                    None,
                    None,
                    existing=existing,
                )
                records.append(reuse_record(old, item.language))
                continue

            pack_bytes = client.fetch_pack(item)
            pack_info = verify_pack(
                pack_bytes,
                expected_size=item.size,
                expected_sha256=item.sha256,
                expected_name=item.name,
                keep_first_png=True,
            )
            if pack_info.first_png is None:
                fail("В архиве не найден PNG для превью.")
            preview_bytes = make_preview(pack_info.first_png)
            if plan.action == "update" and plan.old is not None:
                author = plan.old.author
                description = plan.old.description
                tags = apply_language_tags(plan.old.tags, item.language, "update")
            else:
                author = NEW_AUTHOR
                description = NEW_DESCRIPTION
                tags = apply_language_tags(NEW_TAGS, item.language, "new")
            record = CatalogItem(
                id=item.id,
                revision=item.revision,
                name=item.name,
                author=author,
                description=description,
                tags=tags,
                pack_bytes=item.size,
                sha256=item.sha256,
                preview_bytes=len(preview_bytes),
                preview_sha256=sha256_bytes(preview_bytes),
            )
            _write_item_files(
                temp_dir,
                item.id,
                item.revision,
                pack_bytes,
                preview_bytes,
            )
            records.append(record)

        index_bytes = serialize_index(records)
        _write_file_exclusive(temp_dir / "index.json", index_bytes)

        second = client.fetch_snapshot()
        if second != snapshot:
            fail("Снимок каталога изменился во время синхронизации.")

        _recheck_target_unchanged(existing)

        if (
            existing.has_index
            and existing.index_bytes == index_bytes
            and all(plan.action == "reuse" for plan in plans)
        ):
            _remove_tree_quiet(temp_dir)
            temp_dir = None
            succeeded = True
            return SyncResult(changed=False, count=len(records))

        _commit_temp(temp_dir, existing)
        temp_dir = None
        succeeded = True
        return SyncResult(changed=True, count=len(records))
    finally:
        if temp_dir is not None:
            _remove_tree_quiet(temp_dir)
        if not succeeded:
            _remove_empty_dirs(created_parents)


# ---------------------------------------------------------------------------
# CLI.
# ---------------------------------------------------------------------------
def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Синхронизация публичного каталога питомцев catalog/v1 по снимку Worker."
    )
    parser.add_argument("--origin", required=True, help="Origin Worker, например https://pet.acc.workers.dev")
    parser.add_argument("--catalog", required=True, help="Путь к папке catalog/v1 в checkout")
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help=f"Таймаут одного запроса в секундах (по умолчанию {DEFAULT_TIMEOUT:g})",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    try:
        args = parse_args(argv)
        if args.catalog is None or str(args.catalog).strip() == "":
            fail("Не указан --catalog.")
        result = sync_catalog(
            args.origin,
            args.catalog,
            timeout=args.timeout,
        )
        if result.changed:
            print(f"Каталог синхронизирован: {result.count} поз.")
        else:
            print(f"Каталог актуален: {result.count} поз., изменений нет.")
        return 0
    except SyncError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Ошибка: синхронизация прервана.", file=sys.stderr)
        return 1
    except Exception:
        print("Ошибка: внутренняя ошибка синхронизации.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
