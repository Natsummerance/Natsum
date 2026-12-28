"""发布接口回归。仅访问临时目录，绝不启动真实更新或 LaunchAgent。"""
import hashlib
import json
import sqlite3
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import update_agent as agent


class DesktopUpdate(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="natsum-release-"))).resolve()
        self.work = self.root / "updates/release-test"
        self.work.mkdir(parents=True)
        self.payload = b"natsum test image"
        self.digest = hashlib.sha256(self.payload).hexdigest()
        self.name = "Natsum-0.2.19-macOS-x64.dmg"
        self.url = agent.RELEASES + "/download/v0.2.19/" + self.name
        self.catalog = dict(repository_url=agent.RELEASES.removesuffix("/releases"),
                            releases_url=agent.RELEASES, version="0.2.20", assets=[dict(
                                name=self.name, version="0.2.19", bytes=len(self.payload), sha256=self.digest,
                                mirror_url="/downloads/natsum/"+self.name, github_url=self.url)])
        self.enterContext(patch.object(agent.os, "uname", create=True, return_value=SimpleNamespace(machine="x86_64")))
        self.commands = self.enterContext(patch.object(agent, "_command", return_value=b""))

    def test_intel_target_and_signature(self):
        agent._signature(self.root)
        self.assertIn("x86_64", self.commands.call_args.args[0])
        release = agent._mirror_release(self.catalog, "0.2.18")
        self.assertEqual(release[:2], ("0.2.19", self.name))
        self.assertIsNone(agent._mirror_release(self.catalog, "0.2.19"))
        self.assertIsNone(agent._mirror_release(self.catalog, "0.2.22"))
        for bad in (dict(name=self.name.replace("x64", "arm64")), dict(sha256="a"),
                    dict(mirror_url="//other.invalid"), dict(github_url=self.url + "?other"),
                    dict(bytes=0), dict(version="0.2.19-beta")):
            row = dict(self.catalog["assets"][0], **bad)
            with self.assertRaises(ValueError):
                agent._mirror_release(dict(self.catalog, assets=[row]), "0.2.18")

    def test_403_uses_matching_mirror_and_official_checksums(self):
        calls = []

        def get(url, path, limit):
            calls.append(url)
            if url == agent.LATEST:
                raise subprocess.CalledProcessError(22, "curl")
            if url == agent.MIRROR_CATALOG:
                path.write_text(json.dumps(self.catalog))
            elif url == agent.RELEASES + "/download/v0.2.19/SHA256SUMS.txt":
                path.write_text(self.digest+"  "+self.name+"\n")
            elif url == agent.MIRROR+"/downloads/natsum/"+self.name:
                path.write_bytes(self.payload)
            else:
                self.fail("Unexpected URL " + url)

        with patch.object(agent, "_download", side_effect=get):
            version, name, assets = agent._latest(self.work, "0.2.18")
            self.assertEqual(version, "0.2.19")
            self.assertEqual(agent._artifact(self.work, name, assets).read_bytes(), self.payload)
            self.assertEqual(len(calls), 4)
            saved = self.root / "updates/installers" / self.name
            saved.parent.mkdir()
            saved.write_bytes(self.payload)
            calls.clear()
            self.assertEqual(agent._artifact(self.work, name, assets, saved).read_bytes(), self.payload)
            self.assertEqual(calls, [agent.RELEASES + "/download/v0.2.19/SHA256SUMS.txt"])
            prior, self.digest = self.digest, "0"*64
            with self.assertRaises(ValueError):
                agent._artifact(self.work, name, assets, saved)
            self.assertEqual(hashlib.sha256(saved.read_bytes()).hexdigest(), prior)

    def test_busy_or_disabled_skips_the_network(self):
        source = agent.APP / "Contents/Resources/core.zip" / agent.SERVICE / "update_agent.py"
        self.enterContext(patch.object(agent, "__file__", str(source)))
        self.enterContext(patch.object(agent, "_installed_root", return_value=self.root))
        self.enterContext(patch.object(agent, "_bundle", return_value=("0.2.18", 30)))
        network = self.enterContext(patch.object(agent, "_latest", return_value=None))
        running = self.enterContext(patch.object(agent, "_running", return_value=False))
        agent.run()
        (self.root / "process.json").write_text(json.dumps({"workspace":"/fixture"}))
        db = sqlite3.connect(self.root / "natsum.sqlite")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE workspace_preferences(workspace TEXT PRIMARY KEY,revision INTEGER,body TEXT)")
        db.execute("INSERT INTO workspace_preferences VALUES('/fixture',1,?)",
                   (json.dumps({"gloom.autoDownloadAndInstallUpdates":False}),))
        db.execute("INSERT INTO workspace_preferences VALUES('/other',1,?)",
                   (json.dumps({"gloom.autoDownloadAndInstallUpdates":True}),))
        db.commit()
        agent.run()
        db.execute("UPDATE workspace_preferences SET body=? WHERE workspace='/fixture'",
                   (json.dumps({"gloom.autoDownloadAndInstallUpdates":True,
                                "gloom.skippedElectronUpdateVersions":{"stable":"0.2.19"}}),))
        db.commit()
        running.return_value = True
        agent.run()
        network.assert_not_called()
        running.return_value = False
        network.return_value = ("0.2.19", self.name, {})
        with patch.object(agent, "_artifact") as artifact:
            agent.run()
            network.assert_called_once()
            artifact.assert_not_called()
