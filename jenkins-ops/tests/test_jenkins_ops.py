"""Regression tests for Jenkins session crumbs and freestyle updates."""

import importlib.util
from pathlib import Path
from unittest.mock import patch
import xml.etree.ElementTree as ET


MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts/jenkins_ops.py"
SPEC = importlib.util.spec_from_file_location("jenkins_ops_under_test", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


class FakeResponse:
    def __init__(self, status_code=200, *, payload=None, text="", headers=None, content=b""):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = text
        self.headers = headers or {}
        self.content = content

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    instances = []

    def __init__(self):
        self.crumb_cookie = False
        self.posts = []
        self.config_xml = b"""
<project>
  <description>keep me</description>
  <builders><hudson.tasks.Shell><command>old</command></hudson.tasks.Shell></builders>
</project>
"""
        self.__class__.instances.append(self)

    def get(self, url, **_kwargs):
        if url.endswith("/crumbIssuer/api/json"):
            self.crumb_cookie = True
            return FakeResponse(
                payload={"crumbRequestField": "Jenkins-Crumb", "crumb": "abc"}
            )
        if url.endswith("/config.xml"):
            return FakeResponse(content=self.config_xml, text=self.config_xml.decode())
        raise AssertionError(f"unexpected GET {url}")

    def post(self, url, *, data=None, headers=None, **_kwargs):
        self.posts.append((url, data, headers or {}))
        if not self.crumb_cookie or (headers or {}).get("Jenkins-Crumb") != "abc":
            return FakeResponse(status_code=403)
        if url.endswith("/build"):
            return FakeResponse(
                status_code=201,
                headers={"Location": "http://jenkins/queue/item/7/"},
            )
        if url.endswith("/config.xml"):
            return FakeResponse(status_code=200)
        raise AssertionError(f"unexpected POST {url}")


def test_fire_reuses_crumb_session_cookie():
    FakeSession.instances.clear()
    with patch("requests.Session", FakeSession):
        ops = MODULE.JenkinsOps(url="http://jenkins", user="admin", password="secret")
        result = ops.fire("sdk-release")

    assert result["queue_id"] == 7
    assert len(FakeSession.instances) == 1
    assert FakeSession.instances[0].crumb_cookie is True


def test_update_shell_preserves_freestyle_job_type_and_other_fields():
    FakeSession.instances.clear()
    with patch("requests.Session", FakeSession):
        ops = MODULE.JenkinsOps(url="http://jenkins", user="admin", password="secret")
        assert ops.update_shell_command("sdk-release", "#!/bin/bash\nset -e") is True

    posted = FakeSession.instances[0].posts[-1][1]
    root = ET.fromstring(posted)
    assert root.tag == "project"
    assert root.findtext("description") == "keep me"
    assert root.findtext(".//hudson.tasks.Shell/command") == "#!/bin/bash\nset -e"
