#!/usr/bin/env python3
"""Сборка автономного архива питомца .sdpack v2 (формат sdacha-pet).

Использование:
    python scripts/build.py recipe.json out.sdpack

Скрипт использует только стандартную библиотеку Python и не обращается к сети.
Подробное описание рецепта и формата архива — в ../references/format.md.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
import sys
import unicodedata
import uuid
import zipfile
import zlib
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Any, NoReturn

MANIFEST_FORMAT = "sdacha-pet"
MANIFEST_VERSION = 2

LIMITS = {
    "total": 64 * 1024 * 1024,
    "file": 20 * 1024 * 1024,
    "manifest": 256 * 1024,
    "min_poses": 1,
    "max_poses": 36,
}

MAX_NAME_LEN = 64
MAX_POSE_NAME_LEN = 60
MAX_POSE_KEY_LEN = 32
MAX_SAFE_INTEGER = 2**53 - 1

PNG_MAX_SIDE = 8192
PNG_MAX_PIXELS = 16 * 1024 * 1024

ROLE_ORDER = [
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
]

MOTION_PRESETS = {
    "idle": "calm",
    "sleep": "dream",
    "wake": "breathe",
    "curious": "sway",
    "startled": "scare",
    "tap": "jump",
    "petting": "joy",
    "annoyed": "shake",
    "greeting": "sway",
    "speaking": "talk",
    "thinking": "float",
    "hint": "sway",
    "point": "still",
    "success": "joy",
    "warning": "shake",
    "error": "scare",
    "achievement": "joy",
    "custom": "still",
}

ROLE_DURATION = {"speaking": 5000, "startled": 1200, "wake": 1500}
DEFAULT_DURATION = 2000
DEFAULT_ANGLE = 1.1
SPEAKING_ANGLE = 0.6

POSE_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
STABLE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
PHRASE_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
PHRASE_ANGLE_RE = re.compile(r"[<>]")
PHRASE_LINK_RE = re.compile(
    r"(?:https?://|://|www\.|(?:javascript|data|vbscript):)",
    re.IGNORECASE,
)

PHRASE_PLACEHOLDERS = {
    "pet",
    "user",
    "amount",
    "category",
    "purchases",
    "items",
    "progress",
    "remaining",
}
PHRASE_PERSONALITIES = {"sleepy", "curious", "playful", "caring", "keeper", "custom"}
PHRASE_FREQUENCIES = {"rare", "sometimes", "often", "custom"}

# Простые события рецепта -> (событие профиля фраз, действие по умолчанию).
PHRASE_EVENTS = {
    "greeting": ("greeting", "greeting"),
    "tap": ("gesture", "gesture_tap"),
    "petting": ("gesture", "gesture_stroke"),
    "purchase": ("purchase", "purchase_add"),
    "income": ("income", "income_add"),
    "pot": ("pot", "pot_deposit"),
}

ACTION_EVENTS = {
    "purchase_add": "purchase",
    "purchase_edit": "purchase",
    "purchase_delete": "purchase",
    "purchase_cancel": "purchase",
    "purchase_error": "purchase",
    "receipt_scan": "receipt",
    "receipt_review": "receipt",
    "receipt_save": "receipt",
    "receipt_cancel": "receipt",
    "receipt_error": "receipt",
    "income_add": "income",
    "income_edit": "income",
    "income_delete": "income",
    "income_cancel": "income",
    "pot_deposit": "pot",
    "pot_withdraw": "pot",
    "pot_achieved": "pot",
    "debt_add": "debt",
    "debt_repay": "debt",
    "debt_return": "debt",
    "gesture_tap": "gesture",
    "gesture_stroke": "gesture",
    "gesture_double": "gesture",
    "gesture_annoyed": "gesture",
    "gesture_drag_start": "gesture",
    "gesture_drag_end": "gesture",
    "sleep": "sleep",
    "wake": "sleep",
    "startled": "sleep",
    "screen": "screen",
    "greeting": "greeting",
}

DEFAULT_RULE_IDS = {
    "default-greeting",
    "default-sleep",
    "default-wake",
    "default-startled",
    "default-tap",
    "default-double",
    "default-stroke",
    "default-annoyed",
    "default-purchase-add",
    "default-receipt-save",
    "default-income-add",
    "default-pot-deposit",
    "default-pot-achieved",
    "default-pot-milestone-25",
    "default-pot-milestone-50",
    "default-pot-milestone-90",
    "default-debt-repay-closed",
    "default-debt-return-closed",
    "default-theme-favorite",
    "default-theme-cafe",
    "default-theme-transport",
    "default-theme-groceries",
    "default-theme-gift",
    "default-theme-long-receipt",
}

BUBBLE_POSITION_MODES = ("auto", "top", "bottom", "left", "right", "custom")
BUBBLE_TAIL_SIDES = ("auto", "top", "bottom", "left", "right")
BUBBLE_SHAPES = ("rounded", "pill", "square", "speech")
BUBBLE_ANIMATION_KINDS = ("none", "fade", "scale", "slide")
BUBBLE_FONT_FAMILIES = ("sans", "display", "mono")
BUBBLE_FONT_WEIGHTS = (400, 500, 600, 700)


class BuildError(Exception):
    """Понятная ошибка рецепта, входных файлов или сборки архива."""


def fail(message: str) -> NoReturn:
    raise BuildError(message)


@dataclass
class _Pose:
    key: str
    id: str
    name: str
    x: Any
    y: Any
    scale: Any
    flip: bool
    data: bytes

    @property
    def path(self) -> str:
        return f"poses/{self.id}.png"

    def config_entry(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "x": self.x,
            "y": self.y,
            "scale": self.scale,
            "flip": self.flip,
        }

    def image_entry(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "kind": "pose",
            "id": self.id,
            "sha256": hashlib.sha256(self.data).hexdigest(),
            "type": "image/png",
            "size": len(self.data),
        }


@dataclass(frozen=True)
class BuildResult:
    output: Path
    manifest: dict[str, Any]
    size: int
    sha256: str

    @property
    def name(self) -> str:
        return str(self.manifest["name"])

    @property
    def pose_count(self) -> int:
        return len(self.manifest["images"])


# ---------------------------------------------------------------------------
# Общие проверки значений


def _has_control(value: str) -> bool:
    return any(unicodedata.category(char) == "Cc" for char in value)


def _is_number(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return math.isfinite(value)
    return False


def _as_record(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        fail(f"{where}: ожидается объект JSON")
    return value


def _check_keys(
    value: dict[str, Any],
    allowed: list[str] | tuple[str, ...],
    required: list[str] | tuple[str, ...],
    where: str,
) -> None:
    allowed_set = set(allowed)
    for key in value:
        if key not in allowed_set:
            fail(
                f"{where}: неизвестное поле «{key}»; допустимые поля: "
                f"{', '.join(allowed)}"
            )
    for key in required:
        if key not in value:
            fail(f"{where}: отсутствует обязательное поле «{key}»")


def _as_bool(value: Any, where: str) -> bool:
    if not isinstance(value, bool):
        fail(f"{where}: ожидается true или false")
    return value


def _as_int(value: Any, where: str, minimum: int, maximum: int) -> int:
    if not _is_number(value):
        fail(f"{where}: ожидается целое число")
    if isinstance(value, float):
        if not value.is_integer():
            fail(f"{where}: ожидается целое число")
        result = int(value)
    else:
        result = value
    if result < minimum or result > maximum:
        fail(f"{where}: значение {result} вне диапазона {minimum}..{maximum}")
    return result


def _as_num(value: Any, where: str, minimum: float, maximum: float) -> Any:
    if not _is_number(value):
        fail(f"{where}: ожидается число")
    if value < minimum or value > maximum:
        fail(f"{where}: значение {value} вне диапазона {minimum}..{maximum}")
    return value


def _as_str(
    value: Any,
    where: str,
    *,
    min_len: int = 1,
    max_len: int | None = None,
    trimmed: bool = False,
) -> str:
    if not isinstance(value, str):
        fail(f"{where}: ожидается строка")
    if trimmed and value != value.strip():
        fail(f"{where}: уберите пробелы по краям")
    if len(value) < min_len:
        fail(f"{where}: строка не может быть пустой")
    if max_len is not None and len(value) > max_len:
        fail(f"{where}: строка длиннее {max_len} символов")
    if _has_control(value):
        fail(f"{where}: строка содержит управляющие символы")
    return value


# ---------------------------------------------------------------------------
# Чтение рецепта


def _load_json(path: Path) -> Any:
    if path.is_dir():
        fail(f"путь к рецепту указывает на папку: {path}")
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        fail(f"рецепт не найден: {path}")
    except UnicodeDecodeError:
        fail(f"рецепт должен быть в кодировке UTF-8: {path}")
    except OSError as error:
        fail(f"не удалось прочитать рецепт {path}: {error}")

    def no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                fail(f"рецепт: ключ «{key}» указан повторно")
            result[key] = value
        return result

    def reject_constant(value: str) -> NoReturn:
        fail(f"рецепт: недопустимое число {value}")

    def parse_float(value: str) -> float:
        number = float(value)
        if not math.isfinite(number):
            fail(f"рецепт: недопустимое число {value}")
        return number

    try:
        return json.loads(
            raw,
            object_pairs_hook=no_duplicates,
            parse_constant=reject_constant,
            parse_float=parse_float,
        )
    except json.JSONDecodeError as error:
        fail(
            "рецепт: некорректный JSON "
            f"(строка {error.lineno}, столбец {error.colno}): {error.msg}"
        )


# ---------------------------------------------------------------------------
# Проверка PNG без внешних библиотек


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_PNG_DEPTHS = {
    0: {1, 2, 4, 8, 16},
    2: {8, 16},
    3: {1, 2, 4, 8},
    4: {8, 16},
    6: {8, 16},
}
_PNG_CRITICAL = {"IHDR", "PLTE", "IDAT", "IEND"}
_ADAM7 = (
    (0, 0, 8, 8),
    (4, 0, 8, 8),
    (0, 4, 4, 8),
    (2, 0, 4, 4),
    (0, 2, 2, 4),
    (1, 0, 2, 2),
    (0, 1, 1, 2),
)


def _scanline_layout(
    width: int, height: int, bits_per_pixel: int, interlace: int
) -> list[tuple[int, int]]:
    """Возвращает пары (строк, длина строки в байтах) для проверки данных PNG."""
    if interlace == 0:
        return [(height, 1 + (width * bits_per_pixel + 7) // 8)]
    passes: list[tuple[int, int]] = []
    for x0, y0, dx, dy in _ADAM7:
        pass_width = (width - x0 + dx - 1) // dx if width > x0 else 0
        pass_height = (height - y0 + dy - 1) // dy if height > y0 else 0
        if pass_width > 0 and pass_height > 0:
            passes.append(
                (pass_height, 1 + (pass_width * bits_per_pixel + 7) // 8)
            )
    return passes


def validate_png(data: bytes, where: str) -> dict[str, int]:
    """Проверяет структуру, CRC, zlib-данные и прозрачность PNG."""
    if len(data) < 8 or data[:8] != PNG_SIGNATURE:
        fail(f"{where}: файл не является PNG")
    position = 8
    ihdr: dict[str, int] | None = None
    idat = bytearray()
    saw_idat = False
    saw_plte = False
    saw_trns = False
    saw_iend = False
    first = True

    while position < len(data):
        if position + 8 > len(data):
            fail(f"{where}: PNG обрезан (заголовок чанка)")
        length = struct.unpack(">I", data[position : position + 4])[0]
        if length > 0x7FFFFFFF:
            fail(f"{where}: слишком большой чанк PNG")
        end = position + 12 + length
        if end > len(data):
            fail(f"{where}: PNG обрезан (чанк не помещается в файл)")
        raw_type = data[position + 4 : position + 8]
        try:
            chunk_type = raw_type.decode("ascii")
        except UnicodeDecodeError:
            fail(f"{where}: некорректный тип чанка PNG")
        if not re.fullmatch(r"[A-Za-z]{4}", chunk_type):
            fail(f"{where}: некорректный тип чанка PNG")
        chunk = data[position + 8 : position + 8 + length]
        expected_crc = struct.unpack(">I", data[position + 8 + length : end])[0]
        actual_crc = zlib.crc32(raw_type + chunk) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            fail(f"{where}: неверная контрольная сумма чанка {chunk_type}")
        if first:
            if chunk_type != "IHDR":
                fail(f"{where}: PNG должен начинаться с IHDR")
            first = False

        if chunk_type == "IHDR":
            if ihdr is not None:
                fail(f"{where}: повторный IHDR")
            if length != 13:
                fail(f"{where}: неверная длина IHDR")
            width, height, depth, color, comp, filt, interlace = struct.unpack(
                ">IIBBBBB", chunk
            )
            if (
                width < 1
                or height < 1
                or width > PNG_MAX_SIDE
                or height > PNG_MAX_SIDE
                or width * height > PNG_MAX_PIXELS
            ):
                fail(f"{where}: недопустимый размер PNG {width}x{height}")
            if color not in _PNG_DEPTHS or depth not in _PNG_DEPTHS[color]:
                fail(f"{where}: недопустимый тип цвета или глубина PNG")
            if comp != 0 or filt != 0 or interlace not in (0, 1):
                fail(f"{where}: неподдерживаемый метод сжатия или чересстрочности PNG")
            ihdr = {
                "width": width,
                "height": height,
                "bit_depth": depth,
                "color_type": color,
                "interlace": interlace,
            }
        else:
            if ihdr is None:
                fail(f"{where}: чанк PNG раньше IHDR")
            if chunk_type == "PLTE":
                if saw_plte or saw_idat:
                    fail(f"{where}: PLTE расположен не по порядку")
                if ihdr["color_type"] in (0, 4):
                    fail(f"{where}: PLTE недопустим для оттенков серого")
                if length == 0 or length % 3 != 0 or length > 768:
                    fail(f"{where}: неверная палитра PLTE")
                entries = length // 3
                if ihdr["color_type"] == 3 and entries > (1 << ihdr["bit_depth"]):
                    fail(f"{where}: палитра больше глубины цвета")
                saw_plte = True
            elif chunk_type == "tRNS":
                if saw_idat:
                    fail(f"{where}: tRNS расположен после IDAT")
                if ihdr["color_type"] in (4, 6):
                    fail(f"{where}: tRNS недопустим для PNG с альфа-каналом")
                if ihdr["color_type"] == 3 and not saw_plte:
                    fail(f"{where}: tRNS раньше PLTE")
                saw_trns = True
            elif chunk_type == "IDAT":
                if ihdr["color_type"] == 3 and not saw_plte:
                    fail(f"{where}: PNG с палитрой без PLTE")
                idat.extend(chunk)
                saw_idat = True
            elif chunk_type == "IEND":
                if length != 0:
                    fail(f"{where}: неверная длина IEND")
                if end != len(data):
                    fail(f"{where}: лишние данные после IEND")
                saw_iend = True
                position = end
                break
            elif chunk_type[0].isupper():
                fail(f"{where}: неизвестный критический чанк {chunk_type}")
        position = end

    if not saw_iend:
        fail(f"{where}: PNG обрезан (нет IEND)")
    if position != len(data):
        fail(f"{where}: лишние данные после IEND")
    if ihdr is None:
        fail(f"{where}: PNG без IHDR")
    if not saw_idat:
        fail(f"{where}: PNG без данных изображения (IDAT)")
    if ihdr["color_type"] == 3 and not saw_plte:
        fail(f"{where}: PNG с палитрой без PLTE")

    has_alpha = ihdr["color_type"] in (4, 6) or saw_trns
    if not has_alpha:
        fail(
            f"{where}: PNG должен быть прозрачным "
            "(нужен альфа-канал RGBA/GA или чанк tRNS)"
        )

    try:
        decoder = zlib.decompressobj()
        raw = decoder.decompress(bytes(idat))
        raw += decoder.flush()
    except zlib.error as error:
        fail(f"{where}: не удалось распаковать данные PNG: {error}")
    if not decoder.eof or decoder.unused_data or decoder.unconsumed_tail:
        fail(f"{where}: повреждённый поток данных PNG")

    channels = _PNG_CHANNELS[ihdr["color_type"]]
    bits_per_pixel = channels * ihdr["bit_depth"]
    layout = _scanline_layout(
        ihdr["width"], ihdr["height"], bits_per_pixel, ihdr["interlace"]
    )
    expected = 0
    for rows, row_length in layout:
        expected += rows * row_length
    if len(raw) != expected:
        fail(
            f"{where}: повреждённые данные изображения PNG "
            f"(размер {len(raw)}, ожидалось {expected})"
        )
    offset = 0
    for rows, row_length in layout:
        for _ in range(rows):
            if raw[offset] > 4:
                fail(f"{where}: недопустимый фильтр строки PNG")
            offset += row_length
    return ihdr


# ---------------------------------------------------------------------------
# Позы и пути


def _resolve_pose_file(raw: Any, base_dir: Path, where: str) -> Path:
    if not isinstance(raw, str) or not raw:
        fail(f"{where}: путь к PNG должен быть непустой строкой")
    if "\x00" in raw or any(ord(char) < 0x20 or ord(char) == 0x7F for char in raw):
        fail(f"{where}: недопустимые символы в пути")
    normalized = raw.replace("\\", "/")
    if normalized.startswith("/") or re.match(r"^[A-Za-z]:", normalized):
        fail(f"{where}: путь должен быть относительным: {raw!r}")
    parts = normalized.split("/")
    if any(part in ("", ".", "..") for part in parts):
        fail(
            f"{where}: путь не должен содержать пустые сегменты, «.» или «..»: "
            f"{raw!r}"
        )
    pure = PurePosixPath(*parts)
    if pure.suffix.lower() != ".png":
        fail(f"{where}: файл позы должен иметь расширение .png: {raw!r}")
    base = base_dir.resolve()
    target = (base / Path(*parts)).resolve()
    if not target.is_relative_to(base):
        fail(f"{where}: файл позы должен находиться внутри папки рецепта: {raw!r}")
    if not target.exists():
        fail(f"{where}: файл позы не найден: {raw!r}")
    if not target.is_file():
        fail(f"{where}: путь позы должен указывать на файл: {raw!r}")
    return target


def _build_poses(raw_poses: Any, recipe_dir: Path) -> list[_Pose]:
    if not isinstance(raw_poses, list):
        fail("poses: ожидается массив поз")
    if len(raw_poses) < LIMITS["min_poses"]:
        fail(f"poses: нужна минимум {LIMITS['min_poses']} поза")
    if len(raw_poses) > LIMITS["max_poses"]:
        fail(f"poses: допустимо не больше {LIMITS['max_poses']} поз")
    poses: list[_Pose] = []
    used_keys: set[str] = set()
    total_bytes = 0
    for index, raw in enumerate(raw_poses):
        where = f"poses[{index}]"
        obj = _as_record(raw, where)
        _check_keys(
            obj,
            ["key", "file", "name", "x", "y", "scale", "flip"],
            ["key", "file"],
            where,
        )
        key = obj["key"]
        if not isinstance(key, str) or not POSE_KEY_RE.fullmatch(key):
            fail(
                f"{where}.key: короткий ключ должен состоять из латинских букв, "
                f"цифр, «_» или «-» и начинаться с буквы или цифры "
                f"(до {MAX_POSE_KEY_LEN} символов)"
            )
        if key in used_keys:
            fail(f"{where}.key: ключ «{key}» уже используется")
        used_keys.add(key)

        if "name" in obj:
            name = _as_str(
                obj["name"],
                f"{where}.name",
                max_len=MAX_POSE_NAME_LEN,
                trimmed=True,
            )
        else:
            name = key

        x = _as_num(obj.get("x", 0), f"{where}.x", -50, 50)
        y = _as_num(obj.get("y", 0), f"{where}.y", -50, 50)
        scale = _as_num(obj.get("scale", 1), f"{where}.scale", 0.5, 2)
        flip = _as_bool(obj.get("flip", False), f"{where}.flip")

        file_path = _resolve_pose_file(obj["file"], recipe_dir, f"{where}.file")
        try:
            data = file_path.read_bytes()
        except OSError as error:
            fail(f"{where}.file: не удалось прочитать файл {obj['file']!r}: {error}")
        if not data:
            fail(f"{where}.file: файл позы пуст")
        if len(data) > LIMITS["file"]:
            fail(f"{where}.file: PNG больше 20 МБ")
        total_bytes += len(data)
        if total_bytes > LIMITS["total"]:
            fail("poses: суммарный размер изображений больше 64 МБ")
        validate_png(data, f"{where}.file ({obj['file']})")

        poses.append(
            _Pose(
                key=key,
                id=str(uuid.uuid4()),
                name=name,
                x=x,
                y=y,
                scale=scale,
                flip=flip,
                data=data,
            )
        )
    return poses


# ---------------------------------------------------------------------------
# Роли и правила поведения


def _parse_name(raw: Any) -> str:
    if not isinstance(raw, str):
        fail("name: имя питомца должно быть строкой")
    if raw != raw.strip():
        fail("name: уберите пробелы по краям имени")
    if not raw or len(raw) > MAX_NAME_LEN:
        fail(f"name: имя должно быть от 1 до {MAX_NAME_LEN} символов")
    if _has_control(raw):
        fail("name: имя не должно содержать управляющие символы")
    return raw


def _parse_main(raw_main: Any, poses: list[_Pose]) -> str:
    keys = {pose.key for pose in poses}
    if not isinstance(raw_main, str) or not raw_main:
        fail("main: укажите ключ основной позы")
    if raw_main not in keys:
        fail(f"main: поза с ключом «{raw_main}» не найдена")
    return raw_main


def _default_rule(role: str, frames: list[str], enabled: bool | None = None) -> dict[str, Any]:
    if enabled is None:
        enabled = bool(frames) and role != "annoyed"
    return {
        "enabled": bool(enabled),
        "frames": list(frames),
        "mode": "sequence" if len(frames) > 1 else "single",
        "motion": MOTION_PRESETS[role],
        "strength": 100,
        "speed": 100,
        "angle": SPEAKING_ANGLE if role == "speaking" else DEFAULT_ANGLE,
        "interval": 480,
        "duration": ROLE_DURATION.get(role, DEFAULT_DURATION),
        "cooldown": 60 if role == "startled" else 0,
        "repeats": 1,
        "pause": 0,
    }


def _build_rules(
    poses: list[_Pose], main_key: str, raw_roles: Any
) -> dict[str, dict[str, Any]]:
    pose_by_key = {pose.key: pose for pose in poses}
    explicit: dict[str, list[str]] = {}
    if raw_roles is not None:
        roles_obj = _as_record(raw_roles, "roles")
        for role, value in roles_obj.items():
            if role == "blink":
                fail(
                    "roles.blink: моргание не поддерживается; допустимые роли: "
                    + ", ".join(ROLE_ORDER)
                )
            if role not in ROLE_ORDER:
                fail(
                    f"roles.{role}: неизвестная роль; допустимые роли: "
                    + ", ".join(ROLE_ORDER)
                )
            where = f"roles.{role}"
            if isinstance(value, str):
                raw_keys = [value]
            elif isinstance(value, list):
                raw_keys = value
            else:
                fail(f"{where}: ожидается ключ позы или массив ключей поз")
            if len(raw_keys) > len(poses):
                fail(f"{where}: указано больше поз, чем есть в рецепте")
            seen: set[str] = set()
            frames: list[str] = []
            for item_index, key in enumerate(raw_keys):
                if not isinstance(key, str):
                    fail(f"{where}[{item_index}]: ожидается ключ позы")
                if key not in pose_by_key:
                    fail(
                        f"{where}[{item_index}]: поза с ключом «{key}» не найдена"
                    )
                if key in seen:
                    fail(f"{where}[{item_index}]: ключ «{key}» повторяется")
                seen.add(key)
                frames.append(key)
            explicit[role] = frames

    if "idle" in explicit and main_key not in explicit["idle"]:
        fail(f"roles.idle: должна содержать основную позу «{main_key}»")

    rules: dict[str, dict[str, Any]] = {}
    for role in ROLE_ORDER:
        if role in explicit:
            frame_keys = explicit[role]
            enabled = bool(frame_keys)
        elif role == "idle":
            frame_keys = [main_key]
            enabled = True
        elif role == "annoyed":
            frame_keys = []
            enabled = False
        else:
            frame_keys = [main_key]
            enabled = True
        frames = [pose_by_key[key].id for key in frame_keys]
        rules[role] = _default_rule(role, frames, enabled)
    return rules


def _build_config(
    poses: list[_Pose], main_key: str, rules: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    pose_by_key = {pose.key: pose for pose in poses}
    return {
        "version": 1,
        "poses": [pose.config_entry() for pose in poses],
        "main": pose_by_key[main_key].id,
        "rules": rules,
        "look": {
            "x": 0.5,
            "y": 0.5,
            "scale": 1,
            "flip": False,
            "opacity": 1,
            "heightPct": 15,
        },
        "key": {
            "color": "#06f5fc",
            "remove": True,
            "sensitivity": 50,
            "spill": 88,
            "softness": 0,
            "inset": 0,
        },
        "sleepMinutes": 2,
        "tapCount": 5,
        "tapWindow": 2,
    }


# ---------------------------------------------------------------------------
# Профиль фраз


def _stable_id(value: Any, where: str) -> str:
    if not isinstance(value, str) or not STABLE_ID_RE.fullmatch(value):
        fail(
            f"{where}: id должен состоять из латинских букв, цифр, «_» или «-» "
            "(до 64 символов) и начинаться с буквы или цифры"
        )
    return value


def _phrase_name(value: Any, where: str, max_len: int = 60) -> str:
    if not isinstance(value, str):
        fail(f"{where}: ожидается строка")
    if value != value.strip():
        fail(f"{where}: уберите пробелы по краям")
    if not value or len(value) > max_len:
        fail(f"{where}: длина должна быть от 1 до {max_len} символов")
    if _has_control(value):
        fail(f"{where}: строка содержит управляющие символы")
    return value


def _validate_phrase_template(value: Any, where: str) -> str:
    if not isinstance(value, str):
        fail(f"{where}: текст фразы должен быть строкой")
    if value != value.strip():
        fail(f"{where}: уберите пробелы по краям текста фразы")
    if not value:
        fail(f"{where}: текст фразы не может быть пустым")
    if len(value) > 280:
        fail(f"{where}: текст фразы длиннее 280 символов")
    if (
        PHRASE_ANGLE_RE.search(value)
        or PHRASE_CONTROL_RE.search(value)
        or PHRASE_LINK_RE.search(value)
    ):
        fail(f"{where}: текст фразы содержит запрещённые символы или ссылку")
    index = 0
    while index < len(value):
        char = value[index]
        if char == "}":
            fail(f"{where}: лишняя закрывающая скобка в тексте фразы")
        if char != "{":
            index += 1
            continue
        end = value.find("}", index + 1)
        if end < 0:
            fail(f"{where}: незакрытая фигурная скобка в тексте фразы")
        name = value[index + 1 : end]
        if name not in PHRASE_PLACEHOLDERS:
            fail(
                f"{where}: неизвестная переменная {{{name}}}; допустимые: "
                + ", ".join(sorted(PHRASE_PLACEHOLDERS))
            )
        index = end + 1
    return value


def _parse_variants(value: Any, where: str) -> list[str]:
    if isinstance(value, str):
        items = [value]
    elif isinstance(value, list):
        items = value
    else:
        fail(f"{where}: ожидается строка или массив строк")
    if len(items) < 1 or len(items) > 16:
        fail(f"{where}: нужно от 1 до 16 вариантов фразы")
    return [
        _validate_phrase_template(item, f"{where}[{index}]")
        for index, item in enumerate(items)
    ]


def _parse_sets(raw: Any) -> tuple[list[dict[str, Any]], set[str]]:
    if raw is None:
        return [], set()
    if not isinstance(raw, list):
        fail("phrases.sets: ожидается массив наборов")
    if len(raw) > 24:
        fail("phrases.sets: допустимо не больше 24 наборов")
    sets: list[dict[str, Any]] = []
    ids: set[str] = set()
    for index, item in enumerate(raw):
        where = f"phrases.sets[{index}]"
        obj = _as_record(item, where)
        _check_keys(obj, ["id", "name", "variants"], ["id", "name", "variants"], where)
        set_id = _stable_id(obj["id"], f"{where}.id")
        if set_id in ids:
            fail(f"{where}.id: id набора «{set_id}» повторяется")
        ids.add(set_id)
        sets.append(
            {
                "id": set_id,
                "name": _phrase_name(obj["name"], f"{where}.name"),
                "variants": _parse_variants(obj["variants"], f"{where}.variants"),
            }
        )
    return sets, ids


def _parse_frequency(
    raw: Any, raw_custom: Any
) -> tuple[str, dict[str, int] | None]:
    frequency: str
    custom: dict[str, int] | None = None
    if raw is None:
        frequency = "sometimes"
    elif isinstance(raw, str):
        if raw not in PHRASE_FREQUENCIES:
            fail(
                "phrases.frequency: допустимо rare, sometimes, often, custom "
                "или объект {pause, limit}"
            )
        frequency = raw
    elif isinstance(raw, dict):
        _check_keys(
            raw,
            ["pause", "limit"],
            ["pause", "limit"],
            "phrases.frequency",
        )
        custom = {
            "pause": _as_int(raw["pause"], "phrases.frequency.pause", 0, 600000),
            "limit": _as_int(raw["limit"], "phrases.frequency.limit", 1, 30),
        }
        frequency = "custom"
    else:
        fail(
            "phrases.frequency: допустимо rare, sometimes, often, custom "
            "или объект {pause, limit}"
        )

    if raw_custom is not None:
        if frequency != "custom":
            fail(
                "phrases.customFrequency: допустимо только при "
                'frequency = "custom" или объекте frequency'
            )
        if isinstance(raw, dict):
            fail(
                "phrases: не указывайте customFrequency вместе с объектом frequency"
            )
        obj = _as_record(raw_custom, "phrases.customFrequency")
        _check_keys(
            obj,
            ["pause", "limit"],
            ["pause", "limit"],
            "phrases.customFrequency",
        )
        custom = {
            "pause": _as_int(obj["pause"], "phrases.customFrequency.pause", 0, 600000),
            "limit": _as_int(obj["limit"], "phrases.customFrequency.limit", 1, 30),
        }
    if frequency == "custom" and custom is None:
        fail(
            "phrases.customFrequency: для frequency = \"custom\" нужны pause и limit"
        )
    return frequency, custom


def _parse_disabled_builtins(raw: Any) -> list[str] | None:
    if raw is None:
        return None
    if not isinstance(raw, list):
        fail("phrases.disabledBuiltinIds: ожидается массив id")
    if len(raw) > 64:
        fail("phrases.disabledBuiltinIds: допустимо не больше 64 id")
    result: list[str] = []
    seen: set[str] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, str) or item not in DEFAULT_RULE_IDS:
            fail(
                f"phrases.disabledBuiltinIds[{index}]: неизвестное стандартное "
                f"правило {item!r}"
            )
        if item in seen:
            fail(
                f"phrases.disabledBuiltinIds[{index}]: id «{item}» повторяется"
            )
        seen.add(item)
        result.append(item)
    return result or None


PHRASE_RULE_KEYS = [
    "id",
    "name",
    "enabled",
    "event",
    "action",
    "milestonePct",
    "minAmountCents",
    "maxAmountCents",
    "currency",
    "hours",
    "days",
    "sleep",
    "source",
    "text",
    "variants",
    "role",
    "pose",
    "setId",
    "priority",
    "chance",
    "pause",
    "dailyLimit",
]


def _build_phrase_rule(
    raw: Any,
    where: str,
    pose_by_key: dict[str, _Pose],
    set_ids: set[str],
) -> dict[str, Any]:
    obj = _as_record(raw, where)
    _check_keys(obj, PHRASE_RULE_KEYS, ["id", "event"], where)

    rule_id = _stable_id(obj["id"], f"{where}.id")
    if "name" in obj:
        name = _phrase_name(obj["name"], f"{where}.name")
    else:
        if len(rule_id) > 60:
            fail(
                f"{where}.name: укажите имя (id длиннее 60 символов не может "
                "использоваться как имя)"
            )
        name = rule_id

    enabled = _as_bool(obj["enabled"], f"{where}.enabled") if "enabled" in obj else True

    raw_event = obj["event"]
    if not isinstance(raw_event, str) or raw_event not in PHRASE_EVENTS:
        fail(
            f"{where}.event: поддерживаются события "
            + ", ".join(PHRASE_EVENTS)
            + f"; получено {raw_event!r}"
        )
    app_event, default_action = PHRASE_EVENTS[raw_event]

    milestone: int | None = None
    if "milestonePct" in obj:
        milestone = _as_int(obj["milestonePct"], f"{where}.milestonePct", 0, 100)
        if milestone not in (25, 50, 90, 100):
            fail(f"{where}.milestonePct: допустимо 25, 50, 90 или 100")
        if app_event != "pot":
            fail(f"{where}.milestonePct: допустимо только для события pot")

    if "action" in obj:
        action = obj["action"]
        if not isinstance(action, str) or action not in ACTION_EVENTS:
            fail(
                f"{where}.action: неизвестное действие; допустимые действия: "
                + ", ".join(ACTION_EVENTS)
            )
        if ACTION_EVENTS[action] != app_event:
            fail(
                f"{where}.action: действие «{action}» не относится к событию "
                f"«{app_event}»"
            )
    elif app_event == "pot" and milestone == 100:
        action = "pot_achieved"
    else:
        action = default_action

    if milestone == 100 and action != "pot_achieved":
        fail(
            f"{where}.action: для milestonePct = 100 нужно действие pot_achieved"
        )
    if milestone in (25, 50, 90) and action != "pot_deposit":
        fail(
            f"{where}.action: для milestonePct = {milestone} нужно действие "
            "pot_deposit"
        )

    conditions: dict[str, Any] = {"action": action}
    if "minAmountCents" in obj:
        conditions["minAmountCents"] = _as_int(
            obj["minAmountCents"],
            f"{where}.minAmountCents",
            0,
            MAX_SAFE_INTEGER,
        )
    if "maxAmountCents" in obj:
        conditions["maxAmountCents"] = _as_int(
            obj["maxAmountCents"],
            f"{where}.maxAmountCents",
            0,
            MAX_SAFE_INTEGER,
        )
    if (
        "minAmountCents" in conditions
        and "maxAmountCents" in conditions
        and conditions["maxAmountCents"] <= conditions["minAmountCents"]
    ):
        fail(f"{where}.maxAmountCents: должно быть больше minAmountCents")
    if "currency" in obj:
        currency = obj["currency"]
        if not isinstance(currency, str) or not CURRENCY_RE.fullmatch(currency):
            fail(
                f"{where}.currency: ожидается трёхбуквенный код ISO-4217 "
                "заглавными буквами"
            )
        conditions["currency"] = currency
    if "source" in obj:
        source = obj["source"]
        if source not in ("manual", "receipt", "qr", "recurring"):
            fail(
                f"{where}.source: допустимо manual, receipt, qr или recurring "
                "(импортированные записи не озвучиваются)"
            )
        conditions["source"] = source
    if "hours" in obj:
        hours = obj["hours"]
        if not isinstance(hours, list) or len(hours) != 2:
            fail(f"{where}.hours: ожидается массив [от, до] из двух часов")
        start = _as_int(hours[0], f"{where}.hours[0]", 0, 23)
        end = _as_int(hours[1], f"{where}.hours[1]", 0, 23)
        if start == end:
            fail(f"{where}.hours: начало и конец не могут совпадать")
        conditions["hours"] = [start, end]
    if "days" in obj:
        days = obj["days"]
        if not isinstance(days, list) or len(days) > 7:
            fail(f"{where}.days: ожидается массив дней недели без повторов")
        result_days: list[int] = []
        seen_days: set[int] = set()
        for day_index, item in enumerate(days):
            day = _as_int(item, f"{where}.days[{day_index}]", 0, 6)
            if day in seen_days:
                fail(f"{where}.days[{day_index}]: день {day} повторяется")
            seen_days.add(day)
            result_days.append(day)
        conditions["days"] = result_days
    if "sleep" in obj:
        conditions["sleep"] = _as_bool(obj["sleep"], f"{where}.sleep")
    if milestone is not None:
        conditions["milestonePct"] = milestone

    if "text" in obj and "variants" in obj:
        fail(f"{where}: укажите либо text, либо variants, не оба поля")
    variants: list[str] | None = None
    if "text" in obj:
        variants = _parse_variants(obj["text"], f"{where}.text")
    elif "variants" in obj:
        variants = _parse_variants(obj["variants"], f"{where}.variants")

    set_id: str | None = None
    if "setId" in obj:
        if variants is not None:
            fail(f"{where}: setId и text/variants взаимоисключающие")
        set_id = _stable_id(obj["setId"], f"{where}.setId")
        if set_id not in set_ids:
            fail(f"{where}.setId: набор «{set_id}» не найден в phrases.sets")

    if "role" in obj and "pose" in obj:
        fail(f"{where}: role и pose взаимоисключающие")
    role: str | None = None
    pose_id: str | None = None
    if "role" in obj:
        role_value = obj["role"]
        if not isinstance(role_value, str) or role_value not in ROLE_ORDER:
            fail(
                f"{where}.role: неизвестная роль {role_value!r}; допустимые роли: "
                + ", ".join(ROLE_ORDER)
            )
        role = role_value
    if "pose" in obj:
        pose_key = obj["pose"]
        if not isinstance(pose_key, str) or pose_key not in pose_by_key:
            fail(f"{where}.pose: поза с ключом {pose_key!r} не найдена")
        pose_id = pose_by_key[pose_key].id

    has_motion = role is not None or pose_id is not None
    has_words = variants is not None or set_id is not None
    if has_words and has_motion:
        kind = "both"
    elif has_words:
        kind = "text"
    elif has_motion:
        kind = "motion"
    else:
        fail(
            f"{where}: нужен текст (text/variants), setId или role/pose "
            "для движения"
        )
    response: dict[str, Any] = {"kind": kind}
    if role is not None:
        response["role"] = role
    if pose_id is not None:
        response["poseId"] = pose_id
    if set_id is not None:
        response["setId"] = set_id
    if variants is not None:
        response["variants"] = variants

    return {
        "id": rule_id,
        "name": name,
        "enabled": enabled,
        "event": app_event,
        "conditions": conditions,
        "response": response,
        "priority": _as_int(obj.get("priority", 0), f"{where}.priority", -1000, 1000),
        "chance": _as_int(obj.get("chance", 100), f"{where}.chance", 0, 100),
        "pause": _as_int(obj.get("pause", 0), f"{where}.pause", 0, 300000),
        "dailyLimit": _as_int(obj.get("dailyLimit", 0), f"{where}.dailyLimit", 0, 100),
    }


def _build_phrase_profile(
    raw: Any, pose_by_key: dict[str, _Pose]
) -> dict[str, Any]:
    obj = _as_record(raw, "phrases")
    _check_keys(
        obj,
        [
            "enabled",
            "frequency",
            "personality",
            "customFrequency",
            "sets",
            "rules",
            "disabledBuiltinIds",
        ],
        [],
        "phrases",
    )
    enabled = _as_bool(obj["enabled"], "phrases.enabled") if "enabled" in obj else True
    frequency, custom_frequency = _parse_frequency(
        obj.get("frequency"), obj.get("customFrequency")
    )
    personality = obj.get("personality", "curious")
    if not isinstance(personality, str) or personality not in PHRASE_PERSONALITIES:
        fail(
            "phrases.personality: допустимо "
            + ", ".join(sorted(PHRASE_PERSONALITIES))
        )
    sets, set_ids = _parse_sets(obj.get("sets"))
    raw_rules = obj.get("rules", [])
    if not isinstance(raw_rules, list):
        fail("phrases.rules: ожидается массив правил")
    if len(raw_rules) > 128:
        fail("phrases.rules: допустимо не больше 128 правил")
    rules: list[dict[str, Any]] = []
    rule_ids: set[str] = set()
    for index, raw_rule in enumerate(raw_rules):
        rule = _build_phrase_rule(
            raw_rule, f"phrases.rules[{index}]", pose_by_key, set_ids
        )
        if rule["id"] in rule_ids:
            fail(f"phrases.rules[{index}].id: id «{rule['id']}» повторяется")
        rule_ids.add(rule["id"])
        rules.append(rule)
    disabled = _parse_disabled_builtins(obj.get("disabledBuiltinIds"))

    profile: dict[str, Any] = {
        "version": 1,
        "enabled": enabled,
        "frequency": frequency,
        "personality": personality,
        "favoriteCategoryIds": [],
        "sets": sets,
        "rules": rules,
    }
    if disabled is not None:
        profile["disabledBuiltinIds"] = disabled
    if custom_frequency is not None:
        profile["customFrequency"] = custom_frequency
    return profile


# ---------------------------------------------------------------------------
# Оформление облачка


def _default_bubble_style() -> dict[str, Any]:
    return {
        "version": 1,
        "font": {"family": "sans", "sizePx": 14, "weight": 400, "lineHeight": 1.35},
        "maxWidthPx": 260,
        "padding": {"x": 12, "y": 8},
        "radiusPx": 10,
        "colors": {"text": "auto", "background": "auto", "outline": "auto"},
        "opacity": 1,
        "shape": "rounded",
        "tail": {"enabled": False, "side": "auto", "sizePx": 8},
        "appear": {"kind": "none", "durationMs": 0},
        "disappear": {"kind": "none", "durationMs": 0},
        "duration": {"minMs": 2500, "maxMs": 7000, "perCharMs": 20},
        "typing": {"enabled": False, "charsPerSecond": 24},
        "position": {"mode": "auto", "x": 0, "y": 0},
        "poses": {},
    }


BUBBLE_KEYS = [
    "font",
    "maxWidthPx",
    "padding",
    "radiusPx",
    "colors",
    "opacity",
    "shape",
    "tail",
    "appear",
    "disappear",
    "duration",
    "typing",
    "position",
    "poses",
]


def _bubble_position_fields(
    raw: Any, where: str, *, require_mode: bool, fill: bool
) -> dict[str, Any]:
    obj = _as_record(raw, where)
    required = ["mode"] if require_mode else []
    _check_keys(obj, ["mode", "x", "y"], required, where)
    result: dict[str, Any] = {}
    if "mode" in obj:
        mode = obj["mode"]
        if not isinstance(mode, str) or mode not in BUBBLE_POSITION_MODES:
            fail(
                f"{where}.mode: допустимо " + ", ".join(BUBBLE_POSITION_MODES)
            )
        if mode == "custom" and ("x" not in obj or "y" not in obj):
            fail(f'{where}: для mode = "custom" нужны x и y')
        result["mode"] = mode
    for field in ("x", "y"):
        if field in obj:
            result[field] = _as_num(obj[field], f"{where}.{field}", -200, 200)
    if fill:
        result.setdefault("mode", "auto")
        result.setdefault("x", 0)
        result.setdefault("y", 0)
    return result


def _bubble_color(value: Any, where: str) -> str:
    if value == "auto":
        return "auto"
    if isinstance(value, str) and HEX_COLOR_RE.fullmatch(value):
        return value.lower()
    fail(f'{where}: ожидается "auto" или цвет #rrggbb')


def _build_bubble_style(
    raw: Any, pose_by_key: dict[str, _Pose]
) -> dict[str, Any]:
    style = _default_bubble_style()
    where = "bubble"
    obj = _as_record(raw, where)
    _check_keys(obj, BUBBLE_KEYS, [], where)

    if "font" in obj:
        font = _as_record(obj["font"], f"{where}.font")
        _check_keys(
            font,
            ["family", "sizePx", "weight", "lineHeight"],
            [],
            f"{where}.font",
        )
        if "family" in font:
            family = font["family"]
            if not isinstance(family, str) or family not in BUBBLE_FONT_FAMILIES:
                fail(f"{where}.font.family: допустимо sans, display или mono")
            style["font"]["family"] = family
        if "sizePx" in font:
            style["font"]["sizePx"] = _as_int(
                font["sizePx"], f"{where}.font.sizePx", 10, 28
            )
        if "weight" in font:
            weight = _as_int(font["weight"], f"{where}.font.weight", 0, 1000)
            if weight not in BUBBLE_FONT_WEIGHTS:
                fail(f"{where}.font.weight: допустимо 400, 500, 600 или 700")
            style["font"]["weight"] = weight
        if "lineHeight" in font:
            style["font"]["lineHeight"] = _as_num(
                font["lineHeight"], f"{where}.font.lineHeight", 1, 2
            )

    if "maxWidthPx" in obj:
        style["maxWidthPx"] = _as_int(
            obj["maxWidthPx"], f"{where}.maxWidthPx", 80, 360
        )
    if "padding" in obj:
        padding = _as_record(obj["padding"], f"{where}.padding")
        _check_keys(padding, ["x", "y"], [], f"{where}.padding")
        for field in ("x", "y"):
            if field in padding:
                style["padding"][field] = _as_int(
                    padding[field], f"{where}.padding.{field}", 0, 24
                )
    if "radiusPx" in obj:
        style["radiusPx"] = _as_int(obj["radiusPx"], f"{where}.radiusPx", 0, 32)
    if "colors" in obj:
        colors = _as_record(obj["colors"], f"{where}.colors")
        _check_keys(colors, ["text", "background", "outline"], [], f"{where}.colors")
        for field in ("text", "background", "outline"):
            if field in colors:
                style["colors"][field] = _bubble_color(
                    colors[field], f"{where}.colors.{field}"
                )
    if "opacity" in obj:
        style["opacity"] = _as_num(obj["opacity"], f"{where}.opacity", 0.1, 1)
    if "shape" in obj:
        shape = obj["shape"]
        if not isinstance(shape, str) or shape not in BUBBLE_SHAPES:
            fail(f"{where}.shape: допустимо " + ", ".join(BUBBLE_SHAPES))
        style["shape"] = shape
    if "tail" in obj:
        tail = _as_record(obj["tail"], f"{where}.tail")
        _check_keys(tail, ["enabled", "side", "sizePx"], [], f"{where}.tail")
        if "enabled" in tail:
            style["tail"]["enabled"] = _as_bool(
                tail["enabled"], f"{where}.tail.enabled"
            )
        if "side" in tail:
            side = tail["side"]
            if not isinstance(side, str) or side not in BUBBLE_TAIL_SIDES:
                fail(
                    f"{where}.tail.side: допустимо "
                    + ", ".join(BUBBLE_TAIL_SIDES)
                )
            style["tail"]["side"] = side
        if "sizePx" in tail:
            style["tail"]["sizePx"] = _as_int(
                tail["sizePx"], f"{where}.tail.sizePx", 0, 16
            )
    for name in ("appear", "disappear"):
        if name in obj:
            animation = _as_record(obj[name], f"{where}.{name}")
            _check_keys(
                animation, ["kind", "durationMs"], [], f"{where}.{name}"
            )
            if "kind" in animation:
                kind = animation["kind"]
                if not isinstance(kind, str) or kind not in BUBBLE_ANIMATION_KINDS:
                    fail(
                        f"{where}.{name}.kind: допустимо "
                        + ", ".join(BUBBLE_ANIMATION_KINDS)
                    )
                style[name]["kind"] = kind
            if "durationMs" in animation:
                style[name]["durationMs"] = _as_int(
                    animation["durationMs"],
                    f"{where}.{name}.durationMs",
                    0,
                    2000,
                )
    if "duration" in obj:
        duration = _as_record(obj["duration"], f"{where}.duration")
        _check_keys(
            duration,
            ["minMs", "maxMs", "perCharMs"],
            [],
            f"{where}.duration",
        )
        if "minMs" in duration:
            style["duration"]["minMs"] = _as_int(
                duration["minMs"], f"{where}.duration.minMs", 500, 60000
            )
        if "maxMs" in duration:
            style["duration"]["maxMs"] = _as_int(
                duration["maxMs"], f"{where}.duration.maxMs", 500, 60000
            )
        if "perCharMs" in duration:
            style["duration"]["perCharMs"] = _as_int(
                duration["perCharMs"], f"{where}.duration.perCharMs", 0, 500
            )
        if style["duration"]["maxMs"] < style["duration"]["minMs"]:
            fail(f"{where}.duration: maxMs должен быть не меньше minMs")
    if "typing" in obj:
        typing = _as_record(obj["typing"], f"{where}.typing")
        _check_keys(
            typing, ["enabled", "charsPerSecond"], [], f"{where}.typing"
        )
        if "enabled" in typing:
            style["typing"]["enabled"] = _as_bool(
                typing["enabled"], f"{where}.typing.enabled"
            )
        if "charsPerSecond" in typing:
            style["typing"]["charsPerSecond"] = _as_int(
                typing["charsPerSecond"],
                f"{where}.typing.charsPerSecond",
                1,
                120,
            )
    if "position" in obj:
        style["position"].update(
            _bubble_position_fields(
                obj["position"], f"{where}.position", require_mode=False, fill=False
            )
        )
    if "poses" in obj:
        raw_poses = _as_record(obj["poses"], f"{where}.poses")
        if len(raw_poses) > 1000:
            fail(f"{where}.poses: допустимо не больше 1000 переопределений")
        overrides: dict[str, Any] = {}
        for key, value in raw_poses.items():
            if key not in pose_by_key:
                fail(f"{where}.poses.{key}: поза с ключом «{key}» не найдена")
            overrides[pose_by_key[key].id] = _bubble_position_fields(
                value, f"{where}.poses.{key}", require_mode=True, fill=True
            )
        style["poses"] = overrides
    return style


def _build_profile_extension(
    phrases_profile: dict[str, Any] | None,
    bubble_style: dict[str, Any] | None,
) -> dict[str, Any]:
    extension: dict[str, Any] = {
        "slots": {"categories": [], "groups": [], "tags": [], "titleWords": []}
    }
    if phrases_profile is not None:
        extension["phrases"] = phrases_profile
    if bubble_style is not None:
        extension["bubbleStyle"] = bubble_style
    return extension


# ---------------------------------------------------------------------------
# Манифест и ZIP


def _build_manifest(
    name: str,
    config: dict[str, Any],
    poses: list[_Pose],
    profile: dict[str, Any],
) -> dict[str, Any]:
    return {
        "format": MANIFEST_FORMAT,
        "version": MANIFEST_VERSION,
        "name": name,
        "config": config,
        "images": [pose.image_entry() for pose in poses],
        "profile": profile,
    }


def _write_zip_entry(archive: zipfile.ZipFile, name: str, data: bytes) -> None:
    info = zipfile.ZipInfo(filename=name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_STORED
    info.create_system = 0
    info.create_version = 20
    info.extract_version = 20
    info.flag_bits = 0
    info.external_attr = 0
    info.internal_attr = 0
    archive.writestr(info, data)


def _zip_archive(manifest: dict[str, Any], poses: list[_Pose]) -> bytes:
    manifest_bytes = json.dumps(
        manifest, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    if len(manifest_bytes) > LIMITS["manifest"]:
        fail("манифест архива больше 256 КБ")
    total_images = sum(len(pose.data) for pose in poses)
    if total_images + len(manifest_bytes) > LIMITS["total"]:
        fail("архив питомца больше 64 МБ")
    buffer = BytesIO()
    with zipfile.ZipFile(
        buffer, "w", compression=zipfile.ZIP_STORED, allowZip64=False
    ) as archive:
        _write_zip_entry(archive, "manifest.json", manifest_bytes)
        for pose in poses:
            _write_zip_entry(archive, pose.path, pose.data)
    data = buffer.getvalue()
    if len(data) > LIMITS["total"]:
        fail("архив питомца больше 64 МБ")
    return data


# ---------------------------------------------------------------------------
# Публичные функции и CLI


def build_bytes(recipe_path: str | Path) -> tuple[bytes, dict[str, Any]]:
    """Собирает .sdpack в памяти по файлу рецепта."""
    path = Path(recipe_path)
    raw = _load_json(path)
    root = _as_record(raw, "рецепт")
    _check_keys(
        root,
        ["name", "poses", "main", "roles", "phrases", "bubble"],
        ["name", "poses", "main"],
        "рецепт",
    )
    name = _parse_name(root["name"])
    poses = _build_poses(root["poses"], path.parent)
    pose_by_key = {pose.key: pose for pose in poses}
    main_key = _parse_main(root["main"], poses)

    raw_roles: Any = None
    if "roles" in root:
        if root["roles"] is None:
            fail("roles: ожидается объект с привязками ролей")
        raw_roles = root["roles"]
    rules = _build_rules(poses, main_key, raw_roles)
    config = _build_config(poses, main_key, rules)

    phrases_profile: dict[str, Any] | None = None
    if "phrases" in root:
        phrases_profile = _build_phrase_profile(root["phrases"], pose_by_key)

    bubble_style: dict[str, Any] | None = None
    if "bubble" in root:
        if root["bubble"] is None:
            fail("bubble: ожидается объект с настройками облачка")
        bubble_style = _build_bubble_style(root["bubble"], pose_by_key)

    profile = _build_profile_extension(phrases_profile, bubble_style)
    manifest = _build_manifest(name, config, poses, profile)
    data = _zip_archive(manifest, poses)
    return data, manifest


def build(recipe_path: str | Path, output_path: str | Path) -> BuildResult:
    """Собирает архив по рецепту и записывает его в output_path."""
    data, manifest = build_bytes(recipe_path)
    out = Path(output_path)
    if out.exists() and out.is_dir():
        fail(f"выходной путь указывает на папку: {out}")
    parent = out.parent
    if not parent.exists():
        fail(f"папка для выходного файла не существует: {parent}")
    if not parent.is_dir():
        fail(f"путь для выходного файла не является папкой: {parent}")
    temp_path = parent / f".{out.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
    try:
        temp_path.write_bytes(data)
        os.replace(temp_path, out)
    except OSError as error:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        fail(f"не удалось записать архив {out}: {error}")
    return BuildResult(
        output=out,
        manifest=manifest,
        size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )


USAGE = "Использование: python scripts/build.py recipe.json out.sdpack"


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 1 and args[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    if len(args) != 2:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        result = build(args[0], args[1])
    except BuildError as error:
        print(f"Ошибка: {error}", file=sys.stderr)
        return 1
    print(
        f"Готово: {result.name} — {result.pose_count} поз, "
        f"{result.size} байт, sha256 {result.sha256} -> {result.output}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
