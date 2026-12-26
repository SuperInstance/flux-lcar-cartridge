"""Tests for the FLUX-LCAR cartridge bridge.

The bridge translates cartridge-mcp configuration into MUD room configuration:
ROOM x CARTRIDGE x SKIN x MODEL x TIME.
"""
import datetime
import importlib.util
import os

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(module_name, filename):
    """Load a sibling module by path so the test works under any import mode."""
    path = os.path.join(REPO_ROOT, filename)
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bridge = _load("flux_lcar_cartridge_bridge", "bridge.py")

REAL_DATETIME = datetime.datetime

DEFAULT_CARTRIDGES = {"spreader-loop", "oracle-relay", "fleet-guardian", "navigation"}
DEFAULT_SKINS = {
    "straight-man", "funny-man", "penn", "teller",
    "r2d2", "c3po", "rival", "field-commander",
}


@pytest.fixture
def br():
    return bridge.CartridgeBridge()


@pytest.fixture
def at_hour(monkeypatch):
    """Freeze the wall clock so schedule filtering can be tested."""
    def _set(hour):
        class _Fixed(REAL_DATETIME):
            @classmethod
            def now(cls, tz=None):
                return REAL_DATETIME(2026, 1, 1, hour, 0, 0)
        monkeypatch.setattr(datetime, "datetime", _Fixed)
    return _set


class TestCartridge:
    def test_to_dict_exposes_every_field(self, br):
        d = br.cartridges["navigation"].to_dict()
        assert set(d) == {
            "name", "description", "tools",
            "onboarding_human", "onboarding_agent", "git_repo",
        }
        assert d["name"] == "navigation"
        assert d["git_repo"] == "Lucineer/holodeck-c"

    def test_to_dict_keeps_tool_list(self, br):
        d = br.cartridges["oracle-relay"].to_dict()
        assert [t["name"] for t in d["tools"]] == [
            "bottle_send", "bottle_read", "bottle_list", "bottle_reply",
        ]

    def test_default_cartridges_registered(self, br):
        assert set(br.cartridges) == DEFAULT_CARTRIDGES

    def test_default_skins_registered(self, br):
        assert set(br.skins) == DEFAULT_SKINS

    def test_register_cartridge_adds_and_replaces(self, br):
        br.register_cartridge(bridge.Cartridge(name="custom", description="d"))
        assert br.cartridges["custom"].description == "d"
        br.register_cartridge(bridge.Cartridge(name="custom", description="d2"))
        assert br.cartridges["custom"].description == "d2"
        assert len(br.cartridges) == len(DEFAULT_CARTRIDGES) + 1

    def test_register_skin_adds(self, br):
        br.register_skin(bridge.Skin(name="custom-skin", description="d"))
        assert br.skins["custom-skin"].formality == "TNG"


class TestSceneBuilding:
    def test_build_scene_records_every_field(self, br):
        scene = br.build_scene("nav", "navigation", "field-commander", "glm-5.1", "always")
        assert scene.room_id == "nav"
        assert scene.cartridge_name == "navigation"
        assert scene.skin_name == "field-commander"
        assert scene.model == "glm-5.1"
        assert scene.schedule == "always"
        assert scene in br.scenes

    def test_build_scene_default_schedule_is_always(self, br):
        scene = br.build_scene("nav", "navigation", "penn", "glm-5-turbo")
        assert scene.schedule == "always"

    def test_build_scene_appends_multiple_scenes(self, br):
        br.build_scene("a", "navigation", "penn", "m")
        br.build_scene("b", "navigation", "penn", "m")
        assert len(br.scenes) == 2


class TestSceneActivation:
    def test_activate_unknown_room_returns_none(self, br):
        assert br.activate_scene("nope") is None

    def test_activate_records_the_active_scene(self, br):
        br.build_scene("nav", "navigation", "penn", "glm-5.1")
        scene = br.activate_scene("nav")
        assert br.active_scenes["nav"] is scene

    def test_highest_priority_wins(self, br):
        low = br.build_scene("nav", "navigation", "penn", "m")
        high = br.build_scene("nav", "oracle-relay", "penn", "m")
        low.priority = 1
        high.priority = 9
        assert br.activate_scene("nav") is high

    def test_always_scene_wins_during_the_day(self, br, at_hour):
        at_hour(12)
        always = br.build_scene("eng", "spreader-loop", "rival", "m", "always")
        night = br.build_scene("eng", "spreader-loop", "rival", "m", "nighttime")
        night.priority = 9
        assert br.activate_scene("eng") is always

    def test_nighttime_scene_wins_at_night(self, br, at_hour):
        at_hour(23)
        always = br.build_scene("eng", "spreader-loop", "rival", "m", "always")
        night = br.build_scene("eng", "spreader-loop", "rival", "m", "nighttime")
        night.priority = 9
        assert br.activate_scene("eng") is night

    def test_daytime_scene_is_ignored_at_night(self, br, at_hour):
        at_hour(23)
        always = br.build_scene("eng", "spreader-loop", "rival", "m", "always")
        day = br.build_scene("eng", "spreader-loop", "rival", "m", "daytime")
        day.priority = 9
        assert br.activate_scene("eng") is always

    def test_only_candidate_is_used_even_when_schedule_does_not_match(self, br, at_hour):
        at_hour(12)
        night = br.build_scene("eng", "spreader-loop", "rival", "m", "nighttime")
        assert br.activate_scene("eng") is night


class TestMudConfig:
    def test_config_is_empty_before_activation(self, br):
        br.build_scene("nav", "navigation", "penn", "glm-5.1")
        assert br.get_mud_config("nav") == {}

    def test_config_for_unknown_room_is_empty(self, br):
        assert br.get_mud_config("nope") == {}

    def test_config_translates_the_active_scene(self, br):
        br.build_scene("nav", "navigation", "field-commander", "glm-5.1")
        br.activate_scene("nav")
        cfg = br.get_mud_config("nav")
        assert cfg["room_id"] == "nav"
        assert cfg["cartridge"]["name"] == "navigation"
        assert cfg["skin"]["name"] == "field-commander"
        assert cfg["skin"]["formality"] == "NAVAL"
        assert cfg["model"] == "glm-5.1"
        assert cfg["schedule"] == "always"

    def test_config_exposes_cartridge_tools_as_commands(self, br):
        br.build_scene("nav", "navigation", "penn", "glm-5.1")
        br.activate_scene("nav")
        cfg = br.get_mud_config("nav")
        assert cfg["commands"] == [
            "read_compass", "set_course", "adjust_rudder", "check_depth",
        ]

    def test_config_for_unknown_cartridge_has_no_commands(self, br):
        br.build_scene("nav", "no-such-cartridge", "no-such-skin", "glm-5.1")
        br.activate_scene("nav")
        cfg = br.get_mud_config("nav")
        assert cfg["cartridge"] is None
        assert cfg["skin"] is None
        assert cfg["commands"] == []


class TestListings:
    def test_list_cartridges_returns_dicts(self, br):
        listed = br.list_cartridges()
        assert len(listed) == len(DEFAULT_CARTRIDGES)
        assert all("name" in item for item in listed)

    def test_list_skins_returns_name_desc_formality(self, br):
        listed = br.list_skins()
        assert len(listed) == len(DEFAULT_SKINS)
        assert all(set(item) == {"name", "desc", "formality"} for item in listed)

    def test_listing_reflects_new_registrations(self, br):
        br.register_cartridge(bridge.Cartridge(name="extra", description="d"))
        assert len(br.list_cartridges()) == len(DEFAULT_CARTRIDGES) + 1
