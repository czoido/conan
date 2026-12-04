import re
import textwrap
from urllib.parse import urlparse

from conan.test.assets.genconanfile import GenConanfile
from conan.test.utils.tools import TestClient, TestRequester


def test_offline():
    c = TestClient(servers={"default": None}, requester_class=None)
    c.save({"conanfile.py": GenConanfile("pkg", "0.1")})
    c.run("create .")
    c.run("install --requires=pkg/0.1")
    # doesn't fail, install without issues
    assert "Install finished successfully" in c.out


def test_offline_uploaded():
    c = TestClient(default_server_user=True)
    c.save({"conanfile.py": GenConanfile("pkg")})
    c.run("create . --version=0.1")
    c.run("create . --version=0.2")
    c.run("upload * -r=default -c")
    c.run("remove * -c")
    c.run("install --requires=pkg/0.1")
    assert "Install finished successfully" in c.out
    c.servers = {"default": None}
    c.run("install --requires=pkg/0.1")
    assert "Install finished successfully" in c.out
    # Lets make sure the server is broken
    c.run("install --requires=pkg/0.2", assert_error=True)
    assert "ERROR: Package 'pkg/0.2' not resolved" in c.out


def test_offline_build_requires():
    """
    When there are tool-requires that are not installed locally, Conan will try to check
    its existence in the remote, because that package might be needed later. Even if some
    packages can be marked later as "skip" and not fail, that cannot be known a priori, so if the
    package is not in the cache, it will be checked in servers
    https://github.com/conan-io/conan/issues/15339

    Approaches to avoid the WARNING:
    - conan remote disable <remotes>
    - conan install ... -nr (--no-remotes)
    - prepopulate the cache with all tool-requires with `-c:a tools.graph:skip_binaries=False`
    """
    c = TestClient(default_server_user=True)
    c.save({"tool/conanfile.py": GenConanfile("tool", "0.1"),
            "lib/conanfile.py": GenConanfile("pkg", "0.1").with_tool_requires("tool/0.1")})
    c.run("create tool")
    c.run("create lib")
    c.run("upload * -r=default -c")
    c.run("remove * -c")
    c.run("install --requires=pkg/0.1")
    assert "Install finished successfully" in c.out

    class MyHttpRequester(TestRequester):

        def get(self, _, **kwargs):
            from requests.exceptions import ConnectionError
            raise ConnectionError("ALL BAD")

    c.requester_class = MyHttpRequester
    # this will fail
    c.run("install --requires=pkg/0.1", assert_error=True)
    assert "ERROR: Failed checking for binary 'tool/0.1:da39a3ee5e6b4b0d3255bfef95601890afd80709'" \
           in c.out
    # Explicitly telling that no-remotes, works
    c.run("install --requires=pkg/0.1 -nr")
    assert "tool/0.1: WARN" not in c.out
    assert "Install finished successfully" in c.out

    # graph info also breaks
    c.run("graph info --requires=pkg/0.1", assert_error=True)
    assert "ERROR: Failed checking for binary 'tool/0.1:da39a3ee5e6b4b0d3255bfef95601890afd80709'" \
           in c.out

    c.run("graph info --requires=pkg/0.1 -nr")
    assert "tool/0.1: WARN" not in c.out
    assert re.search(r"Skipped build binaries(\s*)tool/0.1", c.out)


def test_proxy_blocks_remote(monkeypatch):
    class ProxyRequester(TestRequester):
        def get(self, _, **kwargs):
            from requests.exceptions import ProxyError
            raise ProxyError("Tunnel connection failed: 403 Forbidden")

    c = TestClient(default_server_user=True, requester_class=ProxyRequester)
    host = urlparse(c.servers["default"].fake_url).hostname
    monkeypatch.delenv("CLAUDE_CODE_REMOTE", raising=False)
    c.run("install --requires=pkg/0.1", assert_error=True)
    assert (f"A proxy refused the connection to {host} (403 Forbidden).\n"
            "If you are behind a firewall or in a sandbox with a list of allowed domains, "
            f"{host} must be allowed there.\nThen try again.") in c.out

    monkeypatch.setenv("CLAUDE_CODE_REMOTE", "true")
    c.run("install --requires=pkg/0.1", assert_error=True)
    assert (f"A proxy refused the connection to {host} (403 Forbidden).\n"
            f"This Claude Code cloud environment does not allow {host}. Add it to Allowed domains "
            "in the environment, or ask the user to add it "
            "(https://code.claude.com/docs/en/errors#host-not-allowed-in-a-cloud-session).\n"
            "Running sessions pick up the change in about a minute.\nThen try again.") in c.out


def test_proxy_blocks_source_download():
    class ProxyRequester(TestRequester):
        def get(self, _, **kwargs):
            from requests.exceptions import ProxyError
            raise ProxyError("Tunnel connection failed: 403 Forbidden")

    c = TestClient(requester_class=ProxyRequester)
    c.save({"conanfile.py": textwrap.dedent("""
        from conan import ConanFile
        from conan.tools.files import get
        class Pkg(ConanFile):
            name = "pkg"
            version = "1.0"
            def source(self):
                get(self, ["https://zlib.net/zlib.tar.gz", "https://mirror.org/zlib.tar.gz"])
        """)})
    c.run("create .", assert_error=True)
    assert "Waiting" not in c.out  # A blocked host is not retried
    assert ("WARN: Could not download from the URL https://zlib.net/zlib.tar.gz: Error downloading "
            "file https://zlib.net/zlib.tar.gz: 'Tunnel connection failed: 403 Forbidden'\n"
            "A proxy refused the connection to zlib.net (403 Forbidden).\n"
            "If you are behind a firewall or in a sandbox with a list of allowed domains, "
            "zlib.net must be allowed there.\n") in c.out
    assert ("ConanException: Error downloading file https://mirror.org/zlib.tar.gz: "
            "'Tunnel connection failed: 403 Forbidden'\n"
            "A proxy refused the connection to mirror.org (403 Forbidden).\n"
            "If you are behind a firewall or in a sandbox with a list of allowed domains, "
            "mirror.org must be allowed there.\n") in c.out
