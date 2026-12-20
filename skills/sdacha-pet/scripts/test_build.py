#!/usr/bin/env python3
"""Тесты автономного сборщика .sdpack v2 (skills/sdacha-pet/scripts/build.py).

Запуск:
    python skills/sdacha-pet/scripts/test_build.py
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
import zlib
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent


def _load_build_module():
    spec = importlib.util.spec_from_file_location(
        "sdacha_pet_build_under_test", SCRIPTS_DIR / "build.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("Не удалось загрузить build.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


build = _load_build_module()

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}


def png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def make_png(
    width: int = 2,
    height: int = 2,
    *,
    color_type: int = 6,
    bit_depth: int = 8,
    palette: bytes | None = None,
    trns: bytes | None = None,
    raw: bytes | None = None,
    interlace: int = 0,
    idat: bytes | None = None,
) -> bytes:
    channels = CHANNELS[color_type]
    if raw is None:
        rows = bytearray()
        for y in range(height):
            rows.append(0)
            for x in range(width):
                if color_type == 6:
                    rows.extend((200, 100, 50, 255 if (x + y) % 2 else 0))
                elif color_type == 2:
                    rows.extend((200, 100, 50))
                elif color_type == 0:
                    rows.append(128)
                elif color_type == 4:
                    rows.extend((128, 255 if (x + y) % 2 else 0))
                elif color_type == 3:
                    rows.append((x + y) % 2)
        raw = bytes(rows)
    ihdr = struct.pack(
        ">IIBBBBB", width, height, bit_depth, color_type, 0, 0, interlace
    )
    data = PNG_SIGNATURE + png_chunk(b"IHDR", ihdr)
    if palette is not None:
        data += png_chunk(b"PLTE", palette)
    if trns is not None:
        data += png_chunk(b"tRNS", trns)
    data += png_chunk(b"IDAT", idat if idat is not None else zlib.compress(raw))
    data += png_chunk(b"IEND", b"")
    # Защита от случайного несоответствия каналов в тестовых данных.
    assert channels in CHANNELS.values()
    return data


def make_palette_png_with_trns() -> bytes:
    # Палитра из двух цветов, второй полностью прозрачный (tRNS).
    return make_png(
        width=2,
        height=2,
        color_type=3,
        palette=bytes((255, 0, 0, 0, 255, 0)),
        trns=bytes((255, 0)),
    )


class BuildTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.dir = Path(self._temp.name)
        (self.dir / "poses").mkdir()
        for name in (
            "idle",
            "sleep",
            "wake",
            "scare",
            "tap",
            "happy",
            "talk1",
            "talk2",
        ):
            (self.dir / "poses" / f"{name}.png").write_bytes(make_png())

    def tearDown(self) -> None:
        self._temp.cleanup()

    def recipe(self) -> dict:
        return {
            "name": "Мурзик",
            "poses": [
                {"key": "idle", "file": "poses/idle.png", "name": "Спокойствие"},
                {"key": "sleep", "file": "poses/sleep.png", "name": "Сон"},
                {"key": "wake", "file": "poses/wake.png", "name": "Пробуждение"},
                {"key": "scare", "file": "poses/scare.png", "name": "Испуг"},
                {"key": "tap", "file": "poses/tap.png", "name": "Касание"},
                {"key": "happy", "file": "poses/happy.png", "name": "Радость"},
                {"key": "talk1", "file": "poses/talk1.png", "name": "Разговор 1"},
                {"key": "talk2", "file": "poses/talk2.png", "name": "Разговор 2"},
            ],
            "main": "idle",
            "roles": {
                "idle": ["idle"],
                "sleep": "sleep",
                "wake": ["wake"],
                "startled": ["scare"],
                "tap": ["tap"],
                "petting": ["happy"],
                "greeting": ["happy"],
                "curious": ["happy"],
                "speaking": ["talk1", "talk2"],
                "thinking": ["idle"],
                "hint": ["happy"],
                "point": ["tap"],
                "success": ["happy"],
                "warning": ["scare"],
                "error": ["scare"],
                "achievement": ["happy"],
                "annoyed": ["scare"],
                "custom": ["tap"],
            },
            "phrases": {
                "enabled": True,
                "frequency": "sometimes",
                "personality": "curious",
                "sets": [
                    {
                        "id": "greet-set",
                        "name": "Приветствие",
                        "variants": ["Привет, {user}!", "Снова привет!"],
                    }
                ],
                "rules": [
                    {
                        "id": "greeting",
                        "name": "Приветствие",
                        "event": "greeting",
                        "setId": "greet-set",
                        "role": "speaking",
                    },
                    {
                        "id": "tap",
                        "name": "Касание",
                        "event": "tap",
                        "text": "Мяу!",
                        "role": "tap",
                    },
                    {
                        "id": "petting",
                        "name": "Поглаживание",
                        "event": "petting",
                        "text": ["Мур-мур."],
                        "role": "petting",
                    },
                    {
                        "id": "purchase",
                        "name": "Покупка",
                        "event": "purchase",
                        "text": "Записала покупку: {category}.",
                        "role": "speaking",
                    },
                    {
                        "id": "income",
                        "name": "Доход",
                        "event": "income",
                        "text": "Доход записан.",
                    },
                    {
                        "id": "pot25",
                        "name": "Копилка 25%",
                        "event": "pot",
                        "milestonePct": 25,
                        "text": "Четверть пути!",
                    },
                    {
                        "id": "pot100",
                        "name": "Цель копилки",
                        "event": "pot",
                        "milestonePct": 100,
                        "text": "Цель достигнута!",
                        "role": "achievement",
                    },
                ],
            },
            "bubble": {
                "colors": {
                    "text": "#112233",
                    "background": "#AABBCC",
                    "outline": "auto",
                }
            },
        }

    def write_recipe(self, recipe: dict | str | bytes, name: str = "recipe.json") -> Path:
        path = self.dir / name
        if isinstance(recipe, bytes):
            path.write_bytes(recipe)
        elif isinstance(recipe, str):
            path.write_text(recipe, encoding="utf-8")
        else:
            path.write_text(json.dumps(recipe, ensure_ascii=False), encoding="utf-8")
        return path

    def expect_error(
        self,
        recipe: dict | str | bytes,
        needle: str,
        *,
        name: str = "recipe.json",
    ) -> None:
        path = self.write_recipe(recipe, name)
        with self.assertRaises(build.BuildError) as context:
            build.build_bytes(path)
        self.assertIn(needle, str(context.exception))

    def mutate(self, change) -> dict:
        recipe = copy.deepcopy(self.recipe())
        change(recipe)
        return recipe

    def build_full(self) -> tuple[Path, dict]:
        recipe_path = self.write_recipe(self.recipe())
        out = self.dir / "pet.sdpack"
        build.build(recipe_path, out)
        with zipfile.ZipFile(out) as archive:
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        return out, manifest

    # ------------------------------------------------------------------
    # Успешная сборка

    def test_full_recipe_builds_valid_v2_archive(self) -> None:
        recipe_path = self.write_recipe(self.recipe())
        out = self.dir / "pet.sdpack"
        result = build.build(recipe_path, out)

        self.assertEqual(result.output, out)
        self.assertEqual(result.name, "Мурзик")
        self.assertEqual(result.pose_count, 8)
        raw = out.read_bytes()
        self.assertEqual(result.size, len(raw))
        self.assertEqual(result.sha256, hashlib.sha256(raw).hexdigest())

        with zipfile.ZipFile(out) as archive:
            names = archive.namelist()
            self.assertIsNone(archive.testzip())
            self.assertEqual(names[0], "manifest.json")
            self.assertEqual(len(names), 1 + 8)
            for info in archive.infolist():
                self.assertEqual(info.compress_type, zipfile.ZIP_STORED)
            manifest_bytes = archive.read("manifest.json")
            self.assertLessEqual(len(manifest_bytes), 256 * 1024)
            manifest = json.loads(manifest_bytes.decode("utf-8"))
            files = {name: archive.read(name) for name in names[1:]}

        self.assertEqual(manifest["format"], "sdacha-pet")
        self.assertEqual(manifest["version"], 2)
        self.assertEqual(manifest["name"], "Мурзик")
        self.assertEqual(
            set(manifest),
            {"format", "version", "name", "config", "images", "profile"},
        )

        config = manifest["config"]
        self.assertEqual(
            set(config),
            {
                "version",
                "poses",
                "main",
                "rules",
                "look",
                "key",
                "sleepMinutes",
                "tapCount",
                "tapWindow",
            },
        )
        self.assertEqual(config["version"], 1)
        self.assertEqual(config["sleepMinutes"], 2)
        self.assertEqual(config["tapCount"], 5)
        self.assertEqual(config["tapWindow"], 2)
        self.assertEqual(config["look"]["heightPct"], 15)
        self.assertEqual(config["key"]["color"], "#06f5fc")
        self.assertNotIn("phrases", config)
        self.assertNotIn("bubbleStyle", config)

        poses = config["poses"]
        self.assertEqual(len(poses), 8)
        for pose in poses:
            self.assertEqual(
                set(pose), {"id", "name", "x", "y", "scale", "flip"}
            )
            self.assertNotIn("source", pose)
            self.assertNotIn("rect", pose)
            self.assertNotIn("key", pose)
        pose_ids = [pose["id"] for pose in poses]
        self.assertEqual(len(set(pose_ids)), 8)
        for pose_id in pose_ids:
            self.assertRegex(
                pose_id,
                r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
            )

        rules = config["rules"]
        self.assertEqual(
            set(rules),
            {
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
            },
        )
        rule_keys = {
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
        }
        for rule in rules.values():
            self.assertEqual(set(rule), rule_keys)
            for frame in rule["frames"]:
                self.assertIn(frame, pose_ids)

        main_id = config["main"]
        self.assertIn(main_id, pose_ids)
        self.assertTrue(rules["idle"]["enabled"])
        self.assertIn(main_id, rules["idle"]["frames"])

        speaking = rules["speaking"]
        self.assertTrue(speaking["enabled"])
        self.assertEqual(speaking["frames"], [pose_ids[6], pose_ids[7]])
        self.assertEqual(speaking["mode"], "sequence")
        self.assertEqual(speaking["motion"], "talk")
        self.assertEqual(speaking["duration"], 5000)
        self.assertEqual(speaking["angle"], 0.6)

        self.assertEqual(rules["sleep"]["motion"], "dream")
        self.assertTrue(rules["sleep"]["enabled"])
        self.assertEqual(rules["wake"]["duration"], 1500)
        self.assertEqual(rules["startled"]["duration"], 1200)
        self.assertEqual(rules["startled"]["cooldown"], 60)
        self.assertEqual(rules["tap"]["motion"], "jump")
        self.assertEqual(rules["petting"]["motion"], "joy")
        self.assertTrue(rules["annoyed"]["enabled"])
        self.assertEqual(rules["custom"]["frames"], [pose_ids[4]])

        images = manifest["images"]
        self.assertEqual(len(images), 8)
        image_ids = []
        for index, image in enumerate(images):
            self.assertEqual(
                set(image),
                {"path", "kind", "id", "sha256", "type", "size"},
            )
            self.assertEqual(image["kind"], "pose")
            self.assertEqual(image["type"], "image/png")
            self.assertEqual(image["path"], f"poses/{image['id']}.png")
            self.assertEqual(image["id"], pose_ids[index])
            self.assertRegex(image["sha256"], r"^[0-9a-f]{64}$")
            data = files[image["path"]]
            self.assertEqual(len(data), image["size"])
            self.assertEqual(hashlib.sha256(data).hexdigest(), image["sha256"])
            image_ids.append(image["id"])
        self.assertEqual(set(image_ids), set(pose_ids))

        profile = manifest["profile"]
        self.assertEqual(set(profile), {"slots", "phrases", "bubbleStyle"})
        self.assertEqual(
            profile["slots"],
            {"categories": [], "groups": [], "tags": [], "titleWords": []},
        )

        phrases = profile["phrases"]
        self.assertEqual(phrases["version"], 1)
        self.assertTrue(phrases["enabled"])
        self.assertEqual(phrases["frequency"], "sometimes")
        self.assertEqual(phrases["personality"], "curious")
        self.assertEqual(phrases["favoriteCategoryIds"], [])
        self.assertEqual(phrases["sets"][0]["id"], "greet-set")
        rules_by_id = {rule["id"]: rule for rule in phrases["rules"]}
        self.assertEqual(
            rules_by_id["greeting"]["response"],
            {"kind": "both", "role": "speaking", "setId": "greet-set"},
        )
        self.assertEqual(rules_by_id["greeting"]["conditions"], {"action": "greeting"})
        self.assertEqual(
            rules_by_id["tap"]["response"],
            {"kind": "both", "role": "tap", "variants": ["Мяу!"]},
        )
        self.assertEqual(
            rules_by_id["tap"]["conditions"], {"action": "gesture_tap"}
        )
        self.assertEqual(
            rules_by_id["petting"]["conditions"], {"action": "gesture_stroke"}
        )
        self.assertEqual(
            rules_by_id["purchase"]["conditions"], {"action": "purchase_add"}
        )
        self.assertEqual(rules_by_id["income"]["conditions"], {"action": "income_add"})
        self.assertEqual(rules_by_id["income"]["response"]["kind"], "text")
        self.assertEqual(
            rules_by_id["pot25"]["conditions"],
            {"action": "pot_deposit", "milestonePct": 25},
        )
        self.assertEqual(
            rules_by_id["pot100"]["conditions"],
            {"action": "pot_achieved", "milestonePct": 100},
        )
        self.assertEqual(
            rules_by_id["pot100"]["response"]["role"], "achievement"
        )

        bubble = profile["bubbleStyle"]
        self.assertEqual(bubble["version"], 1)
        self.assertEqual(
            bubble["colors"],
            {"text": "#112233", "background": "#aabbcc", "outline": "auto"},
        )
        self.assertEqual(bubble["shape"], "rounded")
        self.assertEqual(bubble["font"]["sizePx"], 14)
        self.assertEqual(bubble["duration"], {"minMs": 2500, "maxMs": 7000, "perCharMs": 20})
        self.assertEqual(bubble["position"], {"mode": "auto", "x": 0, "y": 0})
        self.assertEqual(bubble["poses"], {})

        # Пути исходных файлов и временной папки не попадают в архив.
        manifest_text = json.dumps(manifest, ensure_ascii=False)
        self.assertNotIn("poses/idle.png", manifest_text)
        self.assertNotIn(str(self.dir), manifest_text)
        for name in files:
            self.assertNotIn("source", name)
            self.assertRegex(name, r"^poses/[0-9a-f-]{36}\.png$")

    def test_minimal_recipe_gets_full_behavior_defaults(self) -> None:
        recipe = {
            "name": "Минимум",
            "poses": [{"key": "idle", "file": "poses/idle.png"}],
            "main": "idle",
        }
        path = self.write_recipe(recipe)
        _, manifest = build.build_bytes(path)
        self.assertEqual(manifest["version"], 2)
        self.assertEqual(
            manifest["profile"],
            {"slots": {"categories": [], "groups": [], "tags": [], "titleWords": []}},
        )
        rules = manifest["config"]["rules"]
        main_id = manifest["config"]["main"]
        self.assertTrue(rules["idle"]["enabled"])
        self.assertEqual(rules["idle"]["frames"], [main_id])
        self.assertFalse(rules["annoyed"]["enabled"])
        self.assertEqual(rules["annoyed"]["frames"], [])
        for role in (
            "curious",
            "sleep",
            "wake",
            "startled",
            "tap",
            "petting",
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
        ):
            self.assertTrue(rules[role]["enabled"], role)
            self.assertEqual(rules[role]["frames"], [main_id], role)
        self.assertEqual(rules["speaking"]["motion"], "talk")
        self.assertEqual(rules["speaking"]["duration"], 5000)
        self.assertEqual(rules["wake"]["duration"], 1500)
        self.assertEqual(rules["startled"]["cooldown"], 60)
        for pose in manifest["config"]["poses"]:
            self.assertEqual(
                set(pose), {"id", "name", "x", "y", "scale", "flip"}
            )
            self.assertEqual(pose["name"], "idle")

    def test_role_defaults_and_empty_binding(self) -> None:
        recipe = self.recipe()
        recipe["roles"] = {
            "idle": ["idle"],
            "speaking": ["talk1", "talk2"],
            "annoyed": [],
            "sleep": [],
            "custom": "happy",
        }
        path = self.write_recipe(recipe)
        _, manifest = build.build_bytes(path)
        rules = manifest["config"]["rules"]
        ids = {pose["id"]: pose["name"] for pose in manifest["config"]["poses"]}
        by_name = {name: pose_id for pose_id, name in ids.items()}
        self.assertEqual(rules["speaking"]["frames"], [by_name["Разговор 1"], by_name["Разговор 2"]])
        self.assertEqual(rules["speaking"]["mode"], "sequence")
        self.assertFalse(rules["annoyed"]["enabled"])
        self.assertEqual(rules["annoyed"]["frames"], [])
        self.assertFalse(rules["sleep"]["enabled"])
        self.assertEqual(rules["sleep"]["frames"], [])
        self.assertEqual(rules["custom"]["frames"], [by_name["Радость"]])
        # Не указанные явно роли получают основную позу и включены.
        self.assertTrue(rules["tap"]["enabled"])
        self.assertEqual(rules["tap"]["frames"], [by_name["Спокойствие"]])

    def test_pose_transforms_and_names(self) -> None:
        recipe = self.recipe()
        recipe["poses"][0].update({"x": -12.5, "y": 3, "scale": 1.25, "flip": True})
        maybe = self.write_recipe(recipe)
        _, manifest = build.build_bytes(maybe)
        pose = manifest["config"]["poses"][0]
        self.assertEqual(pose["x"], -12.5)
        self.assertEqual(pose["y"], 3)
        self.assertEqual(pose["scale"], 1.25)
        self.assertTrue(pose["flip"])

    def test_frequency_custom_variants(self) -> None:
        for raw_frequency, custom in (
            ("custom", {"pause": 12345, "limit": 7}),
            ({"pause": 12345, "limit": 7}, None),
        ):
            recipe = self.recipe()
            recipe["phrases"]["frequency"] = raw_frequency
            if custom is not None:
                recipe["phrases"]["customFrequency"] = custom
            path = self.write_recipe(recipe, "freq.json")
            _, manifest = build.build_bytes(path)
            phrases = manifest["profile"]["phrases"]
            self.assertEqual(phrases["frequency"], "custom")
            self.assertEqual(
                phrases["customFrequency"], {"pause": 12345, "limit": 7}
            )

    def test_bubble_full_overrides_and_pose_positions(self) -> None:
        recipe = self.recipe()
        recipe["bubble"] = {
            "font": {"family": "display", "sizePx": 16, "weight": 600, "lineHeight": 1.5},
            "maxWidthPx": 320,
            "padding": {"x": 10, "y": 6},
            "radiusPx": 16,
            "colors": {"text": "#FFFFFF", "background": "auto", "outline": "#000000"},
            "opacity": 0.75,
            "shape": "speech",
            "tail": {"enabled": True, "side": "bottom", "sizePx": 10},
            "appear": {"kind": "fade", "durationMs": 200},
            "disappear": {"kind": "scale", "durationMs": 150},
            "duration": {"minMs": 1000, "maxMs": 8000, "perCharMs": 30},
            "typing": {"enabled": True, "charsPerSecond": 40},
            "position": {"mode": "custom", "x": 25, "y": -50},
            "poses": {"idle": {"mode": "top"}},
        }
        path = self.write_recipe(recipe)
        _, manifest = build.build_bytes(path)
        style = manifest["profile"]["bubbleStyle"]
        self.assertEqual(style["font"], {"family": "display", "sizePx": 16, "weight": 600, "lineHeight": 1.5})
        self.assertEqual(style["colors"], {"text": "#ffffff", "background": "auto", "outline": "#000000"})
        self.assertEqual(style["tail"], {"enabled": True, "side": "bottom", "sizePx": 10})
        self.assertEqual(style["duration"], {"minMs": 1000, "maxMs": 8000, "perCharMs": 30})
        self.assertEqual(style["position"], {"mode": "custom", "x": 25, "y": -50})
        idle_id = manifest["config"]["poses"][0]["id"]
        self.assertEqual(style["poses"], {idle_id: {"mode": "top", "x": 0, "y": 0}})

    def test_disabled_builtin_ids_and_optional_fields(self) -> None:
        recipe = self.recipe()
        recipe["phrases"]["disabledBuiltinIds"] = [
            "default-greeting",
            "default-pot-milestone-25",
        ]
        recipe["phrases"]["rules"][0]["enabled"] = False
        recipe["phrases"]["rules"][1].update(
            {
                "priority": 5,
                "chance": 50,
                "pause": 1000,
                "dailyLimit": 3,
                "minAmountCents": 100,
                "maxAmountCents": 500,
                "currency": "RUB",
                "source": "manual",
                "hours": [9, 18],
                "days": [1, 2, 3],
                "sleep": False,
            }
        )
        path = self.write_recipe(recipe)
        _, manifest = build.build_bytes(path)
        rule = manifest["profile"]["phrases"]["rules"][1]
        self.assertEqual(
            manifest["profile"]["phrases"]["disabledBuiltinIds"],
            ["default-greeting", "default-pot-milestone-25"],
        )
        self.assertEqual(
            rule["conditions"],
            {
                "action": "gesture_tap",
                "minAmountCents": 100,
                "maxAmountCents": 500,
                "currency": "RUB",
                "source": "manual",
                "hours": [9, 18],
                "days": [1, 2, 3],
                "sleep": False,
            },
        )
        self.assertEqual(rule["priority"], 5)
        self.assertEqual(rule["chance"], 50)
        self.assertEqual(rule["pause"], 1000)
        self.assertEqual(rule["dailyLimit"], 3)
        self.assertFalse(manifest["profile"]["phrases"]["rules"][0]["enabled"])

    def test_palette_png_with_trns_is_transparent(self) -> None:
        (self.dir / "poses" / "idle.png").write_bytes(make_palette_png_with_trns())
        recipe = {
            "name": "Палитра",
            "poses": [{"key": "idle", "file": "poses/idle.png"}],
            "main": "idle",
        }
        _, manifest = build.build_bytes(self.write_recipe(recipe))
        self.assertEqual(manifest["config"]["poses"][0]["name"], "idle")

    def test_format_md_example_recipe_builds(self) -> None:
        doc = (SCRIPTS_DIR.parent / "references" / "format.md").read_text(
            encoding="utf-8"
        )
        marker = "## Копируемый пример рецепта"
        self.assertIn(marker, doc)
        section = doc.split(marker, 1)[1]
        start = section.index("```json") + len("```json")
        end = section.index("```", start)
        recipe_text = section[start:end].strip()
        path = self.write_recipe(recipe_text, "doc-example.json")
        data, manifest = build.build_bytes(path)
        self.assertTrue(data)
        self.assertEqual(manifest["name"], "Мурзик")
        self.assertEqual(len(manifest["images"]), 8)
        rules = {rule["id"]: rule for rule in manifest["profile"]["phrases"]["rules"]}
        self.assertEqual(set(rules), {"greeting", "tap", "petting", "purchase", "income", "pot25", "pot100"})
        self.assertEqual(rules["pot100"]["conditions"]["milestonePct"], 100)
        self.assertIn("phrases", manifest["profile"])
        self.assertIn("bubbleStyle", manifest["profile"])
        self.assertEqual(
            manifest["profile"]["bubbleStyle"]["colors"]["background"], "#fff7d6"
        )

    def test_phrase_motion_only_and_pose_response(self) -> None:
        recipe = self.recipe()
        recipe["phrases"]["rules"] = [
            {
                "id": "motion-rule",
                "event": "tap",
                "pose": "happy",
                "action": "gesture_tap",
            },
            {
                "id": "pot-achieved",
                "event": "pot",
                "action": "pot_achieved",
                "text": "Готово!",
            },
            {
                "id": "tap-default-name",
                "event": "greeting",
                "variants": ["Привет!"],
            },
        ]
        path = self.write_recipe(recipe)
        _, manifest = build.build_bytes(path)
        rules = {rule["id"]: rule for rule in manifest["profile"]["phrases"]["rules"]}
        happy_id = next(
            pose["id"]
            for pose in manifest["config"]["poses"]
            if pose["name"] == "Радость"
        )
        self.assertEqual(rules["motion-rule"]["response"], {"kind": "motion", "poseId": happy_id})
        self.assertEqual(rules["pot-achieved"]["conditions"], {"action": "pot_achieved"})
        self.assertEqual(rules["tap-default-name"]["name"], "tap-default-name")
        self.assertEqual(
            rules["tap-default-name"]["conditions"], {"action": "greeting"}
        )

    # ------------------------------------------------------------------
    # Ошибки рецепта и входных файлов

    def test_recipe_errors(self) -> None:
        cases = [
            ("not json", "некорректный JSON", "{"),
            ("неизвестное поле", "неизвестное поле", self.mutate(lambda r: r.update({"extra": 1}))),
            ("без main", "обязательное поле «main»", {k: v for k, v in self.recipe().items() if k != "main"}),
            ("name пустое", "имя должно быть", self.mutate(lambda r: r.update({"name": ""}))),
            ("name пробелы", "пробелы по краям", self.mutate(lambda r: r.update({"name": " Мурзик"}))),
            ("name длинное", "имя должно быть", self.mutate(lambda r: r.update({"name": "я" * 65}))),
            ("name control", "управляющие", self.mutate(lambda r: r.update({"name": "Му\nрзик"}))),
            ("poses не массив", "ожидается массив поз", self.mutate(lambda r: r.update({"poses": {}}))),
            ("poses пусто", "минимум 1", self.mutate(lambda r: r.update({"poses": []}))),
            ("poses много", "не больше 36", self.mutate(lambda r: r.update({"poses": [{"key": f"p{i}", "file": "poses/idle.png"} for i in range(37)]}))),
            ("main неизвестен", "не найдена", self.mutate(lambda r: r.update({"main": "nope"}))),
        ]
        for label, needle, recipe in cases:
            with self.subTest(label=label):
                self.expect_error(recipe, needle, name="bad.json")

    def test_duplicate_json_key_is_rejected(self) -> None:
        raw = '{"name":"A","name":"B","poses":[{"key":"idle","file":"poses/idle.png"}],"main":"idle"}'
        self.expect_error(raw, "указан повторно")

    def test_duplicate_pose_key(self) -> None:
        recipe = self.recipe()
        recipe["poses"][1]["key"] = "idle"
        self.expect_error(recipe, "уже используется")

    def test_invalid_pose_key(self) -> None:
        recipe = self.recipe()
        recipe["poses"][0]["key"] = "bad key"
        self.expect_error(recipe, "короткий ключ")

    def test_pose_path_errors(self) -> None:
        absolute = str((self.dir / "poses" / "idle.png").resolve())
        cases = [
            ("absolute", "относительным", absolute),
            ("drive", "относительным", "C:/poses/idle.png"),
            ("parent", "«..»", "poses/../poses/idle.png"),
            ("slash", "пустые сегменты", "poses//idle.png"),
            ("missing", "не найден", "poses/missing.png"),
            ("extension", ".png", "poses/idle.jpg"),
            ("control", "недопустимые символы", "poses/a\n.png"),
        ]
        for label, needle, value in cases:
            with self.subTest(label=label):
                recipe = self.recipe()
                recipe["poses"][0]["file"] = value
                self.expect_error(recipe, needle, name="path.json")

    def test_pose_numeric_errors(self) -> None:
        for field, value, needle in (
            ("x", 51, "вне диапазона"),
            ("y", -51, "вне диапазона"),
            ("scale", 0.4, "вне диапазона"),
            ("scale", 2.1, "вне диапазона"),
            ("flip", "yes", "true или false"),
            ("x", True, "ожидается число"),
            ("x", "1", "ожидается число"),
        ):
            with self.subTest(field=field, value=value):
                recipe = self.recipe()
                recipe["poses"][0][field] = value
                self.expect_error(recipe, needle, name="num.json")

    def test_png_validation_errors(self) -> None:
        opaque = make_png(color_type=2)
        bad_crc = bytearray(make_png())
        bad_crc[20] ^= 0xFF
        truncated = make_png()[:-6]
        bad_zlib = make_png(idat=b"not zlib")
        bad_filter = make_png(raw=b"\x09" + bytes(8) + b"\x09" + bytes(8))
        wrong_size = make_png(width=2, height=2, raw=b"\x00" + bytes(4))
        cases = [
            ("opaque", opaque, "прозрачным"),
            ("crc", bytes(bad_crc), "контрольная сумма"),
            ("truncated", truncated, "обрезан"),
            ("zlib", bad_zlib, "распаковать"),
            ("filter", bad_filter, "фильтр"),
            ("size", wrong_size, "повреждённые данные"),
            ("signature", b"not a png at all", "не является PNG"),
        ]
        for label, data, needle in cases:
            with self.subTest(label=label):
                (self.dir / "poses" / "bad.png").write_bytes(data)
                recipe = {
                    "name": "Плохой PNG",
                    "poses": [{"key": "idle", "file": "poses/bad.png"}],
                    "main": "idle",
                }
                self.expect_error(recipe, needle, name="png.json")

    def test_role_errors(self) -> None:
        cases = [
            ("blink", lambda r: r["roles"].update({"blink": ["idle"]}), "моргание не поддерживается"),
            ("unknown", lambda r: r["roles"].update({"dance": ["idle"]}), "неизвестная роль"),
            ("missing pose", lambda r: r["roles"].update({"tap": ["nope"]}), "не найдена"),
            ("duplicate", lambda r: r["roles"].update({"tap": ["idle", "idle"]}), "повторяется"),
            ("idle main", lambda r: r["roles"].update({"idle": ["sleep"]}), "основную позу"),
            ("idle empty", lambda r: r["roles"].update({"idle": []}), "основную позу"),
            ("wrong type", lambda r: r["roles"].update({"tap": 5}), "ожидается ключ позы"),
            ("roles null", lambda r: r.update({"roles": None}), "ожидается объект"),
        ]
        for label, change, needle in cases:
            with self.subTest(label=label):
                self.expect_error(self.mutate(change), needle, name="role.json")

    def test_phrase_errors(self) -> None:
        cases = [
            ("unknown event", lambda r: r["phrases"]["rules"][0].update({"event": "sleep"}), "поддерживаются события"),
            ("bad text angle", lambda r: r["phrases"]["rules"][1].update({"text": "<b>Мяу</b>"}), "запрещённые символы"),
            ("bad text link", lambda r: r["phrases"]["rules"][1].update({"text": "javascript:alert(1)"}), "запрещённые символы"),
            ("unknown var", lambda r: r["phrases"]["rules"][1].update({"text": "Привет {mood}"}), "неизвестная переменная"),
            ("stray brace", lambda r: r["phrases"]["rules"][1].update({"text": "Привет }"}), "закрывающая скобка"),
            ("open brace", lambda r: r["phrases"]["rules"][1].update({"text": "Привет {user"}), "незакрытая"),
            ("empty text", lambda r: r["phrases"]["rules"][1].update({"text": ""}), "не может быть пустым"),
            ("spaces text", lambda r: r["phrases"]["rules"][1].update({"text": " Мяу!"}), "пробелы по краям"),
            ("text+variants", lambda r: r["phrases"]["rules"][1].update({"variants": ["Ай"]}), "либо text, либо variants"),
            ("too many variants", lambda r: r["phrases"]["rules"][1].update({"text": [f"фраза {i}" for i in range(17)]}), "от 1 до 16"),
            ("empty variants", lambda r: r["phrases"]["rules"][1].update({"text": []}), "от 1 до 16"),
            ("unknown set", lambda r: r["phrases"]["rules"][0].update({"setId": "nope"}), "не найден в phrases.sets"),
            ("set and text", lambda r: r["phrases"]["rules"][0].update({"text": "Привет"}), "взаимоисключающие"),
            ("no response", lambda r: (r["phrases"]["rules"][1].pop("text"), r["phrases"]["rules"][1].pop("role")), "нужен текст"),
            ("role+pose", lambda r: r["phrases"]["rules"][1].update({"pose": "happy"}), "взаимоисключающие"),
            ("unknown role", lambda r: r["phrases"]["rules"][1].update({"role": "blink"}), "неизвестная роль"),
            ("unknown pose", lambda r: r["phrases"]["rules"][4].update({"pose": "nope"}), "не найдена"),
            ("milestone value", lambda r: r["phrases"]["rules"][5].update({"milestonePct": 30}), "25, 50, 90 или 100"),
            ("milestone event", lambda r: r["phrases"]["rules"][3].update({"milestonePct": 25}), "только для события pot"),
            ("milestone action 100", lambda r: r["phrases"]["rules"][6].update({"action": "pot_deposit"}), "pot_achieved"),
            ("milestone action 25", lambda r: r["phrases"]["rules"][5].update({"action": "pot_achieved"}), "pot_deposit"),
            ("action event", lambda r: r["phrases"]["rules"][5].update({"action": "income_add"}), "не относится к событию"),
            ("bad action", lambda r: r["phrases"]["rules"][5].update({"action": "dance"}), "неизвестное действие"),
            ("amount order", lambda r: r["phrases"]["rules"][1].update({"minAmountCents": 500, "maxAmountCents": 500}), "больше minAmountCents"),
            ("amount negative", lambda r: r["phrases"]["rules"][1].update({"minAmountCents": -1}), "вне диапазона"),
            ("currency", lambda r: r["phrases"]["rules"][1].update({"currency": "rub"}), "ISO-4217"),
            ("hours", lambda r: r["phrases"]["rules"][1].update({"hours": [5, 5]}), "совпадать"),
            ("hours range", lambda r: r["phrases"]["rules"][1].update({"hours": [0, 24]}), "вне диапазона"),
            ("hours shape", lambda r: r["phrases"]["rules"][1].update({"hours": [1]}), "массив [от, до]"),
            ("days dup", lambda r: r["phrases"]["rules"][1].update({"days": [1, 1]}), "повторяется"),
            ("days range", lambda r: r["phrases"]["rules"][1].update({"days": [7]}), "вне диапазона"),
            ("source import", lambda r: r["phrases"]["rules"][1].update({"source": "import"}), "manual"),
            ("friend condition", lambda r: r["phrases"]["rules"][1].update({"categoryIds": ["x"]}), "неизвестное поле"),
            ("rule id", lambda r: r["phrases"]["rules"][1].update({"id": "bad id"}), "id должен"),
            ("rule priority", lambda r: r["phrases"]["rules"][1].update({"priority": 1001}), "вне диапазона"),
            ("rule chance", lambda r: r["phrases"]["rules"][1].update({"chance": 101}), "вне диапазона"),
            ("rule pause", lambda r: r["phrases"]["rules"][1].update({"pause": 300001}), "вне диапазона"),
            ("rule dailyLimit", lambda r: r["phrases"]["rules"][1].update({"dailyLimit": 101}), "вне диапазона"),
            ("duplicate rule", lambda r: r["phrases"]["rules"][1].update({"id": "greeting"}), "повторяется"),
            ("bad frequency", lambda r: r["phrases"].update({"frequency": "always"}), "допустимо rare"),
            ("custom missing", lambda r: r["phrases"].update({"frequency": "custom"}), "нужны pause и limit"),
            ("custom with rare", lambda r: r["phrases"].update({"frequency": "rare", "customFrequency": {"pause": 1, "limit": 1}}), "только при"),
            ("custom ranges", lambda r: r["phrases"].update({"frequency": {"pause": 600001, "limit": 30}}), "вне диапазона"),
            ("custom limit", lambda r: r["phrases"].update({"frequency": {"pause": 0, "limit": 0}}), "вне диапазона"),
            ("personality", lambda r: r["phrases"].update({"personality": "grumpy"}), "personality"),
            ("disabled builtin", lambda r: r["phrases"].update({"disabledBuiltinIds": ["default-nope"]}), "неизвестное стандартное"),
            ("disabled dup", lambda r: r["phrases"].update({"disabledBuiltinIds": ["default-tap", "default-tap"]}), "повторяется"),
            ("set dup", lambda r: r["phrases"]["sets"].append({"id": "greet-set", "name": "Ещё", "variants": ["А"]}), "повторяется"),
            ("set name", lambda r: r["phrases"]["sets"][0].update({"name": ""}), "длина должна"),
            ("rule name spaces", lambda r: r["phrases"]["rules"][1].update({"name": " Касание"}), "пробелы по краям"),
            ("phrases null", lambda r: r.update({"phrases": None}), "ожидается объект"),
            ("unknown phrase field", lambda r: r["phrases"].update({"extra": 1}), "неизвестное поле"),
        ]
        for label, change, needle in cases:
            with self.subTest(label=label):
                self.expect_error(self.mutate(change), needle, name="phrases.json")

    def test_bubble_errors(self) -> None:
        cases = [
            ("null", lambda r: r.update({"bubble": None}), "ожидается объект"),
            ("unknown key", lambda r: r["bubble"].update({"shadow": True}), "неизвестное поле"),
            ("bad color", lambda r: r["bubble"]["colors"].update({"text": "#12345"}), "auto"),
            ("bad color word", lambda r: r["bubble"]["colors"].update({"text": "red"}), "auto"),
            ("color key", lambda r: r["bubble"]["colors"].update({"border": "auto"}), "неизвестное поле"),
            ("font family", lambda r: r["bubble"].update({"font": {"family": "serif"}}), "sans"),
            ("font size", lambda r: r["bubble"].update({"font": {"sizePx": 9}}), "вне диапазона"),
            ("font weight", lambda r: r["bubble"].update({"font": {"weight": 300}}), "400"),
            ("line height", lambda r: r["bubble"].update({"font": {"lineHeight": 2.5}}), "вне диапазона"),
            ("width", lambda r: r["bubble"].update({"maxWidthPx": 70}), "вне диапазона"),
            ("padding", lambda r: r["bubble"].update({"padding": {"x": 25}}), "вне диапазона"),
            ("radius", lambda r: r["bubble"].update({"radiusPx": 33}), "вне диапазона"),
            ("opacity", lambda r: r["bubble"].update({"opacity": 0.05}), "вне диапазона"),
            ("shape", lambda r: r["bubble"].update({"shape": "circle"}), "rounded"),
            ("tail side", lambda r: r["bubble"].update({"tail": {"side": "center"}}), "auto"),
            ("tail size", lambda r: r["bubble"].update({"tail": {"sizePx": 17}}), "вне диапазона"),
            ("animation", lambda r: r["bubble"].update({"appear": {"kind": "spin"}}), "none"),
            ("animation ms", lambda r: r["bubble"].update({"appear": {"durationMs": 2001}}), "вне диапазона"),
            ("duration order", lambda r: r["bubble"].update({"duration": {"minMs": 8000, "maxMs": 7000}}), "не меньше minMs"),
            ("duration per char", lambda r: r["bubble"].update({"duration": {"perCharMs": 501}}), "вне диапазона"),
            ("typing rate", lambda r: r["bubble"].update({"typing": {"charsPerSecond": 0}}), "вне диапазона"),
            ("position mode", lambda r: r["bubble"].update({"position": {"mode": "middle"}}), "auto"),
            ("position custom", lambda r: r["bubble"].update({"position": {"mode": "custom"}}), "нужны x и y"),
            ("position offset", lambda r: r["bubble"].update({"position": {"x": 201}}), "вне диапазона"),
            ("pose override unknown", lambda r: r["bubble"].update({"poses": {"nope": {"mode": "top"}}}), "не найдена"),
            ("pose override mode", lambda r: r["bubble"].update({"poses": {"idle": {"x": 1}}}), "обязательное поле «mode»"),
        ]
        for label, change, needle in cases:
            with self.subTest(label=label):
                self.expect_error(self.mutate(change), needle, name="bubble.json")

    def test_recipe_file_errors(self) -> None:
        with self.assertRaises(build.BuildError) as context:
            build.build_bytes(self.dir / "missing.json")
        self.assertIn("не найден", str(context.exception))
        with self.assertRaises(build.BuildError) as context:
            build.build_bytes(self.dir)
        self.assertIn("папку", str(context.exception))
        bad = self.dir / "bad-utf8.json"
        bad.write_bytes(b'{"name":"\xff"}')
        with self.assertRaises(build.BuildError) as context:
            build.build_bytes(bad)
        self.assertIn("UTF-8", str(context.exception))
        nan = self.dir / "nan.json"
        nan.write_text(
            '{"name":"A","poses":[{"key":"idle","file":"poses/idle.png","x":NaN}],"main":"idle"}',
            encoding="utf-8",
        )
        with self.assertRaises(build.BuildError) as context:
            build.build_bytes(nan)
        self.assertIn("недопустимое число", str(context.exception))
        huge = self.dir / "huge.json"
        huge.write_text(
            '{"name":"A","poses":[{"key":"idle","file":"poses/idle.png","x":1e999}],"main":"idle"}',
            encoding="utf-8",
        )
        with self.assertRaises(build.BuildError) as context:
            build.build_bytes(huge)
        self.assertIn("недопустимое число", str(context.exception))
        big_int = self.dir / "big-int.json"
        big_int.write_text(
            '{"name":"A","poses":[{"key":"idle","file":"poses/idle.png","x":1' + "0" * 400 + '}],"main":"idle"}',
            encoding="utf-8",
        )
        with self.assertRaises(build.BuildError) as context:
            build.build_bytes(big_int)
        self.assertIn("вне диапазона", str(context.exception))

    def test_output_path_errors(self) -> None:
        recipe_path = self.write_recipe(self.recipe())
        with self.assertRaises(build.BuildError) as context:
            build.build(recipe_path, self.dir / "no-such-dir" / "pet.sdpack")
        self.assertIn("не существует", str(context.exception))
        with self.assertRaises(build.BuildError) as context:
            build.build(recipe_path, self.dir)
        self.assertIn("указывает на папку", str(context.exception))

    # ------------------------------------------------------------------
    # CLI

    def test_cli_success_and_errors(self) -> None:
        recipe_path = self.write_recipe(self.recipe(), "cli-recipe.json")
        out = self.dir / "cli.sdpack"
        completed = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "build.py"), str(recipe_path), str(out)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertTrue(out.is_file())
        self.assertIn("Готово", completed.stdout)
        self.assertIn("Мурзик", completed.stdout)
        self.assertIn("8 поз", completed.stdout)

        help_run = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "build.py"), "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(help_run.returncode, 0)
        self.assertIn("recipe.json", help_run.stdout)

        usage_run = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "build.py")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(usage_run.returncode, 2)
        self.assertIn("Использование", usage_run.stderr)

        bad_recipe = self.write_recipe(
            {"name": "A", "poses": [], "main": "idle"}, "bad-cli.json"
        )
        bad_out = self.dir / "never.sdpack"
        error_run = subprocess.run(
            [sys.executable, str(SCRIPTS_DIR / "build.py"), str(bad_recipe), str(bad_out)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(error_run.returncode, 1)
        self.assertIn("Ошибка", error_run.stderr)
        self.assertFalse(bad_out.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
