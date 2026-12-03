"""2026-11-21 outage: the self-heal timer starts killed containers again.

Every host call (podman, systemctl, the /proc files, the tunnel watch's
HTTP requests) is scripted, so the tests need no server, no containers and
no network.

Author: Xiangzhu Yan
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

_SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "selfheal.py"
_spec = importlib.util.spec_from_file_location("stf_selfheal", _SCRIPT)
assert _spec and _spec.loader
sh: Any = importlib.util.module_from_spec(_spec)
sys.modules["stf_selfheal"] = sh
_spec.loader.exec_module(sh)

NOW = 1_795_300_000
KILLED_AT = NOW - 600
CALM = {
    "/proc/pressure/memory": "some avg10=0.00 avg60=0.00 avg300=0.00 total=1\n"
                             "full avg10=0.00 avg60=0.00 avg300=0.00 total=1\n",
    "/proc/meminfo": "MemTotal: 230000000 kB\nMemAvailable: 85000000 kB\n",
}


class FakeHost:
    """Answers the commands the script runs; tests edit the answers."""

    def __init__(self) -> None:
        self.rows: Dict[str, Dict[str, Any]] = {}
        for name in sh.MANAGED:
            pod = "pod-v3" if name.startswith("stf-v3") else "pod-infra"
            self.add(name, "running", pod=pod)
        self.add("stf-ollama", "exited", exit_code=0, pod="pod-infra")
        self.add("stf-obd-ui", "exited", exit_code=0, pod="pod-infra")
        self.calls: List[List[str]] = []
        self.files = dict(CALM)
        self.ps_fails = False
        self.db_accepts = True
        self.start_fails: set = set()
        self.dead_pids: set = set()
        self.clock = NOW
        self.public: Tuple[Optional[int], str] = (200, "{}")
        self.gateway: Tuple[Optional[int], str] = (200, "ok")
        self.metrics: Optional[Dict[str, int]] = {
            "ha_connections": 4, "total_requests": 100, "request_errors": 0}

    def fetch(self, url: str, timeout: float) -> Tuple[Optional[int], str]:
        if url.endswith("/metrics"):
            if self.metrics is None or not url.startswith(
                    "http://127.0.0.1:20242/"):
                return None, "connection"
            return 200, "# HELP x\n" + "".join(
                f"cloudflared_tunnel_{k} {v}\n"
                for k, v in self.metrics.items())
        if url == sh.GATEWAY_HEALTH:
            return self.gateway
        assert url == "https://site.test/v3/health"
        return self.public

    def restarts(self) -> int:
        return sum(1 for c in self.calls
                   if c == ["systemctl", "--user", "restart", "cloudflared"])

    def add(self, name: str, state: str, exit_code: int = 0,
            exited_at: int = KILLED_AT, pod: str = "") -> None:
        self.rows[name] = {"Names": [name], "State": state,
                           "ExitCode": exit_code, "ExitedAt": exited_at,
                           "Pod": pod, "Pid": 1000 + len(self.rows)}

    def kill(self, *names: str, exit_code: int = 137,
             exited_at: int = KILLED_AT) -> None:
        for name in names:
            self.rows[name].update(State="exited", ExitCode=exit_code,
                                   ExitedAt=exited_at)

    def run(self, cmd: Sequence[str]) -> Tuple[int, str]:
        cmd = list(cmd)
        self.calls.append(cmd)
        if cmd[:2] == ["podman", "ps"]:
            if self.ps_fails:
                return 125, ""
            return 0, json.dumps(list(self.rows.values()))
        if cmd[:2] == ["podman", "start"]:
            name = cmd[2]
            if name in self.start_fails:
                return 125, ""
            self.rows[name]["State"] = "running"
            if name == "stf-diagnostic-api":  # podman starts its dependency
                self.rows["stf-ollama"]["State"] = "running"
            return 0, name
        if cmd[:2] == ["podman", "stop"]:
            row = self.rows[cmd[-1]]
            ghost = row["Pid"] in self.dead_pids
            row.update(State="exited", ExitCode=-1 if ghost else 0,
                       ExitedAt=self.clock)
            return 0, cmd[-1]
        if cmd[:2] == ["podman", "exec"]:
            return (0 if self.db_accepts else 2), ""
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            return 0, "active\n"
        if cmd[:3] == ["systemctl", "--user", "restart"]:
            return 0, ""
        raise AssertionError(f"unexpected command: {cmd}")

    def read(self, path: str) -> Optional[str]:
        return self.files.get(path)

    def started(self) -> List[str]:
        return [c[2] for c in self.calls if c[:2] == ["podman", "start"]]

    def stopped(self) -> List[str]:
        return [c[-1] for c in self.calls if c[:2] == ["podman", "stop"]]


def _pass(host: FakeHost, tmp_path: pathlib.Path, now: int = NOW) -> str:
    host.clock = now
    return sh.run_pass(tmp_path, run=host.run, read=host.read, now=now,
                       sleep=lambda _s: None,
                       alive=lambda pid: pid not in host.dead_pids,
                       fetch=host.fetch, public_url="https://site.test")


def _tunnel(tmp_path: pathlib.Path) -> List[dict]:
    path = tmp_path / "tunnel.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def _log(tmp_path: pathlib.Path) -> List[dict]:
    path = tmp_path / "selfheal.jsonl"
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]


def test_nothing_is_started_when_everything_runs(tmp_path: pathlib.Path) -> None:
    """A healthy server gets no podman start and no log line."""
    host = FakeHost()

    result = _pass(host, tmp_path)

    assert result == "ok"
    assert host.started() == [] and host.stopped() == []
    assert _log(tmp_path) == []


def test_the_outage_is_healed_in_order_and_ollama_stays_off(
    tmp_path: pathlib.Path,
) -> None:
    """The 2026-11-21 state: all six killed.  They start in order, and the
    Ollama dependency that had been stopped on purpose is stopped again."""
    host = FakeHost()
    host.kill("stf-postgres", "stf-diagnostic-api", "stf-nginx",
              "stf-v3-api", "stf-v3-frontend")
    host.kill("stf-v3-worker", exit_code=1)

    result = _pass(host, tmp_path)

    assert result == "healed"
    assert host.started() == list(sh.MANAGED)
    assert host.stopped() == ["stf-ollama"]
    assert host.rows["stf-ollama"]["State"] == "exited"
    assert host.rows["stf-obd-ui"]["State"] == "exited"
    actions = [(a["action"], a["container"]) for a in _log(tmp_path)]
    assert ("stopped_dependency", "stf-ollama") in actions
    assert actions.count(("started", "stf-postgres")) == 1
    # the next quiet pass records that things are back to normal, once
    assert _pass(host, tmp_path, NOW + 120) == "ok"
    assert _pass(host, tmp_path, NOW + 240) == "ok"
    assert [a["action"] for a in _log(tmp_path)].count("back_to_normal") == 1


def test_a_container_stopped_on_purpose_is_left_alone(
    tmp_path: pathlib.Path,
) -> None:
    """Exit code 0 means somebody stopped it: never restarted."""
    host = FakeHost()
    host.kill("stf-v3-frontend", exit_code=0)

    assert _pass(host, tmp_path) == "ok"
    assert host.started() == []


def test_a_fresh_exit_waits_for_the_grace_period(tmp_path: pathlib.Path) -> None:
    """A container that just exited (deploy, podman's own restart) is not
    touched until it has been down for the grace period."""
    host = FakeHost()
    host.kill("stf-v3-api", exited_at=NOW - 60)

    assert _pass(host, tmp_path) == "ok"
    assert host.started() == []
    assert _pass(host, tmp_path, NOW + sh.GRACE_S) == "healed"
    assert host.started() == ["stf-v3-api"]


def test_nothing_is_started_while_memory_is_short(tmp_path: pathlib.Path) -> None:
    """Under memory pressure a start would be killed again: wait, and log
    the wait once, not on every pass."""
    host = FakeHost()
    host.kill("stf-nginx")
    host.files["/proc/pressure/memory"] = (
        "some avg10=60.00 avg60=55.00 avg300=40.00 total=1\n"
        "full avg10=42.50 avg60=40.00 avg300=30.00 total=1\n")

    assert _pass(host, tmp_path) == "waiting_memory"
    assert _pass(host, tmp_path, NOW + 120) == "waiting_memory"
    assert host.started() == []
    assert [a["action"] for a in _log(tmp_path)] == ["waiting_memory"]

    host.files["/proc/pressure/memory"] = CALM["/proc/pressure/memory"]
    host.files["/proc/meminfo"] = "MemAvailable: 2000000 kB\n"
    assert _pass(host, tmp_path, NOW + 240) == "waiting_memory"

    host.files = dict(CALM)
    assert _pass(host, tmp_path, NOW + 360) == "healed"
    assert host.started() == ["stf-nginx"]


def test_a_container_that_keeps_dying_is_capped_per_hour(
    tmp_path: pathlib.Path,
) -> None:
    """At most MAX_STARTS starts an hour for one container."""
    host = FakeHost()
    for i in range(sh.MAX_STARTS):
        host.kill("stf-v3-worker", exit_code=1)
        assert _pass(host, tmp_path, NOW + i * 300) == "healed"
    host.kill("stf-v3-worker", exit_code=1)

    assert _pass(host, tmp_path, NOW + 1200) == "capped"
    assert len(host.started()) == sh.MAX_STARTS
    # an hour after the first start the window has moved on
    assert _pass(host, tmp_path, NOW + sh.WINDOW_S + 1) == "healed"


def test_pause_stops_all_action_until_resume(tmp_path: pathlib.Path) -> None:
    """The pause flag is for maintenance: nothing starts while it is set."""
    host = FakeHost()
    host.kill("stf-v3-api")
    sh.pause(tmp_path, "rollback drill", now=NOW)

    assert _pass(host, tmp_path) == "paused"
    assert host.started() == []
    assert "PAUSED" in sh.status(tmp_path) and "rollback drill" in sh.status(tmp_path)
    assert sh.resume(tmp_path) is True and sh.resume(tmp_path) is False
    assert _pass(host, tmp_path, NOW + 120) == "healed"


def test_database_clients_wait_until_postgres_answers(
    tmp_path: pathlib.Path,
) -> None:
    """When Postgres cannot be started, the containers that need it wait;
    the gateway and the frontend are still brought back."""
    host = FakeHost()
    host.kill(*sh.MANAGED)
    host.start_fails = {"stf-postgres"}

    result = _pass(host, tmp_path)

    assert result == "partial"
    # attempted: Postgres (failed), then only the two that need no database
    assert host.started() == ["stf-postgres", "stf-nginx", "stf-v3-frontend"]
    log = _log(tmp_path)
    assert ("start_failed", "stf-postgres") in [
        (a["action"], a["container"]) for a in log]
    waiting = sorted(a["container"] for a in log if a["action"] == "waiting_db")
    assert waiting == sorted(sh.NEEDS_DB)


def test_postgres_that_never_gets_ready_blocks_its_clients(
    tmp_path: pathlib.Path,
) -> None:
    """Postgres started but still recovering: clients wait for a later pass."""
    host = FakeHost()
    host.kill("stf-postgres", "stf-v3-api")
    host.db_accepts = False

    assert _pass(host, tmp_path) == "partial"
    assert host.started() == ["stf-postgres"]
    assert "db_not_ready" in [a["action"] for a in _log(tmp_path)]


def test_podman_failure_is_recorded_not_raised(tmp_path: pathlib.Path) -> None:
    """Under pressure podman itself fails: record it and try next time."""
    host = FakeHost()
    host.ps_fails = True

    assert _pass(host, tmp_path) == "podman_unavailable"
    assert "podman_unavailable" in sh.status(tmp_path)


def test_a_killed_dependency_is_kept_running(tmp_path: pathlib.Path) -> None:
    """A dependency that was itself killed (non-zero exit) was running
    before the outage, so it stays up after its dependant starts it."""
    host = FakeHost()
    host.kill("stf-diagnostic-api", "stf-ollama")

    assert _pass(host, tmp_path) == "healed"
    assert host.stopped() == []
    assert host.rows["stf-ollama"]["State"] == "running"
    assert ("kept_dependency", "stf-ollama") in [
        (a["action"], a["container"]) for a in _log(tmp_path)]


def test_containers_of_other_pods_are_never_stopped(tmp_path: pathlib.Path) -> None:
    """A container in another pod that happens to start meanwhile (the
    on-demand model) is not ours to stop."""
    host = FakeHost()
    host.add("stf-vllm", "exited", exit_code=0, pod="pod-llm")
    host.kill("stf-nginx")
    real_run = host.run

    def run(cmd: Sequence[str]) -> Tuple[int, str]:
        if list(cmd[:2]) == ["podman", "start"]:
            host.rows["stf-vllm"]["State"] = "running"
        return real_run(cmd)

    result = sh.run_pass(tmp_path, run=run, read=host.read, now=NOW,
                         sleep=lambda _s: None, alive=lambda _pid: True,
                         fetch=host.fetch, public_url="https://site.test")

    assert result == "healed"
    assert host.stopped() == []


def test_state_files_are_world_readable_not_writable(
    tmp_path: pathlib.Path,
) -> None:
    """The status directory is shared read-only with collaborators (#272):
    files are 644 whatever the caller's umask."""
    import os

    host = FakeHost()
    host.kill("stf-nginx")
    old = os.umask(0o002)
    try:
        _pass(host, tmp_path)
    finally:
        os.umask(old)

    if os.name == "posix":
        for name in ("selfheal.json", "selfheal.jsonl"):
            assert (tmp_path / name).stat().st_mode & 0o777 == 0o644


def test_a_container_podman_still_calls_running_is_noticed(
    tmp_path: pathlib.Path,
) -> None:
    """Found in the server drill: when conmon is killed together with the
    container, podman keeps saying "running" for a process that is gone.
    The pass makes podman notice, then starts it after the grace period."""
    host = FakeHost()
    host.dead_pids = {host.rows["stf-v3-frontend"]["Pid"]}

    assert _pass(host, tmp_path) == "ok"
    assert host.stopped() == ["stf-v3-frontend"] and host.started() == []
    assert host.rows["stf-v3-frontend"]["ExitCode"] == -1
    assert [a["action"] for a in _log(tmp_path)] == ["marked_dead"]

    assert _pass(host, tmp_path, NOW + sh.GRACE_S) == "healed"
    assert host.started() == ["stf-v3-frontend"]


def test_every_pass_records_the_tunnel(tmp_path: pathlib.Path) -> None:
    """2026-12-02: nothing recorded where requests were lost.  Each pass
    now writes the unit state, the counters with their change since the
    last pass, and the answers of the local gateway and the public
    address; a healthy tunnel is never restarted."""
    host = FakeHost()

    _pass(host, tmp_path)
    host.metrics = {"ha_connections": 4, "total_requests": 130,
                    "request_errors": 2}
    result = _pass(host, tmp_path, NOW + 120)

    first, second = _tunnel(tmp_path)
    assert result == "ok" and host.restarts() == 0 and _log(tmp_path) == []
    assert first["unit"] == "active" and first["connections"] == 4
    assert first["gateway"] == "ok" and first["public"] == "ok"
    assert "requests_delta" not in first
    assert second["requests_delta"] == 30 and second["errors_delta"] == 2
    assert "tunnel: unit=active gateway=ok public=ok" in sh.status(tmp_path)


def test_a_stuck_tunnel_is_restarted_once_an_hour(
        tmp_path: pathlib.Path) -> None:
    """The public address fails while the local gateway is fine: after
    three passes in a row cloudflared is restarted, and not again within
    the hour; recovery is written down."""
    host = FakeHost()
    host.public = (None, "timeout")

    for i in range(5):
        _pass(host, tmp_path, NOW + 120 * i)
    assert host.restarts() == 1
    assert "PUBLIC ADDRESS FAILING for 5 passes" in sh.status(tmp_path)
    host.public = (200, "{}")
    _pass(host, tmp_path, NOW + 600)

    actions = [a["action"] for a in _log(tmp_path)]
    assert actions == ["public_unreachable", "tunnel_restarted", "public_back"]
    assert _log(tmp_path)[0]["how"] == "timeout"
    assert [r.get("restarted") for r in _tunnel(tmp_path)][2] is True


def test_the_tunnel_is_left_alone_when_the_cause_is_local_or_paused(
        tmp_path: pathlib.Path) -> None:
    """A dead local gateway is not the tunnel's fault, and a paused script
    only records: neither restarts cloudflared."""
    host = FakeHost()
    host.public, host.gateway = (502, ""), (None, "connection")
    for i in range(4):
        _pass(host, tmp_path, NOW + 120 * i)
    assert host.restarts() == 0
    assert _tunnel(tmp_path)[-1]["public"] == "http_502"

    host.gateway = (200, "ok")
    sh.pause(tmp_path, "maintenance", now=NOW + 500)
    assert _pass(host, tmp_path, NOW + 600) == "paused"
    assert host.restarts() == 0 and len(_tunnel(tmp_path)) == 5


def test_missing_metrics_and_a_long_log_are_handled(
        tmp_path: pathlib.Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """When cloudflared's counters cannot be read the line simply has
    none, and the log keeps only its newest lines."""
    monkeypatch.setattr(sh, "TUNNEL_LOG_KEEP", 3)
    host = FakeHost()
    host.metrics = None

    for i in range(8):
        _pass(host, tmp_path, NOW + 120 * i)

    rows = _tunnel(tmp_path)
    assert "connections" not in rows[-1] and rows[-1]["public"] == "ok"
    assert 3 <= len(rows) <= 6
