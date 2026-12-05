# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Literal

from poe2brain import __version__

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
_PACKAGE_DATA_DIR: Path = Path(__file__).resolve().parent / "_data"
_DEV_DATA_DIR: Path = REPO_ROOT / "data"
BUNDLED_DATA_DIR: Path = _DEV_DATA_DIR if _DEV_DATA_DIR.is_dir() else _PACKAGE_DATA_DIR

DEFAULT_LEAGUE: str = os.environ.get("POE2BRAIN_LEAGUE", "Forbidden Rites")
POE2_PATCH: str = os.environ.get("POE2BRAIN_PATCH", "0.5.5")


def normalize_league_name(league: str | None) -> str:
    """Normalize English/Chinese SC, HC, SSF, and HCSSF league shorthands."""
    raw = (league or DEFAULT_LEAGUE).strip()
    if not raw:
        return DEFAULT_LEAGUE
    low = re.sub(r"\s+", " ", raw.lower())
    base = DEFAULT_LEAGUE
    if low in ("sc", "softcore", base.lower(), "普通", "赛季", "当前赛季", "禁忌秘仪"):
        return base
    if low in (
        "hc",
        "hardcore",
        f"hc {base.lower()}",
        f"hardcore {base.lower()}",
        "专家",
        "专家服",
        "专家模式",
        "专家 禁忌秘仪",
    ):
        return f"HC {base}"
    if low in ("ssf", f"ssf {base.lower()}", "独狼", "独狼服", "自力", "自力模式"):
        return f"SSF {base}"
    if low in (
        "hcssf",
        "hc ssf",
        f"hc ssf {base.lower()}",
        f"hcssf {base.lower()}",
        "专家独狼",
        "专家自力",
    ):
        return f"HC SSF {base}"
    if low in ("standard", "永久", "永久服"):
        return "Standard"
    if low in ("hardcore standard", "hc standard", "永久专家"):
        return "Hardcore"
    return raw
CONTACT_EMAIL: str = "lifan.builds@gmail.com"
REPO_URL: str = "https://github.com/lifan-builds/poe2brain"
CN_REPO_URL: str = "https://gitcode.com/lifan-builds/poe2brain"
GLOBAL_VERSION_MANIFEST_URL: str = "https://poe2brain.clifan.com/api/version"
CN_VERSION_MANIFEST_URL: str = "https://cn.poe2brain.clifan.com/api/version"
USER_AGENT: str = f"poe2brain/{__version__} (+{REPO_URL}; contact: {CONTACT_EMAIL})"

GGG_OAUTH_CLIENT_ID_ENV: str = "POE2BRAIN_OAUTH_CLIENT_ID"
DEFAULT_GGG_OAUTH_CLIENT_ID: str = "poe2brain"
GGG_OAUTH_AUTHORIZE_URL: str = "https://www.pathofexile.com/oauth/authorize"
GGG_OAUTH_TOKEN_URL: str = "https://www.pathofexile.com/oauth/token"
GGG_API_BASE_URL: str = "https://api.pathofexile.com"

GGG_TRADE2_BASE_URL: str = "https://www.pathofexile.com/api/trade2"
GGG_TRADE2_WEB_BASE_URL: str = "https://www.pathofexile.com/trade2/search/poe2"
POE2SCOUT_API_BASE_URL: str = "https://api.poe2scout.com"
POENINJA_POE2_BASE_URL: str = "https://poe.ninja/poe2/api"
DEFAULT_BUILD_INDEX_MANIFEST_URL: str = (
    f"{REPO_URL}/releases/download/build-index/manifest.json"
)
DEFAULT_MARKET_SNAPSHOT_MANIFEST_URL: str = (
    f"{REPO_URL}/releases/download/market-data/manifest.json"
)

LUAJIT_COMMIT: str = "2460b3ff93a1c955de3d62cfc825de7d68dc272e"
LUAUTF8_VERSION: str = "0.1.6"
POB2_PINNED_COMMIT: str = "97b8e1d340ec2a498ac15818885033a1c6370236"


@dataclass(frozen=True, slots=True)
class Pob2RuntimePaths:
    root_dir: Path
    bin_dir: Path
    luajit_bin: Path
    luautf8_lib: Path
    repo_dir: Path
    src_dir: Path
    runtime_dir: Path
    runtime_lua_dir: Path

    @property
    def win_lua_dll(self) -> Path:
        return self.runtime_dir / "lua51.dll"

    @property
    def win_luautf8_dll(self) -> Path:
        return self.runtime_dir / "lua-utf8.dll"

    @property
    def uses_windows_dll_host(self) -> bool:
        return (
            os.name == "nt"
            and not self.luajit_bin.is_file()
            and self.win_lua_dll.is_file()
            and self.win_luautf8_dll.is_file()
        )

    @property
    def is_ready(self) -> bool:
        pob_ready = (
            (self.src_dir / "HeadlessWrapper.lua").is_file()
            and (self.runtime_lua_dir / "dkjson.lua").is_file()
        )
        if not pob_ready:
            return False
        if os.name == "nt":
            native_ok = self.luajit_bin.is_file() and self.luautf8_lib.is_file()
            dll_ok = self.win_lua_dll.is_file() and self.win_luautf8_dll.is_file()
            return native_ok or dll_ok
        return (
            self.luajit_bin.is_file()
            and os.access(self.luajit_bin, os.X_OK)
            and self.luautf8_lib.is_file()
        )


def get_cache_dir() -> Path:
    override = os.environ.get("POE2BRAIN_CACHE_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return (Path.home() / ".cache" / "poe2brain").resolve()


class GameRealm(StrEnum):
    INTERNATIONAL = "international"
    CN = "cn"


CN_MARKET_URL = "https://poe.game.qq.com/trade2"
CN_CONVERTER_URL = "https://poe2db.tw/cn/account"
CN_IMPORT_HELP = (
    "在 WeGame《流放之路：降临》数据 → 角色 → 一键分享，复制分享链接直接传给 "
    f"poe2 pob import-character；也可在 {CN_CONVERTER_URL} 转换后，"
    "传入角色页（/cn/qq_build?name=…）网址或 PoB Code。"
)
CN_FILTER_DIR_HELP = "请用 --install-dir 指定国服客户端设置中打开的过滤器目录。"
CN_MARKET_HELP = (
    f"请在国服市集 {CN_MARKET_URL} 查看报价，用 poe2 trade parse 解析复制的装备，"
    "或用 poe2 pob eval-item 对比装备。"
)


def get_game_realm() -> GameRealm | None:
    try:
        return GameRealm((get_cache_dir() / "realm").read_text(encoding="utf-8").strip())
    except FileNotFoundError:
        return None


def set_game_realm(realm: GameRealm) -> None:
    root = get_cache_dir()
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=root, delete=False, encoding="utf-8") as tmp:
        tmp.write(realm.value + "\n")
    Path(tmp.name).replace(root / "realm")


LanguageCode = Literal["en", "zh-CN", "zh-TW"]

_LANGUAGE_ALIASES: dict[str, LanguageCode] = {
    "en": "en",
    "en-us": "en",
    "us": "en",
    "zh": "zh-CN",
    "cn": "zh-CN",
    "zh-cn": "zh-CN",
    "zh_cn": "zh-CN",
    "zh-hans": "zh-CN",
    "tw": "zh-TW",
    "zh-tw": "zh-TW",
    "zh_tw": "zh-TW",
    "zh-hant": "zh-TW",
}


def normalize_language_code(raw: str | None) -> LanguageCode:
    key = (raw or "").strip().lower()
    if key in _LANGUAGE_ALIASES:
        return _LANGUAGE_ALIASES[key]
    raise ValueError(f"Unsupported language {raw!r}; expected one of 'en', 'zh-CN', 'zh-TW'.")


def get_preferred_language() -> LanguageCode:
    env_lang = os.environ.get("POE2BRAIN_LANG", "").strip()
    if env_lang:
        try:
            return normalize_language_code(env_lang)
        except ValueError:
            pass
    try:
        raw = (get_cache_dir() / "lang").read_text(encoding="utf-8").strip()
        if raw:
            return normalize_language_code(raw)
    except (FileNotFoundError, ValueError):
        pass
    if get_game_realm() == GameRealm.CN:
        return "zh-CN"
    return "en"


def set_preferred_language(lang: str) -> LanguageCode:
    code = normalize_language_code(lang)
    root = get_cache_dir()
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=root, delete=False, encoding="utf-8") as tmp:
        tmp.write(code + "\n")
    Path(tmp.name).replace(root / "lang")
    return code


class RealmUnavailableError(ValueError):
    def __init__(self, feature: str, hint: str) -> None:
        super().__init__(f"{feature} currently uses international realm data. 当前选择为国服。")
        self.hint = hint


def require_international(feature: str, hint: str = CN_MARKET_HELP) -> None:
    if get_game_realm() == GameRealm.CN:
        raise RealmUnavailableError(feature, hint)


def get_pob_slots_dir() -> Path:
    root = get_cache_dir() / "pob_slots"
    return root / "cn" if get_game_realm() == GameRealm.CN else root


def get_pob_slot_snapshot_path(slot: str = "main") -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9._\-\u0080-\U0010ffff]+", slot):
        raise ValueError(f"Invalid PoB2 slot name {slot!r}.")
    return get_pob_slots_dir() / f"{slot}.xml"


def get_pob2_dir() -> Path:
    override = os.environ.get("POE2BRAIN_POB2_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return get_cache_dir() / "pob2"


def get_saved_pob2_app_dir() -> Path | None:
    path = get_cache_dir() / "pob2_app_dir"
    if not path.is_file():
        return None
    raw = path.read_text(encoding="utf-8").strip()
    return Path(raw).expanduser() if raw else None


def set_saved_pob2_app_dir(app_dir: Path) -> Path:
    resolved = app_dir.expanduser().resolve()
    root = get_cache_dir()
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=root, delete=False, encoding="utf-8") as tmp:
        tmp.write(str(resolved) + "\n")
    Path(tmp.name).replace(root / "pob2_app_dir")
    return resolved


def get_pob2_paths(pob2_dir: Path | None = None) -> Pob2RuntimePaths:
    root = pob2_dir if pob2_dir is not None else get_pob2_dir()
    bin_dir = root / "bin"
    repo_dir = root / "PathOfBuilding-PoE2"
    runtime_dir = repo_dir / "runtime"
    luajit_name = "luajit.exe" if os.name == "nt" else "luajit"
    luautf8_name = "lua-utf8.dll" if os.name == "nt" else "lua-utf8.so"
    return Pob2RuntimePaths(
        root_dir=root,
        bin_dir=bin_dir,
        luajit_bin=bin_dir / luajit_name,
        luautf8_lib=bin_dir / luautf8_name,
        repo_dir=repo_dir,
        src_dir=repo_dir / "src",
        runtime_dir=runtime_dir,
        runtime_lua_dir=runtime_dir / "lua",
    )


def get_http_cache_dir() -> Path:
    return get_cache_dir() / "http"


def get_update_check_cache_path() -> Path:
    return get_cache_dir() / "update_check.json"


def get_build_store_path(cache_dir: Path | None = None) -> Path:
    override = os.environ.get("POE2BRAIN_BUILD_STORE_PATH")
    if override and cache_dir is None:
        return Path(override).expanduser().resolve()
    root = cache_dir if cache_dir is not None else get_cache_dir()
    return root / "builds.sqlite"


def get_build_index_manifest_url() -> str:
    override = os.environ.get("POE2BRAIN_BUILD_INDEX_URL")
    if override and override.strip():
        return override.strip()
    return DEFAULT_BUILD_INDEX_MANIFEST_URL


def get_market_snapshot_manifest_url() -> str:
    override = os.environ.get("POE2BRAIN_MARKET_SNAPSHOT_URL")
    if override and override.strip():
        return override.strip()
    return DEFAULT_MARKET_SNAPSHOT_MANIFEST_URL


_GAMEDATA_DB_VERSION_RE = re.compile(r"^poe2_(\d+(?:\.\d+)*)\.sqlite$")


def _gamedata_db_sort_key(path: Path) -> tuple[int, tuple[int, ...], str]:
    match = _GAMEDATA_DB_VERSION_RE.match(path.name)
    if match is None:
        return (0, (), path.name)
    return (1, tuple(int(part) for part in match.group(1).split(".")), path.name)


def get_target_gamedata_db_path(patch: str | None = None) -> Path:
    """Return the exact SQLite DB path for writing `patch` (no fallback to older patch DBs)."""
    target_patch = (patch or os.environ.get("POE2BRAIN_PATCH", "")).strip() or POE2_PATCH
    return BUNDLED_DATA_DIR / f"poe2_{target_patch}.sqlite"


def get_gamedata_db_path() -> Path:
    exact = get_target_gamedata_db_path()
    if exact.is_file():
        return exact
    candidates = sorted(
        (p for p in BUNDLED_DATA_DIR.glob("poe2_*.sqlite") if p.is_file()),
        key=_gamedata_db_sort_key,
        reverse=True,
    )
    return candidates[0] if candidates else exact
