"""cc-switch 式供应商切换的单测：list/switch 持久化与 profile 配置文件生成。"""
import json
import tempfile
import unittest
from pathlib import Path

from omlx import ModelError
import cc_switch


class CcSwitchState(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory(prefix="natsum-cc-switch-")
        self.root = Path(self._temporary.name)
        self.claude = self.root / "native-sessions" / "identity" / "owner" / "claude"
        self.codex = self.root / "native-sessions" / "identity" / "owner" / "codex"
        self.claude.mkdir(parents=True)
        self.codex.mkdir(parents=True)

    def tearDown(self):
        self._temporary.cleanup()

    def state(self):
        return json.loads(cc_switch.state_file(self.root).read_text())

    def test_default_list_without_state_file(self):
        view = cc_switch.list_state(self.root)
        self.assertEqual([kernel["id"] for kernel in view["kernels"]], ["claude", "codex"])
        for kernel in view["kernels"]:
            self.assertEqual(kernel["selected"], cc_switch.DEFAULT_PROVIDER)
            self.assertEqual(kernel["defaultProvider"], cc_switch.DEFAULT_PROVIDER)
            self.assertEqual([row["id"] for row in kernel["providers"]],
                             [cc_switch.DEFAULT_PROVIDER, cc_switch.OFFICIAL_PROVIDER])
        self.assertEqual(view["relayBaseUrl"], "")
        self.assertFalse(cc_switch.state_file(self.root).exists())

    def test_switch_persists_selection(self):
        view = cc_switch.switch_state(self.root, "codex", cc_switch.OFFICIAL_PROVIDER)
        self.assertEqual(view["kernels"][1]["selected"], "official")
        self.assertEqual(self.state()["selections"], {"claude": "deeksuck-omlx", "codex": "official"})
        self.assertEqual(cc_switch.resolve_target(self.root, "codex"),
                         {"mode": "official", "baseUrl": "", "apiKey": ""})
        # 重新读取同一状态文件，切换必须跨进程可见。
        self.assertEqual(cc_switch.list_state(self.root)["kernels"][1]["selected"], "official")

    def test_switch_validates_kernel_and_provider(self):
        with self.assertRaises(ModelError) as caught:
            cc_switch.switch_state(self.root, "pi", "official")
        self.assertEqual((caught.exception.status, caught.exception.code), (400, "invalid_kernel"))
        with self.assertRaises(ModelError) as caught:
            cc_switch.switch_state(self.root, "claude", "missing")
        self.assertEqual((caught.exception.status, caught.exception.code), (404, "unknown_provider"))

    def test_claude_official_materialization_keeps_foreign_settings(self):
        (self.claude / "settings.json").write_text(json.dumps(
            {"theme": "dark", "env": {"ANTHROPIC_BASE_URL": "http://stale", "ANTHROPIC_AUTH_TOKEN": "old",
                                      "ANTHROPIC_API_KEY": "old", "OTHER": "keep"}}))
        cc_switch.switch_state(self.root, "claude", cc_switch.OFFICIAL_PROVIDER)
        settings = json.loads((self.claude / "settings.json").read_text())
        self.assertEqual(settings["theme"], "dark")
        self.assertEqual(settings["env"], {"OTHER": "keep"})

    def test_claude_relay_materialization_points_at_relay(self):
        cc_switch.switch_state(self.root, "claude", cc_switch.DEFAULT_PROVIDER,
                               relay={"baseUrl": "http://127.0.0.1:8800", "apiKey": "fixture-key"})
        settings = json.loads((self.claude / "settings.json").read_text())
        self.assertEqual(settings["env"]["ANTHROPIC_BASE_URL"], "http://127.0.0.1:8800")
        self.assertEqual(settings["env"]["ANTHROPIC_AUTH_TOKEN"], "fixture-key")
        self.assertEqual(settings["env"]["ANTHROPIC_API_KEY"], "fixture-key")

    def test_claude_relay_without_context_defers_to_runner(self):
        (self.claude / "settings.json").write_text(json.dumps({"env": {"ANTHROPIC_BASE_URL": "http://stale"}}))
        cc_switch.switch_state(self.root, "claude", cc_switch.DEFAULT_PROVIDER)
        # 无稳定中转上下文时保留旧文件；runner 启动时必会以真实值重新物化。
        self.assertEqual(json.loads((self.claude / "settings.json").read_text())["env"]["ANTHROPIC_BASE_URL"],
                         "http://stale")

    def test_codex_relay_materialization_rewrites_managed_keys_only(self):
        (self.codex / "config.toml").write_text(
            'model_provider = "stale"\n[model_providers.stale]\nbase_url = "http://stale"\n'
            '[model_providers.natsum]\nbase_url = "http://stale/v1"\n[other]\nkeep = 1\n')
        cc_switch.switch_state(self.root, "codex", cc_switch.DEFAULT_PROVIDER,
                               relay={"baseUrl": "http://127.0.0.1:8800", "apiKey": ""})
        text = (self.codex / "config.toml").read_text()
        self.assertIn('model_provider = "natsum"', text.splitlines()[0])
        self.assertIn('base_url = "http://127.0.0.1:8800/v1"', text)
        self.assertIn('env_key = "NATSUM_OPENAI_API_KEY"', text)
        self.assertIn('wire_api = "responses"', text)
        self.assertIn("[model_providers.stale]", text)
        self.assertIn("[other]", text)
        self.assertIn("keep = 1", text)
        self.assertEqual(text.count("[model_providers.natsum]"), 1)

    def test_codex_official_materialization_removes_managed_keys(self):
        (self.codex / "config.toml").write_text(
            'model_provider = "natsum"\n[model_providers.natsum]\nbase_url = "http://x/v1"\n'
            '[other]\nkeep = 1\n')
        cc_switch.switch_state(self.root, "codex", cc_switch.OFFICIAL_PROVIDER)
        text = (self.codex / "config.toml").read_text()
        self.assertNotIn("model_provider", text)
        self.assertNotIn("model_providers.natsum", text)
        self.assertIn("[other]", text)
        self.assertIn("keep = 1", text)

    def test_custom_provider_lifecycle(self):
        view = cc_switch.add_custom(self.root, "codex",
                                    {"id": "my-relay", "name": "我的中转", "baseUrl": "http://127.0.0.1:9900/v1/",
                                     "apiKey": "sk-1"})
        self.assertEqual([row["id"] for row in view["kernels"][1]["providers"]],
                         [cc_switch.DEFAULT_PROVIDER, cc_switch.OFFICIAL_PROVIDER, "my-relay"])
        view = cc_switch.switch_state(self.root, "codex", "my-relay")
        self.assertEqual(view["kernels"][1]["selected"], "my-relay")
        self.assertEqual(cc_switch.resolve_target(self.root, "codex"),
                         {"mode": "custom", "baseUrl": "http://127.0.0.1:9900", "apiKey": "sk-1"})
        text = (self.codex / "config.toml").read_text()
        self.assertIn('base_url = "http://127.0.0.1:9900/v1"', text)
        with self.assertRaises(ModelError) as caught:
            cc_switch.add_custom(self.root, "codex", {"id": "my-relay", "name": "重复", "baseUrl": "http://127.0.0.1:1"})
        self.assertEqual((caught.exception.status, caught.exception.code), (409, "duplicate_provider"))
        view = cc_switch.remove_custom(self.root, "codex", "my-relay")
        self.assertEqual(view["kernels"][1]["selected"], cc_switch.DEFAULT_PROVIDER)
        self.assertNotIn("my-relay", [row["id"] for row in view["kernels"][1]["providers"]])

    def test_custom_provider_validation(self):
        for entry, code in (({"id": "Bad Id", "name": "x", "baseUrl": "http://127.0.0.1:1"}, "invalid_provider"),
                            ({"id": "ok", "name": "", "baseUrl": "http://127.0.0.1:1"}, "invalid_provider"),
                            ({"id": "ok", "name": "x", "baseUrl": "ftp://127.0.0.1:1"}, "invalid_provider"),
                            ({"id": "ok", "name": "x", "baseUrl": "http://remote.example.com"}, "invalid_provider"),
                            ({"id": "ok", "name": "x", "baseUrl": "https://remote.example.com"}, None)):
            if code is None:
                cc_switch.add_custom(self.root, "claude", dict(entry, apiKey=""))
                continue
            with self.assertRaises(ModelError) as caught:
                cc_switch.add_custom(self.root, "claude", entry)
            self.assertEqual(caught.exception.code, code)

    def test_corrupt_state_and_stale_selection_fall_back(self):
        cc_switch.state_file(self.root).write_text("{not json")
        with self.assertRaises(ModelError) as caught:
            cc_switch.list_state(self.root)
        self.assertEqual((caught.exception.status, caught.exception.code), (503, "invalid_cc_switch_state"))
        cc_switch.state_file(self.root).write_text(json.dumps(
            {"version": 1, "selections": {"claude": "gone", "codex": "official"}, "custom": {"claude": [], "codex": []}}))
        self.assertEqual(cc_switch.list_state(self.root)["kernels"][0]["selected"], cc_switch.DEFAULT_PROVIDER)
        self.assertEqual(cc_switch.list_state(self.root)["kernels"][1]["selected"], "official")

    def test_actor_native_state_profiles_are_materialized(self):
        # Actor 会话的 profile 位于 <owner>/<kernel>/native-state/<digest>。
        store = self.codex / "native-state" / "digest"
        store.mkdir(parents=True)
        (store / "config.toml").write_text('model_provider = "stale"\n[other]\nkeep = 1\n')
        cc_switch.switch_state(self.root, "codex", cc_switch.DEFAULT_PROVIDER,
                               relay={"baseUrl": "http://127.0.0.1:8800", "apiKey": ""})
        text = (store / "config.toml").read_text()
        self.assertIn('model_provider = "natsum"', text)
        self.assertIn('base_url = "http://127.0.0.1:8800/v1"', text)
        self.assertIn("keep = 1", text)

    def test_relay_context_prefers_deeksuck_then_omlx(self):
        class Bridge:
            def __init__(self, url):
                self.url = url
            def target(self):
                return {"url": self.url + "/"}
            def endpoint(self):
                return {"url": self.url}
        self.assertEqual(cc_switch.relay_context(Bridge("http://127.0.0.1:8800"), None),
                         {"baseUrl": "http://127.0.0.1:8800", "apiKey": ""})
        self.assertEqual(cc_switch.relay_context(None, Bridge("http://127.0.0.1:8000")),
                         {"baseUrl": "http://127.0.0.1:8000", "apiKey": ""})
        self.assertIsNone(cc_switch.relay_context(None, None))

    def test_relay_v1_suffix_is_normalized(self):
        class Bridge:
            def target(self):
                return {"url": "http://127.0.0.1:8800/v1"}
        self.assertEqual(cc_switch.relay_context(Bridge(), None)["baseUrl"], "http://127.0.0.1:8800")


if __name__ == "__main__":
    unittest.main()