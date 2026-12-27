from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


ACTION_KEY = "key"
ACTION_MOUSE = "mouse"

MOUSE_BUTTON_LABELS = {
    "left": "鼠标左键单击",
    "right": "鼠标右键单击",
    "middle": "鼠标中键单击",
    "double_left": "鼠标左键双击",
}

INPUT_MODE_BACKGROUND = "background"
INPUT_MODE_FOREGROUND = "foreground"
INPUT_MODE_HYBRID = "hybrid"

INPUT_MODE_LABELS = {
    INPUT_MODE_BACKGROUND: "后台静默模式（不抢焦点，仅限支持后台的窗口）",
    INPUT_MODE_FOREGROUND: "自动前置+硬件模拟（推荐游戏，切走自动切回）",
    INPUT_MODE_HYBRID: "混合模式（键盘后台静默 + 鼠标前置硬件点击）",
}


def _new_id() -> str:
    return uuid.uuid4().hex[:10]


@dataclass
class ActionStep:
    id: str = field(default_factory=_new_id)
    action_type: str = ACTION_KEY  # "key" | "mouse"
    # Keyboard fields
    key: str = "A"
    modifiers: list[str] = field(default_factory=list)
    # Mouse fields
    button: str = "left"  # "left" | "right" | "middle" | "double_left"
    x: int = 0
    y: int = 0
    screen_x: int = 0
    screen_y: int = 0
    coord_mode: str = "window"  # "window" | "screen"
    # Timing & metadata
    hold_ms: int = 40
    delay_after_ms: int = 500
    note: str = ""

    def display_type(self) -> str:
        if self.action_type == ACTION_KEY:
            return "键盘按键"
        return MOUSE_BUTTON_LABELS.get(self.button, "鼠标点击")

    def display_detail(self) -> str:
        if self.action_type == ACTION_KEY:
            parts = list(self.modifiers) + [self.key]
            return " + ".join(parts)
        mode_tag = "窗口相对" if self.coord_mode == "window" else "屏幕绝对"
        return f"({self.x}, {self.y}) [{mode_tag}]"

    def clone(self) -> ActionStep:
        cloned = copy.deepcopy(self)
        cloned.id = _new_id()
        return cloned

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ActionStep:
        return cls(
            id=str(data.get("id") or _new_id()),
            action_type=str(data.get("action_type", ACTION_KEY)),
            key=str(data.get("key", "A")),
            modifiers=list(data.get("modifiers", [])),
            button=str(data.get("button", "left")),
            x=int(data.get("x", 0)),
            y=int(data.get("y", 0)),
            screen_x=int(data.get("screen_x", data.get("x", 0))),
            screen_y=int(data.get("screen_y", data.get("y", 0))),
            coord_mode=str(data.get("coord_mode", "window")),
            hold_ms=max(10, int(data.get("hold_ms", 40))),
            delay_after_ms=max(0, int(data.get("delay_after_ms", 500))),
            note=str(data.get("note", "")),
        )


@dataclass
class MacroProfile:
    id: str = field(default_factory=_new_id)
    name: str = "新方案"
    steps: list[ActionStep] = field(default_factory=list)
    loop_count: int = 1  # 0 means infinite
    input_mode: str = INPUT_MODE_BACKGROUND
    target_window_title: str = ""
    target_process_name: str = ""

    def set_all_delays(self, delay_ms: int) -> None:
        safe_delay = max(0, int(delay_ms))
        for step in self.steps:
            step.delay_after_ms = safe_delay

    def clone(self, new_name: str | None = None) -> MacroProfile:
        cloned = copy.deepcopy(self)
        cloned.id = _new_id()
        if new_name:
            cloned.name = new_name
        else:
            cloned.name = f"{self.name} - 副本"
        cloned.steps = [step.clone() for step in self.steps]
        return cloned

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "steps": [asdict(step) for step in self.steps],
            "loop_count": self.loop_count,
            "input_mode": self.input_mode,
            "target_window_title": self.target_window_title,
            "target_process_name": self.target_process_name,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MacroProfile:
        steps_raw = data.get("steps", [])
        steps = [ActionStep.from_dict(item) for item in steps_raw if isinstance(item, dict)]
        input_mode = str(data.get("input_mode", INPUT_MODE_BACKGROUND))
        if input_mode not in (INPUT_MODE_BACKGROUND, INPUT_MODE_FOREGROUND, INPUT_MODE_HYBRID):
            input_mode = INPUT_MODE_BACKGROUND
        return cls(
            id=str(data.get("id") or _new_id()),
            name=str(data.get("name", "未命名方案")),
            steps=steps,
            loop_count=max(0, int(data.get("loop_count", 1))),
            input_mode=input_mode,
            target_window_title=str(data.get("target_window_title", "")),
            target_process_name=str(data.get("target_process_name", "")),
        )


class ProfileStore:
    """Manages loading and atomic JSON persistence of macro profiles."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.profiles: list[MacroProfile] = []
        self.active_profile_id: str | None = None
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.profiles = [self._create_default_profile()]
            self.active_profile_id = self.profiles[0].id
            self.save()
            return

        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            profiles_data = raw.get("profiles", [])
            self.profiles = [
                MacroProfile.from_dict(p)
                for p in profiles_data
                if isinstance(p, dict)
            ]
            self.active_profile_id = raw.get("active_profile_id")
        except Exception:
            self.profiles = []
            self.active_profile_id = None

        if not self.profiles:
            self.profiles = [self._create_default_profile()]
            self.active_profile_id = self.profiles[0].id
            self.save()
        elif not self.get_profile(self.active_profile_id):
            self.active_profile_id = self.profiles[0].id

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "active_profile_id": self.active_profile_id,
            "profiles": [p.to_dict() for p in self.profiles],
        }
        # Atomic write to avoid corruption on unexpected exit
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.path.parent), prefix=".profiles_", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp_name, self.path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def _create_default_profile(self) -> MacroProfile:
        return MacroProfile(
            name="默认示例方案",
            loop_count=3,
            input_mode=INPUT_MODE_BACKGROUND,
            steps=[
                ActionStep(action_type=ACTION_KEY, key="1", hold_ms=40, delay_after_ms=500, note="示例：技能1"),
                ActionStep(action_type=ACTION_KEY, key="2", hold_ms=40, delay_after_ms=800, note="示例：技能2"),
                ActionStep(action_type=ACTION_KEY, key="Space", hold_ms=40, delay_after_ms=500, note="示例：跳跃"),
            ],
        )

    def unique_name(self, base_name: str, exclude_id: str | None = None) -> str:
        base = base_name.strip() or "新方案"
        existing = {p.name for p in self.profiles if p.id != exclude_id}
        if base not in existing:
            return base
        idx = 2
        while f"{base} ({idx})" in existing:
            idx += 1
        return f"{base} ({idx})"

    def get_profile(self, profile_id: str | None) -> MacroProfile | None:
        if not profile_id:
            return None
        for profile in self.profiles:
            if profile.id == profile_id:
                return profile
        return None

    def create_profile(self, name: str) -> MacroProfile:
        profile = MacroProfile(name=self.unique_name(name))
        self.profiles.append(profile)
        self.active_profile_id = profile.id
        self.save()
        return profile

    def duplicate_profile(self, profile_id: str, new_name: str | None = None) -> MacroProfile | None:
        src = self.get_profile(profile_id)
        if not src:
            return None
        candidate = new_name.strip() if new_name and new_name.strip() else f"{src.name} - 副本"
        cloned = src.clone(new_name=self.unique_name(candidate))
        idx = self.profiles.index(src)
        self.profiles.insert(idx + 1, cloned)
        self.active_profile_id = cloned.id
        self.save()
        return cloned

    def rename_profile(self, profile_id: str, new_name: str) -> bool:
        profile = self.get_profile(profile_id)
        if not profile:
            return False
        profile.name = self.unique_name(new_name, exclude_id=profile.id)
        self.save()
        return True

    def delete_profile(self, profile_id: str) -> bool:
        profile = self.get_profile(profile_id)
        if not profile:
            return False
        idx = self.profiles.index(profile)
        self.profiles.remove(profile)
        if not self.profiles:
            new_p = MacroProfile(name="新建方案")
            self.profiles.append(new_p)
            self.active_profile_id = new_p.id
        elif self.active_profile_id == profile_id:
            next_idx = min(idx, len(self.profiles) - 1)
            self.active_profile_id = self.profiles[next_idx].id
        self.save()
        return True


DEFAULT_SKILL_CATEGORY = "未分类"


@dataclass
class SkillMapping:
    id: str = field(default_factory=_new_id)
    name: str = "新技能"
    category: str = DEFAULT_SKILL_CATEGORY
    action_type: str = ACTION_KEY  # "key" | "mouse"
    # Keyboard fields
    key: str = "1"
    modifiers: list[str] = field(default_factory=list)
    # Mouse fields
    button: str = "left"  # "left" | "right" | "middle" | "double_left"
    x: int = 0
    y: int = 0
    screen_x: int = 0
    screen_y: int = 0
    coord_mode: str = "window"  # "window" | "screen"
    # Timing & metadata
    hold_ms: int = 40
    note: str = ""

    def display_type(self) -> str:
        if self.action_type == ACTION_MOUSE:
            return MOUSE_BUTTON_LABELS.get(self.button, "鼠标点击")
        return "键盘按键"

    def display_combo(self) -> str:
        if self.action_type == ACTION_MOUSE:
            short_btn = {
                "left": "左键",
                "right": "右键",
                "middle": "中键",
                "double_left": "左键双击",
            }.get(self.button, "鼠标")
            mode_tag = "窗口" if self.coord_mode == "window" else "屏幕"
            return f"🖱 {short_btn} ({self.x}, {self.y}) [{mode_tag}]"
        return " + ".join(list(self.modifiers) + [self.key])

    def to_action_step(self, delay_after_ms: int = 500) -> ActionStep:
        step_note = self.name if not self.note else f"{self.name}（{self.note}）"
        if self.action_type == ACTION_MOUSE:
            return ActionStep(
                action_type=ACTION_MOUSE,
                button=self.button,
                x=int(self.x),
                y=int(self.y),
                screen_x=int(self.screen_x),
                screen_y=int(self.screen_y),
                coord_mode=self.coord_mode,
                hold_ms=max(10, int(self.hold_ms)),
                delay_after_ms=max(0, int(delay_after_ms)),
                note=step_note,
            )
        return ActionStep(
            action_type=ACTION_KEY,
            key=self.key,
            modifiers=list(self.modifiers),
            hold_ms=max(10, int(self.hold_ms)),
            delay_after_ms=max(0, int(delay_after_ms)),
            note=step_note,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SkillMapping:
        category = str(data.get("category", "")).strip() or DEFAULT_SKILL_CATEGORY
        action_type = str(data.get("action_type", ACTION_KEY))
        if action_type not in (ACTION_KEY, ACTION_MOUSE):
            action_type = ACTION_KEY
        return cls(
            id=str(data.get("id") or _new_id()),
            name=str(data.get("name", "未命名技能")).strip() or "未命名技能",
            category=category,
            action_type=action_type,
            key=str(data.get("key", "1")),
            modifiers=list(data.get("modifiers", [])),
            button=str(data.get("button", "left")),
            x=int(data.get("x", 0)),
            y=int(data.get("y", 0)),
            screen_x=int(data.get("screen_x", data.get("x", 0))),
            screen_y=int(data.get("screen_y", data.get("y", 0))),
            coord_mode=str(data.get("coord_mode", "window")),
            hold_ms=max(10, int(data.get("hold_ms", 40))),
            note=str(data.get("note", "")),
        )


class SkillLibraryStore:
    """Manages skill-to-key/combo mappings and skill categories with atomic JSON persistence."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.categories: list[str] = []
        self.skills: list[SkillMapping] = []
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.categories = ["输出技能", "辅助/保命", "消耗品", DEFAULT_SKILL_CATEGORY]
            self.skills = []
            self.save()
            return

        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            cats_raw = raw.get("categories", [])
            self.categories = []
            for c in cats_raw:
                name = str(c).strip()
                if name and name not in self.categories:
                    self.categories.append(name)

            skills_raw = raw.get("skills", [])
            self.skills = [
                SkillMapping.from_dict(item)
                for item in skills_raw
                if isinstance(item, dict)
            ]
        except Exception:
            self.categories = []
            self.skills = []

        # Ensure every skill's category exists in self.categories
        for skill in self.skills:
            if skill.category not in self.categories:
                self.categories.append(skill.category)
        if DEFAULT_SKILL_CATEGORY not in self.categories:
            self.categories.append(DEFAULT_SKILL_CATEGORY)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "categories": self.categories,
            "skills": [s.to_dict() for s in self.skills],
        }
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.path.parent), prefix=".skills_", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp_name, self.path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    # --- Category CRUD ---

    def add_category(self, name: str) -> tuple[bool, str]:
        clean = name.strip()
        if not clean:
            return False, "分类名称不能为空"
        if clean in self.categories:
            return False, f"分类「{clean}」已存在"
        # Insert custom categories before DEFAULT_SKILL_CATEGORY for tidy ordering
        if DEFAULT_SKILL_CATEGORY in self.categories:
            idx = self.categories.index(DEFAULT_SKILL_CATEGORY)
            self.categories.insert(idx, clean)
        else:
            self.categories.append(clean)
        self.save()
        return True, clean

    def rename_category(self, old_name: str, new_name: str) -> tuple[bool, str]:
        if old_name == DEFAULT_SKILL_CATEGORY:
            return False, f"默认分类「{DEFAULT_SKILL_CATEGORY}」不可重命名"
        if old_name not in self.categories:
            return False, "原分类不存在"
        clean = new_name.strip()
        if not clean:
            return False, "新分类名称不能为空"
        if clean != old_name and clean in self.categories:
            return False, f"分类「{clean}」已存在"
        idx = self.categories.index(old_name)
        self.categories[idx] = clean
        for skill in self.skills:
            if skill.category == old_name:
                skill.category = clean
        self.save()
        return True, clean

    def delete_category(self, name: str) -> tuple[bool, str]:
        if name == DEFAULT_SKILL_CATEGORY:
            return False, f"默认分类「{DEFAULT_SKILL_CATEGORY}」不可删除"
        if name not in self.categories:
            return False, "分类不存在"
        self.categories.remove(name)
        if DEFAULT_SKILL_CATEGORY not in self.categories:
            self.categories.append(DEFAULT_SKILL_CATEGORY)
        for skill in self.skills:
            if skill.category == name:
                skill.category = DEFAULT_SKILL_CATEGORY
        self.save()
        return True, "OK"

    # --- Skill CRUD ---

    def get_skill(self, skill_id: str) -> SkillMapping | None:
        for s in self.skills:
            if s.id == skill_id:
                return s
        return None

    def add_skill(
        self,
        name: str,
        key: str = "1",
        modifiers: list[str] | None = None,
        category: str = DEFAULT_SKILL_CATEGORY,
        hold_ms: int = 40,
        note: str = "",
        action_type: str = ACTION_KEY,
        button: str = "left",
        x: int = 0,
        y: int = 0,
        screen_x: int = 0,
        screen_y: int = 0,
        coord_mode: str = "window",
    ) -> SkillMapping:
        cat = category.strip() or DEFAULT_SKILL_CATEGORY
        if cat not in self.categories:
            self.add_category(cat)
        skill = SkillMapping(
            name=name.strip() or "未命名技能",
            category=cat,
            action_type=action_type,
            key=key,
            modifiers=list(modifiers or []),
            button=button,
            x=int(x),
            y=int(y),
            screen_x=int(screen_x),
            screen_y=int(screen_y),
            coord_mode=coord_mode,
            hold_ms=max(10, int(hold_ms)),
            note=note.strip(),
        )
        self.skills.append(skill)
        self.save()
        return skill

    def update_skill(self, updated: SkillMapping) -> bool:
        for idx, s in enumerate(self.skills):
            if s.id == updated.id:
                cat = updated.category.strip() or DEFAULT_SKILL_CATEGORY
                if cat not in self.categories:
                    self.add_category(cat)
                updated.category = cat
                self.skills[idx] = updated
                self.save()
                return True
        return False

    def delete_skill(self, skill_id: str) -> bool:
        for idx, s in enumerate(self.skills):
            if s.id == skill_id:
                self.skills.pop(idx)
                self.save()
                return True
        return False

    def list_skills(self, category: str | None = None, keyword: str = "") -> list[SkillMapping]:
        kw = keyword.strip().lower()
        result: list[SkillMapping] = []
        for s in self.skills:
            if category and category != "全部" and s.category != category:
                continue
            if kw:
                hay = f"{s.name} {s.category} {s.display_combo()} {s.note}".lower()
                if kw not in hay:
                    continue
            result.append(s)
        return result


@dataclass
class ConfigFilePreview:
    profile_count: int
    skill_count: int
    category_count: int
    profiles: list[MacroProfile]
    categories: list[str]
    skills: list[SkillMapping]
    active_profile_id: str | None = None


@dataclass
class ImportResult:
    added_profiles: int
    added_skills: int
    added_categories: int
    skipped_skills: int


class AppConfigStore:
    """Unified single-file store (config.json) holding all profiles, skill categories, and skills."""

    DEFAULT_CATEGORIES = ["输出技能", "辅助/保命", "消耗品", DEFAULT_SKILL_CATEGORY]

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.profiles: list[MacroProfile] = []
        self.active_profile_id: str | None = None
        self.categories: list[str] = []
        self.skills: list[SkillMapping] = []
        self.load()

    @staticmethod
    def parse_config_payload(raw: dict[str, Any]) -> ConfigFilePreview:
        """Parse unified config.json (or legacy profiles.json / skills.json) into a preview object."""
        if not isinstance(raw, dict):
            raise ValueError("配置文件格式无效（根节点必须为 JSON 对象）")

        profiles_raw = raw.get("profiles", [])
        profiles = [
            MacroProfile.from_dict(p)
            for p in profiles_raw
            if isinstance(p, dict)
        ]

        # Unified format stores skills under "skill_library"; also support legacy top-level "skills"/"categories"
        skill_section = raw.get("skill_library")
        if isinstance(skill_section, dict):
            cats_raw = skill_section.get("categories", [])
            skills_raw = skill_section.get("skills", [])
        else:
            cats_raw = raw.get("categories", [])
            skills_raw = raw.get("skills", [])

        categories: list[str] = []
        for c in cats_raw if isinstance(cats_raw, list) else []:
            name = str(c).strip()
            if name and name not in categories:
                categories.append(name)

        skills = [
            SkillMapping.from_dict(item)
            for item in (skills_raw if isinstance(skills_raw, list) else [])
            if isinstance(item, dict)
        ]
        for s in skills:
            if s.category not in categories:
                categories.append(s.category)

        has_known_keys = any(k in raw for k in ("profiles", "skill_library", "skills", "categories"))
        if not has_known_keys:
            raise ValueError("该 JSON 文件不是有效的按键精灵配置文件")

        return ConfigFilePreview(
            profile_count=len(profiles),
            skill_count=len(skills),
            category_count=len([c for c in categories if c != DEFAULT_SKILL_CATEGORY]),
            profiles=profiles,
            categories=categories,
            skills=skills,
            active_profile_id=raw.get("active_profile_id"),
        )

    @classmethod
    def inspect_file(cls, src_path: str | Path) -> ConfigFilePreview:
        text = Path(src_path).read_text(encoding="utf-8")
        raw = json.loads(text)
        return cls.parse_config_payload(raw)

    def _create_default_profile(self) -> MacroProfile:
        return MacroProfile(
            name="默认示例方案",
            loop_count=3,
            input_mode=INPUT_MODE_BACKGROUND,
            steps=[
                ActionStep(action_type=ACTION_KEY, key="1", hold_ms=40, delay_after_ms=500, note="示例：技能1"),
                ActionStep(action_type=ACTION_KEY, key="2", hold_ms=40, delay_after_ms=800, note="示例：技能2"),
                ActionStep(action_type=ACTION_KEY, key="Space", hold_ms=40, delay_after_ms=500, note="示例：跳跃"),
            ],
        )

    def _ensure_invariants(self) -> None:
        if not self.profiles:
            self.profiles = [self._create_default_profile()]
            self.active_profile_id = self.profiles[0].id
        elif not self.get_profile(self.active_profile_id):
            self.active_profile_id = self.profiles[0].id

        if not self.categories:
            self.categories = list(self.DEFAULT_CATEGORIES)
        for s in self.skills:
            if s.category not in self.categories:
                self.categories.append(s.category)
        if DEFAULT_SKILL_CATEGORY not in self.categories:
            self.categories.append(DEFAULT_SKILL_CATEGORY)

    def _try_migrate_legacy_files(self) -> bool:
        """If legacy profiles.json / skills.json exist beside config.json, migrate them seamlessly."""
        legacy_profiles = self.path.parent / "profiles.json"
        legacy_skills = self.path.parent / "skills.json"
        migrated = False

        if legacy_profiles.exists():
            try:
                raw = json.loads(legacy_profiles.read_text(encoding="utf-8"))
                prev = self.parse_config_payload(raw)
                if prev.profiles:
                    self.profiles = prev.profiles
                    self.active_profile_id = prev.active_profile_id
                    migrated = True
            except Exception:
                pass

        if legacy_skills.exists():
            try:
                raw = json.loads(legacy_skills.read_text(encoding="utf-8"))
                prev = self.parse_config_payload(raw)
                if prev.categories:
                    self.categories = prev.categories
                if prev.skills:
                    self.skills = prev.skills
                migrated = True
            except Exception:
                pass

        return migrated

    def load(self) -> None:
        if not self.path.exists():
            self.profiles = []
            self.active_profile_id = None
            self.categories = []
            self.skills = []
            self._try_migrate_legacy_files()
            self._ensure_invariants()
            self.save()
            return

        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            prev = self.parse_config_payload(raw)
            self.profiles = prev.profiles
            self.active_profile_id = prev.active_profile_id
            self.categories = prev.categories
            self.skills = prev.skills
        except Exception:
            self.profiles = []
            self.active_profile_id = None
            self.categories = []
            self.skills = []

        self._ensure_invariants()

    def to_payload(self) -> dict[str, Any]:
        return {
            "version": 2,
            "active_profile_id": self.active_profile_id,
            "profiles": [p.to_dict() for p in self.profiles],
            "skill_library": {
                "categories": list(self.categories),
                "skills": [s.to_dict() for s in self.skills],
            },
        }

    def _write_json_atomic(self, dest: Path, payload: dict[str, Any]) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(dest.parent), prefix=".config_", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp_name, dest)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def save(self) -> None:
        self._write_json_atomic(self.path, self.to_payload())

    def export_to_file(self, dest_path: str | Path) -> None:
        self._write_json_atomic(Path(dest_path), self.to_payload())

    def import_from_file(self, src_path: str | Path, mode: str = "merge") -> ImportResult:
        """Import profiles and skill library from another config.json.

        mode:
            - "merge": Keep existing profiles & skills, append imported ones (deduplicating identical skills,
                       auto-suffixing duplicate profile names).
            - "replace": Replace all current profiles & skills with the imported file.
        """
        preview = self.inspect_file(src_path)

        if mode == "replace":
            self.profiles = [p.clone(new_name=p.name) for p in preview.profiles]
            self.active_profile_id = self.profiles[0].id if self.profiles else None
            self.categories = list(preview.categories) if preview.categories else list(self.DEFAULT_CATEGORIES)
            self.skills = [
                SkillMapping.from_dict({**s.to_dict(), "id": _new_id()})
                for s in preview.skills
            ]
            self._ensure_invariants()
            self.save()
            return ImportResult(
                added_profiles=len(preview.profiles),
                added_skills=len(preview.skills),
                added_categories=len([c for c in preview.categories if c != DEFAULT_SKILL_CATEGORY]),
                skipped_skills=0,
            )

        # Merge mode
        added_categories = 0
        for cat in preview.categories:
            if cat and cat not in self.categories:
                if DEFAULT_SKILL_CATEGORY in self.categories:
                    idx = self.categories.index(DEFAULT_SKILL_CATEGORY)
                    self.categories.insert(idx, cat)
                else:
                    self.categories.append(cat)
                if cat != DEFAULT_SKILL_CATEGORY:
                    added_categories += 1

        existing_skill_sigs = {
            (
                s.name,
                s.category,
                s.action_type,
                s.key,
                tuple(s.modifiers),
                s.button,
                s.x,
                s.y,
                s.coord_mode,
            )
            for s in self.skills
        }
        added_skills = 0
        skipped_skills = 0
        for s in preview.skills:
            sig = (
                s.name,
                s.category,
                s.action_type,
                s.key,
                tuple(s.modifiers),
                s.button,
                s.x,
                s.y,
                s.coord_mode,
            )
            if sig in existing_skill_sigs:
                skipped_skills += 1
                continue
            cloned_skill = SkillMapping.from_dict({**s.to_dict(), "id": _new_id()})
            self.skills.append(cloned_skill)
            existing_skill_sigs.add(sig)
            added_skills += 1

        added_profiles = 0
        first_new_profile_id: str | None = None
        for p in preview.profiles:
            new_name = self.unique_name(p.name)
            cloned_p = p.clone(new_name=new_name)
            self.profiles.append(cloned_p)
            if first_new_profile_id is None:
                first_new_profile_id = cloned_p.id
            added_profiles += 1

        if first_new_profile_id is not None:
            self.active_profile_id = first_new_profile_id

        self._ensure_invariants()
        self.save()
        return ImportResult(
            added_profiles=added_profiles,
            added_skills=added_skills,
            added_categories=added_categories,
            skipped_skills=skipped_skills,
        )

    # --- Profile CRUD (compatible with ProfileStore) ---

    def unique_name(self, base_name: str, exclude_id: str | None = None) -> str:
        base = base_name.strip() or "新方案"
        existing = {p.name for p in self.profiles if p.id != exclude_id}
        if base not in existing:
            return base
        idx = 2
        while f"{base} ({idx})" in existing:
            idx += 1
        return f"{base} ({idx})"

    def get_profile(self, profile_id: str | None) -> MacroProfile | None:
        if not profile_id:
            return None
        for profile in self.profiles:
            if profile.id == profile_id:
                return profile
        return None

    def create_profile(self, name: str) -> MacroProfile:
        profile = MacroProfile(name=self.unique_name(name))
        self.profiles.append(profile)
        self.active_profile_id = profile.id
        self.save()
        return profile

    def duplicate_profile(self, profile_id: str, new_name: str | None = None) -> MacroProfile | None:
        src = self.get_profile(profile_id)
        if not src:
            return None
        candidate = new_name.strip() if new_name and new_name.strip() else f"{src.name} - 副本"
        cloned = src.clone(new_name=self.unique_name(candidate))
        idx = self.profiles.index(src)
        self.profiles.insert(idx + 1, cloned)
        self.active_profile_id = cloned.id
        self.save()
        return cloned

    def rename_profile(self, profile_id: str, new_name: str) -> bool:
        profile = self.get_profile(profile_id)
        if not profile:
            return False
        profile.name = self.unique_name(new_name, exclude_id=profile.id)
        self.save()
        return True

    def delete_profile(self, profile_id: str) -> bool:
        profile = self.get_profile(profile_id)
        if not profile:
            return False
        idx = self.profiles.index(profile)
        self.profiles.remove(profile)
        if not self.profiles:
            new_p = MacroProfile(name="新建方案")
            self.profiles.append(new_p)
            self.active_profile_id = new_p.id
        elif self.active_profile_id == profile_id:
            next_idx = min(idx, len(self.profiles) - 1)
            self.active_profile_id = self.profiles[next_idx].id
        self.save()
        return True

    # --- Skill Category CRUD (compatible with SkillLibraryStore) ---

    def add_category(self, name: str) -> tuple[bool, str]:
        clean = name.strip()
        if not clean:
            return False, "分类名称不能为空"
        if clean in self.categories:
            return False, f"分类「{clean}」已存在"
        if DEFAULT_SKILL_CATEGORY in self.categories:
            idx = self.categories.index(DEFAULT_SKILL_CATEGORY)
            self.categories.insert(idx, clean)
        else:
            self.categories.append(clean)
        self.save()
        return True, clean

    def rename_category(self, old_name: str, new_name: str) -> tuple[bool, str]:
        if old_name == DEFAULT_SKILL_CATEGORY:
            return False, f"默认分类「{DEFAULT_SKILL_CATEGORY}」不可重命名"
        if old_name not in self.categories:
            return False, "原分类不存在"
        clean = new_name.strip()
        if not clean:
            return False, "新分类名称不能为空"
        if clean != old_name and clean in self.categories:
            return False, f"分类「{clean}」已存在"
        idx = self.categories.index(old_name)
        self.categories[idx] = clean
        for skill in self.skills:
            if skill.category == old_name:
                skill.category = clean
        self.save()
        return True, clean

    def delete_category(self, name: str) -> tuple[bool, str]:
        if name == DEFAULT_SKILL_CATEGORY:
            return False, f"默认分类「{DEFAULT_SKILL_CATEGORY}」不可删除"
        if name not in self.categories:
            return False, "分类不存在"
        self.categories.remove(name)
        if DEFAULT_SKILL_CATEGORY not in self.categories:
            self.categories.append(DEFAULT_SKILL_CATEGORY)
        for skill in self.skills:
            if skill.category == name:
                skill.category = DEFAULT_SKILL_CATEGORY
        self.save()
        return True, "OK"

    # --- Skill CRUD (compatible with SkillLibraryStore) ---

    def get_skill(self, skill_id: str) -> SkillMapping | None:
        for s in self.skills:
            if s.id == skill_id:
                return s
        return None

    def add_skill(
        self,
        name: str,
        key: str = "1",
        modifiers: list[str] | None = None,
        category: str = DEFAULT_SKILL_CATEGORY,
        hold_ms: int = 40,
        note: str = "",
        action_type: str = ACTION_KEY,
        button: str = "left",
        x: int = 0,
        y: int = 0,
        screen_x: int = 0,
        screen_y: int = 0,
        coord_mode: str = "window",
    ) -> SkillMapping:
        cat = category.strip() or DEFAULT_SKILL_CATEGORY
        if cat not in self.categories:
            self.add_category(cat)
        skill = SkillMapping(
            name=name.strip() or "未命名技能",
            category=cat,
            action_type=action_type,
            key=key,
            modifiers=list(modifiers or []),
            button=button,
            x=int(x),
            y=int(y),
            screen_x=int(screen_x),
            screen_y=int(screen_y),
            coord_mode=coord_mode,
            hold_ms=max(10, int(hold_ms)),
            note=note.strip(),
        )
        self.skills.append(skill)
        self.save()
        return skill

    def update_skill(self, updated: SkillMapping) -> bool:
        for idx, s in enumerate(self.skills):
            if s.id == updated.id:
                cat = updated.category.strip() or DEFAULT_SKILL_CATEGORY
                if cat not in self.categories:
                    self.add_category(cat)
                updated.category = cat
                self.skills[idx] = updated
                self.save()
                return True
        return False

    def delete_skill(self, skill_id: str) -> bool:
        for idx, s in enumerate(self.skills):
            if s.id == skill_id:
                self.skills.pop(idx)
                self.save()
                return True
        return False

    def list_skills(self, category: str | None = None, keyword: str = "") -> list[SkillMapping]:
        kw = keyword.strip().lower()
        result: list[SkillMapping] = []
        for s in self.skills:
            if category and category != "全部" and s.category != category:
                continue
            if kw:
                hay = f"{s.name} {s.category} {s.display_combo()} {s.note}".lower()
                if kw not in hay:
                    continue
            result.append(s)
        return result


# ---------------------------------------------------------------------------
# Game Macro Text Parser (e.g. FF14 `/ac "闲静" <wait.3>`)
# ---------------------------------------------------------------------------

_IGNORED_MACRO_PREFIXES = (
    "/echo",
    "/micon",
    "/macroicon",
    "/merror",
    "/macroerror",
    "/mlock",
    "/macrolock",
    "/party",
    "/p ",
    "/fc ",
    "/say ",
    "/s ",
    "/yell ",
    "/y ",
    "/shout ",
    "/sh ",
    "/e ",
    "#",
    "//",
)

_WAIT_TAG_RE = re.compile(r"<\s*wait\.(\d+(?:\.\d+)?)\s*>", re.IGNORECASE)
_STANDALONE_WAIT_RE = re.compile(r"^/wait\s+(\d+(?:\.\d+)?)\b", re.IGNORECASE)
_QUOTED_NAME_RE = re.compile(r'["“\'「](.+?)["”\'」]')
_ACTION_CMD_RE = re.compile(r"^/(?:ac|action|技能|a)\s+(.+)$", re.IGNORECASE)


@dataclass
class ParsedMacroEntry:
    line_no: int
    raw_line: str
    skill_name: str
    delay_ms: int
    has_explicit_wait: bool
    matched_skill: SkillMapping | None = None


@dataclass
class MacroParseSummary:
    entries: list[ParsedMacroEntry]
    ignored_lines: int

    @property
    def matched_entries(self) -> list[ParsedMacroEntry]:
        return [e for e in self.entries if e.matched_skill is not None]

    @property
    def unmatched_entries(self) -> list[ParsedMacroEntry]:
        return [e for e in self.entries if e.matched_skill is None]

    def to_action_steps(self) -> list[ActionStep]:
        steps: list[ActionStep] = []
        for entry in self.entries:
            if entry.matched_skill is not None:
                steps.append(entry.matched_skill.to_action_step(delay_after_ms=entry.delay_ms))
        return steps


def parse_game_macro(
    text: str,
    skills: list[SkillMapping],
    use_macro_wait: bool = True,
    default_delay_ms: int = 500,
    extra_wait_ms: int = 0,
) -> MacroParseSummary:
    """Parse FF14-style macro lines like `/ac "闲静" <wait.3>` and match against skill library."""
    exact_map: dict[str, SkillMapping] = {}
    lower_map: dict[str, SkillMapping] = {}
    for s in skills:
        clean = s.name.strip()
        if clean and clean not in exact_map:
            exact_map[clean] = s
        low = clean.lower()
        if low and low not in lower_map:
            lower_map[low] = s

    safe_default = max(0, int(default_delay_ms))
    safe_extra = max(0, int(extra_wait_ms))

    entries: list[ParsedMacroEntry] = []
    ignored = 0

    for line_no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            continue

        lower_line = line.lower()
        if any(lower_line.startswith(prefix) for prefix in _IGNORED_MACRO_PREFIXES):
            ignored += 1
            continue

        # Handle standalone `/wait N` lines by attaching wait time to previous action
        wait_only = _STANDALONE_WAIT_RE.match(line)
        if wait_only:
            if entries and use_macro_wait:
                wait_ms = max(0, int(round(float(wait_only.group(1)) * 1000)) + safe_extra)
                prev = entries[-1]
                if prev.has_explicit_wait:
                    prev.delay_ms += wait_ms
                else:
                    prev.delay_ms = wait_ms
                    prev.has_explicit_wait = True
            else:
                ignored += 1
            continue

        skill_name = ""
        cmd_match = _ACTION_CMD_RE.match(line)
        if cmd_match:
            rest = cmd_match.group(1).strip()
            q = _QUOTED_NAME_RE.search(rest)
            if q:
                skill_name = q.group(1).strip()
            else:
                # Unquoted `/ac 闲静 <wait.3>` -> take text before first `<` or whitespace
                before_tag = rest.split("<", 1)[0].strip()
                skill_name = before_tag.split()[0].strip() if before_tag else ""
        else:
            # Also support lines containing quoted Chinese/skill name directly (non-ignored commands)
            q = _QUOTED_NAME_RE.search(line)
            if q:
                skill_name = q.group(1).strip()

        if not skill_name:
            ignored += 1
            continue

        wait_match = _WAIT_TAG_RE.search(line)
        has_explicit_wait = wait_match is not None
        if use_macro_wait and wait_match is not None:
            delay_ms = max(0, int(round(float(wait_match.group(1)) * 1000)) + safe_extra)
        else:
            delay_ms = safe_default

        matched = exact_map.get(skill_name) or lower_map.get(skill_name.lower())
        entries.append(
            ParsedMacroEntry(
                line_no=line_no,
                raw_line=line,
                skill_name=skill_name,
                delay_ms=delay_ms,
                has_explicit_wait=has_explicit_wait,
                matched_skill=matched,
            )
        )

    return MacroParseSummary(entries=entries, ignored_lines=ignored)
