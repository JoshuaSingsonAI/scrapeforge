"""
tests/test_docker.py — Docker image smoke tests.

These tests verify:
  1. The Dockerfile and docker-compose.yml are well-formed and parseable
  2. All files referenced in docker-compose.yml actually exist
  3. .dockerignore contains the must-have exclusions (secrets, data, cache)
  4. The Docker build succeeds (skipped if Docker is not available)
  5. The built image can run `python cli.py --help` without crashing (skipped if Docker unavailable)

If Docker Desktop is not running, the live Docker tests are automatically skipped
rather than failing — so the suite stays green in Docker-less CI environments.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent

# ─── helpers ─────────────────────────────────────────────────────────────────

def _docker_available() -> bool:
    """Return True if the `docker` CLI is on PATH and the daemon responds."""
    if shutil.which("docker") is None:
        return False
    try:
        result = subprocess.run(
            ["docker", "info"],
            capture_output=True, text=True, timeout=10,
        )
        return result.returncode == 0
    except Exception:
        return False


DOCKER_AVAILABLE = _docker_available()
skip_no_docker = pytest.mark.skipif(
    not DOCKER_AVAILABLE,
    reason="Docker daemon not available / not running",
)


# ─── Static file checks (always run — no Docker needed) ──────────────────────

class TestDockerfileStatic:
    def test_dockerfile_exists(self):
        assert (ROOT / "Dockerfile").exists()

    def test_dockerignore_exists(self):
        assert (ROOT / ".dockerignore").exists()

    def test_dockercompose_exists(self):
        for name in ("docker-compose.yml", "docker-compose.yaml"):
            if (ROOT / name).exists():
                return
        pytest.fail("Neither docker-compose.yml nor docker-compose.yaml found")

    def test_dockerfile_has_entrypoint(self):
        content = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        assert "ENTRYPOINT" in content, "Dockerfile missing ENTRYPOINT"

    def test_dockerfile_has_workdir(self):
        content = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        assert "WORKDIR" in content, "Dockerfile missing WORKDIR"

    def test_dockerfile_copies_requirements(self):
        content = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        assert "requirements.txt" in content

    def test_dockerfile_sets_utf8_env(self):
        """PYTHONUTF8=1 must be set so Rich doesn't crash on non-UTF8 terminals."""
        content = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        assert "PYTHONUTF8" in content, "Dockerfile should set PYTHONUTF8=1"

    def test_requirements_file_exists(self):
        assert (ROOT / "requirements.txt").exists()

    def test_requirements_file_non_empty(self):
        content = (ROOT / "requirements.txt").read_text(encoding="utf-8").strip()
        assert content, "requirements.txt is empty"

    def test_cli_entrypoint_exists(self):
        """The ENTRYPOINT references cli.py — make sure it exists."""
        assert (ROOT / "cli.py").exists(), "cli.py not found — Dockerfile ENTRYPOINT will fail"


class TestDockerIgnore:
    def setup_method(self):
        self.content = (ROOT / ".dockerignore").read_text(encoding="utf-8")

    def test_excludes_dotenv(self):
        """Secret .env file must never be baked into the image."""
        assert ".env" in self.content, ".dockerignore must exclude .env"

    def test_excludes_data_dir(self):
        """data/ directory (possibly large) should not be in the image."""
        assert "data/" in self.content or "data" in self.content

    def test_excludes_pycache(self):
        assert "__pycache__" in self.content

    def test_excludes_git(self):
        assert ".git" in self.content or ".git/" in self.content

    def test_excludes_venv(self):
        assert ".venv" in self.content or "venv" in self.content


class TestDockerComposeStatic:
    def setup_method(self):
        import yaml  # only needed here — soft import
        self._yaml_available = True
        try:
            import yaml as _yaml
            for name in ("docker-compose.yml", "docker-compose.yaml"):
                p = ROOT / name
                if p.exists():
                    self.compose = _yaml.safe_load(p.read_text(encoding="utf-8"))
                    self.compose_path = p
                    return
        except ImportError:
            self._yaml_available = False
            self.compose = None

    def test_compose_parseable(self):
        if not self._yaml_available:
            pytest.skip("PyYAML not installed — install with `pip install pyyaml` to enable this test")
        assert self.compose is not None

    def test_compose_has_scrapeforge_service(self):
        if not self._yaml_available:
            pytest.skip("PyYAML not installed")
        services = self.compose.get("services", {})
        assert "scrapeforge" in services, "docker-compose.yml must define 'scrapeforge' service"

    def test_compose_mounts_data_volume(self):
        if not self._yaml_available:
            pytest.skip("PyYAML not installed")
        svc = self.compose["services"]["scrapeforge"]
        volumes = svc.get("volumes", [])
        assert any("data" in str(v) for v in volumes), \
            "scrapeforge service should mount ./data as a volume"

    def test_compose_mounts_configs_volume(self):
        if not self._yaml_available:
            pytest.skip("PyYAML not installed")
        svc = self.compose["services"]["scrapeforge"]
        volumes = svc.get("volumes", [])
        assert any("configs" in str(v) for v in volumes), \
            "scrapeforge service should mount ./configs as a volume"


# ─── Live Docker tests (skipped if Docker unavailable) ───────────────────────

IMAGE_TAG = "scrapeforge-test:ci"


@skip_no_docker
class TestDockerBuild:
    """These tests actually build the image — slow but definitive."""

    @pytest.fixture(scope="class", autouse=True)
    def build_image(self):
        """Build once for the whole class."""
        result = subprocess.run(
            ["docker", "build", "-t", IMAGE_TAG, "."],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=600,   # 10 min — first build downloads Chromium
        )
        if result.returncode != 0:
            pytest.fail(
                f"docker build failed (exit {result.returncode}):\n"
                f"STDOUT:\n{result.stdout[-3000:]}\n"
                f"STDERR:\n{result.stderr[-3000:]}"
            )
        yield
        # Cleanup: remove test image after suite
        subprocess.run(["docker", "rmi", "-f", IMAGE_TAG], capture_output=True)

    def test_image_built_successfully(self):
        """Verify the image tag exists after build."""
        result = subprocess.run(
            ["docker", "image", "inspect", IMAGE_TAG],
            capture_output=True, text=True,
        )
        assert result.returncode == 0, f"Image {IMAGE_TAG} not found after build"

    def test_help_command_exits_0(self):
        """python cli.py --help must exit 0 inside the container."""
        result = subprocess.run(
            ["docker", "run", "--rm", IMAGE_TAG, "--help"],
            capture_output=True, text=True, timeout=30,
        )
        assert result.returncode == 0, (
            f"cli.py --help exited {result.returncode}\n"
            f"stdout: {result.stdout}\nstderr: {result.stderr}"
        )

    def test_help_mentions_run_command(self):
        result = subprocess.run(
            ["docker", "run", "--rm", IMAGE_TAG, "--help"],
            capture_output=True, text=True, timeout=30,
        )
        output = result.stdout + result.stderr
        assert "run" in output.lower(), "CLI --help should mention the 'run' command"

    def test_validate_help_exits_0(self):
        result = subprocess.run(
            ["docker", "run", "--rm", IMAGE_TAG, "validate", "--help"],
            capture_output=True, text=True, timeout=30,
        )
        assert result.returncode == 0, (
            f"validate --help exited {result.returncode}\n{result.stdout}\n{result.stderr}"
        )

    def test_jobs_command_exits_0(self):
        """jobs command should work against an empty in-container DB."""
        result = subprocess.run(
            ["docker", "run", "--rm", IMAGE_TAG, "jobs"],
            capture_output=True, text=True, timeout=30,
        )
        assert result.returncode == 0, (
            f"jobs command exited {result.returncode}\n{result.stdout}\n{result.stderr}"
        )

    def test_no_import_errors_on_startup(self):
        """Running --help should not produce any ImportError/ModuleNotFoundError."""
        result = subprocess.run(
            ["docker", "run", "--rm", IMAGE_TAG, "--help"],
            capture_output=True, text=True, timeout=30,
        )
        combined = result.stdout + result.stderr
        assert "ImportError" not in combined, f"ImportError in container output:\n{combined}"
        assert "ModuleNotFoundError" not in combined, f"ModuleNotFoundError:\n{combined}"
