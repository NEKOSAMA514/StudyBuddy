"""模型配置的原子读写；迁移旧单组和多组文件。"""
from datetime import datetime
from typing import Literal
from pydantic import Field
from .model_settings import InputTextLimit, ModelSettingsInput, candidate
from .model_profiles import ProfileCollection, ProfileStore, StoredProfile, load_profiles, stored_profiles
from ..analysis.budgets import DEFAULT_INPUT_TEXT_LIMIT
from ..util.private_storage import read_private_json, write_private_json, write_private_bytes, decode_private


class LegacyModelSettings(ModelSettingsInput):
    input_text_limit: InputTextLimit | None = None
    video_body_input_text_limit: InputTextLimit | None = None


class LegacyStoredProfile(StoredProfile, LegacyModelSettings):
    pass


class LegacyProfileStore(ProfileCollection):
    version: Literal[2] = 2
    profiles: list[LegacyStoredProfile] = Field(min_length=1, max_length=50)


def settings_path(settings):
    return settings.data_dir / "_private" / "model-settings.json"


def load_settings(settings):
    path = settings_path(settings)
    if not path.exists():
        return settings
    store = validate_stored(read_private_json(path))
    if isinstance(store, ProfileStore):
        return load_profiles(settings, store)

    updated = migrate_input_limits(settings, store)
    loaded = load_profiles(settings, ProfileStore.model_validate(updated))
    # 先加密备份原始配置，再原子替换主文件。失败时由启动装配报告错误。
    backup = path.with_name(path.name + ".before-input-limit-" + datetime.now().strftime("%Y%m%d%H%M%S%f") + ".bak")
    payload, _ = decode_private(path.read_bytes())
    write_private_bytes(backup, payload)
    write_settings(path, updated)
    return loaded


def migrate_input_limits(settings, store):
    if isinstance(store, LegacyProfileStore):
        active = next(profile for profile in store.profiles if profile.id == store.active_id)
        updated = store.model_dump(exclude={"profiles"})
        updated["profiles"] = [profile.model_dump(exclude={"input_text_limit", "video_body_input_text_limit"}, exclude_unset=True)
                               for profile in store.profiles]
    else:
        active = store
        updated = stored_profiles(candidate(settings, store))
    limit = active.input_text_limit or DEFAULT_INPUT_TEXT_LIMIT
    body_limit = active.video_body_input_text_limit
    return {**updated, "version": 3, "input_text_limit": limit,
            "video_body_input_text_limit": None if body_limit is None else min(body_limit, limit)}


# 私有配置加密迁移也用此校验。仅旧版本容许此前已移除的提纲预算字段。
def validate_stored(raw):
    if isinstance(raw, dict):
        if raw.get("version") == 3:
            return ProfileStore.model_validate(raw)
        if "profiles" in raw:
            if isinstance(raw["profiles"], list):
                raw = {**raw, "profiles": [_without_outline_limit(profile) for profile in raw["profiles"]]}
            return LegacyProfileStore.model_validate(raw)
    return LegacyModelSettings.model_validate(_without_outline_limit(raw))


def _without_outline_limit(value):
    if isinstance(value, dict):
        return {key: field for key, field in value.items() if key != "outline_text_limit"}
    return value


# 完整保存多组连接及空密钥状态，避免重启后恢复已删除的环境密钥。
def save_settings(settings):
    write_settings(settings_path(settings), stored_profiles(settings))


def write_settings(path, value):
    write_private_json(path, value)
