"""The launcher, llama-server handling and the diagnostics (SPEC "Companion": Launcher, Diagnostics; D-37)."""
import os
import sys
from pathlib import Path

import numpy as np
import pytest

from lorebook import config as cfgmod
from lorebook import doctor, llamaserver, logs, screens
from lorebook.mockllm import MockLLM
from lorebook.protocol import GameState, Mode, crc32, encode
from lorebook.signal import layout, signal_colours
from lorebook.wizard import Console, Wizard, clean_path

POSIX = os.name != "nt"
ONE_MONITOR = [{"index": 1, "left": 0, "top": 0, "width": 2560, "height": 1440}]


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """Settings, logs and the pid file in a temp folder; the repo's data folder out of reach."""
    h = tmp_path / "home"
    monkeypatch.setattr(cfgmod, "HOME", h)
    monkeypatch.setattr(cfgmod, "REPO", tmp_path / "repo")
    (tmp_path / "repo" / "companion").mkdir(parents=True)
    return h


def big(path: Path, size: int = 30_000_000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.truncate(size)  # sparse: big on paper, no disk used
    return path


def scripted(answers):
    out: list[str] = []
    it = iter(answers)
    return Console(lambda prompt: (out.append(prompt), next(it))[1], out.append), out


# ---- config ------------------------------------------------------------------------------

def test_config_keeps_server_section(tmp_path):
    cfg = cfgmod.Config()
    cfg.server.exe = r"G:\dev\llama.cpp\llama-server.exe"
    cfg.server.gpu_layers = 24
    cfg.server.reasoning_off = False
    path = cfgmod.save(cfg, tmp_path / "config.toml")
    back = cfgmod.load(path)
    assert back.server.exe == cfg.server.exe and back.server.gpu_layers == 24 and back.server.reasoning_off is False
    cfgmod.save(back, path)
    assert (tmp_path / "config.toml.bak").exists()


# ---- finding llama-server and models ------------------------------------------------------

def test_find_exe_and_models(tmp_path):
    exe = tmp_path / "dev" / "llama.cpp" / "build" / "bin" / "llama-server"
    exe.parent.mkdir(parents=True)
    exe.write_text("x")
    assert llamaserver.find_exe(roots=[tmp_path / "dev"]) == [exe]
    assert llamaserver.find_exe([exe.parent], roots=[]) == [exe]

    models = tmp_path / "models"
    gemma = big(models / "gemma" / "gemma-4-E4B-it-Q4_0.gguf")
    proj = big(models / "gemma" / "mmproj-gemma-4-E4B-it-f16.gguf")
    qwen = big(models / "Qwen2.5-Coder-7B-Instruct-Q4_K_M.gguf")
    (models / "stub.gguf").write_bytes(b"GGUF")  # an unfinished download
    hub = models / "hub" / "models--x--y" / "snapshots" / "abc"
    hub.mkdir(parents=True)
    if POSIX:
        (hub / "ghost.gguf").symlink_to(models / "hub" / "blobs" / "missing")  # pointer to a missing blob
    found = llamaserver.find_models([models])
    assert [g.path for g in found] == [gemma, qwen, proj]  # recommended first, projectors last
    assert llamaserver.pair_mmproj(gemma, found) == proj
    assert llamaserver.pair_mmproj(qwen, found) is None  # no projector beside it, and no name in common


def test_build_command_and_missing_files(tmp_path):
    s = cfgmod.Server(exe="llama-server", model="m.gguf", mmproj="p.gguf", port=8081, gpu_layers=24,
                      extra_args="--flash-attn on")
    cmd = llamaserver.build_command(s)
    assert cmd[:5] == ["llama-server", "-m", "m.gguf", "--mmproj", "p.gguf"]
    assert ["--port", "8081"] == cmd[cmd.index("--port"):cmd.index("--port") + 2]
    assert ["-ngl", "24"] == cmd[cmd.index("-ngl"):cmd.index("-ngl") + 2]
    assert cmd[-4:] == ["--reasoning", "off", "--flash-attn", "on"]
    assert "--reasoning" not in llamaserver.build_command(cfgmod.Server(exe="x", model="m", reasoning_off=False))
    problems = llamaserver.missing_files(cfgmod.Server(exe=str(tmp_path / "nope"), model=str(tmp_path / "m.gguf")))
    assert len(problems) == 2 and "Run setup" in problems[0]


@pytest.mark.parametrize("line, word", [
    ("ggml_vulkan: Device memory allocation of size 123 failed: ErrorOutOfDeviceMemory", "ran out of memory"),
    ("couldn't bind HTTP server socket, hostname: 127.0.0.1, port: 8080", "port"),
    ("error: invalid argument: --reasoning", "too old"),
    ("llama_model_load: error loading model: invalid magic", "didn't load"),
    ("clip_model_load: failed to load mmproj", "projector"),
])
def test_log_diagnosis(line, word):
    hints = llamaserver.diagnose_log("some output\n" + line + "\nmore")
    assert hints and word in hints[0]
    assert llamaserver.diagnose_log("all fine") == []


FAKE_SERVER = r'''
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
port = int(sys.argv[sys.argv.index("--port") + 1])
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404); self.end_headers(); self.wfile.write(b"{}")
print("main: server is listening", flush=True)
HTTPServer(("127.0.0.1", port), H).serve_forever()
'''


def free_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(not POSIX, reason="fake llama-server is a shell script")
def test_server_process_starts_and_explains_failure(tmp_path, home):
    script = tmp_path / "fake.py"
    script.write_text(FAKE_SERVER)
    exe = tmp_path / "llama-server"
    exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
    exe.chmod(0o755)
    s = cfgmod.Server(exe=str(exe), model="m.gguf", port=free_port())
    proc = llamaserver.ServerProcess(s, logs.fresh_log("llama-server"))
    proc.start()
    try:
        assert proc.wait_ready(timeout=20)
        assert llamaserver.pid_file().read_text() == str(proc.proc.pid)
    finally:
        proc.stop()
    assert not llamaserver.pid_file().exists()
    assert "--reasoning off" in proc.log_text()

    exe.write_text('#!/bin/sh\necho "ggml_vulkan: failed to allocate buffer of size 4000"\nexit 1\n')
    bad = llamaserver.ServerProcess(s, logs.fresh_log("llama-server"))
    bad.start()
    assert not bad.wait_ready(timeout=10)
    assert "ran out of memory" in llamaserver.diagnose_log(bad.log_text())[0]
    bad.stop()
    assert (home / "logs" / "llama-server.1.log").exists()  # the good run's log kept


# ---- diagnostics -------------------------------------------------------------------------

def signal_image(break_crc: bool = False) -> np.ndarray:
    """A 640x200 screenshot with the compass drawn at (200, 4)."""
    state = GameState(counter=3, mode=Mode.LOCATION, ui_map_id=1433, player_x=0.3, player_y=0.6,
                      subzone_hash=crc32("Lakeshire"))
    frame = bytearray(encode(state))
    if break_crc:
        frame[-1] ^= 0xFF
    img = np.full((200, 640, 3), 30, np.uint8)
    lay = layout("compass", 2)
    for (x, y), rgb in zip(lay.cells, signal_colours(bytes(frame), "compass")):
        img[4 + y:6 + y, 200 + x:202 + x] = rgb
    return img


def test_signal_hint_names_the_cause():
    assert doctor.signal_hint(signal_image()) == ""
    assert "doesn't check out" in doctor.signal_hint(signal_image(break_crc=True))
    hint = doctor.signal_hint(np.full((40, 200, 3), 20, np.uint8))
    assert "/lore show" in hint and "Gamma" not in hint


def test_check_endpoint_against_stand_in_server():
    with MockLLM(reply="ready") as srv:
        ep = cfgmod.Endpoint(srv.url)
        check = doctor.check_endpoint("text", ep)
        assert check.status == doctor.OK and "ready" in check.detail
        vision = doctor.check_endpoint("vision", ep, vision=True)
        assert vision.status == doctor.OK
        assert srv.requests[-1]["messages"][0]["content"][1]["type"] == "image_url"
    with MockLLM(reply="ready", thinking=5, honor_kwargs=False) as srv:
        check = doctor.check_endpoint("text", cfgmod.Endpoint(srv.url))
        assert check.status == doctor.FAIL and "--reasoning off" in check.fix
    gone = doctor.check_endpoint("text", cfgmod.Endpoint(f"http://127.0.0.1:{free_port()}"))
    assert gone.status == doctor.FAIL and "launcher" in gone.fix


def test_check_database_and_config(tmp_path, db_path):
    cfg = cfgmod.Config(db_path=str(db_path))
    ok = doctor.check_database(cfg)
    assert ok.status == doctor.OK and "quests" in ok.detail
    assert doctor.check_database(cfgmod.Config(db_path=str(tmp_path / "none.sqlite"))).status == doctor.FAIL

    path = tmp_path / "config.toml"
    assert doctor.check_config(path).status == doctor.WARN
    path.write_text('corner = "topright"\nmonitr = 2\n[server]\nport = 8081\ngpu = 3\n')
    check = doctor.check_config(path)
    assert check.status == doctor.WARN and "monitr" in check.detail and "server.gpu" in check.detail
    path.write_text("corner = \n")
    assert doctor.check_config(path).status == doctor.FAIL

    path.write_text('corner = "topright"\n[server]\nport = 8081\n')
    dump = doctor.dump_config(cfgmod.load(path), path)
    assert "* corner = 'topright'" in dump and "  monitor = 1" in dump and "* port = 8081" in dump


def test_report_and_bundle(tmp_path):
    checks = [doctor.Check("A", doctor.OK, "fine"), doctor.Check("B", doctor.FAIL, "broken", "do this")]
    report = doctor.format_report(checks)
    assert "[FAIL] B: broken" in report and "Fix: do this" in report and "1 problem" in report
    (tmp_path / "companion.log").write_text("hello")
    (tmp_path / "strip-1.png").write_bytes(b"png")
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text("corner = 'topleft'\n")
    import zipfile
    names = zipfile.ZipFile(doctor.make_bundle(report, cfg_path, tmp_path)).namelist()
    assert {"report.txt", "config.toml", "logs/companion.log", "pictures/strip-1.png"} <= set(names)


def test_monitor_check_says_what_exists():
    assert screens.check_monitor(1, ONE_MONITOR)["width"] == 2560
    with pytest.raises(screens.MonitorError, match=r"monitor 2 isn't there; this PC has monitor 1 \(2560x1440\)"):
        screens.check_monitor(2, ONE_MONITOR)


def test_log_rotation(tmp_path):
    for i in range(5):
        logs.fresh_log("x", tmp_path).write_text(str(i))
    assert (tmp_path / "x.log").read_text() == "4"
    assert (tmp_path / "x.1.log").read_text() == "3"
    assert (tmp_path / "x.3.log").read_text() == "1"
    assert not (tmp_path / "x.4.log").exists()


# ---- the wizard --------------------------------------------------------------------------

def test_console_pick_and_paths():
    con, out = scripted(["9", "x", "2"])
    assert con.pick(["a", "b"], 1, {"x": "other"}) == "x"
    assert any("isn't one of the choices" in line for line in out)
    assert clean_path('  "C:\\Program Files\\llama\\llama-server.exe" ') == "C:\\Program Files\\llama\\llama-server.exe"


def test_setup_writes_a_working_config(tmp_path, home, db_path):
    exe = tmp_path / "llama.cpp" / "llama-server"
    exe.parent.mkdir()
    exe.write_text("x")
    gemma = big(tmp_path / "llama.cpp" / "models" / "gemma-4-E4B-it-Q4_0.gguf")
    proj = big(tmp_path / "llama.cpp" / "models" / "mmproj-gemma-4-E4B-it-f16.gguf")
    path = home / "config.toml"
    cfgmod.save(cfgmod.Config(db_path=str(db_path)), path)
    # step 2: first llama-server; step 3: first model, accept its projector, keep server settings;
    # step 4: one monitor (no question), corner 2 = topright
    con, out = scripted(["1", "1", "", "", "2"])
    wiz = Wizard(path, con, find_exe=lambda hints: [exe],
                 find_models=lambda roots: llamaserver.find_models([tmp_path / "llama.cpp"]),
                 list_monitors=lambda: ONE_MONITOR)
    wiz.setup()
    cfg = cfgmod.load(path)
    assert cfg.server.exe == str(exe) and cfg.server.model == str(gemma) and cfg.server.mmproj == str(proj)
    assert cfg.corner == "topright" and cfg.monitor == 1 and cfg.db_path == str(db_path)
    assert cfg.text.url == "http://127.0.0.1:8080"
    assert any("recommended" in line for line in out)


def test_setup_can_skip_the_server(tmp_path, home):
    path = home / "config.toml"
    con, _ = scripted(["s", "1"])
    wiz = Wizard(path, con, find_exe=lambda hints: [], find_models=lambda roots: [],
                 list_monitors=lambda: ONE_MONITOR)
    wiz.setup()
    assert cfgmod.load(path).server.exe == ""


def test_preflight_fixes_a_missing_monitor(tmp_path, home, db_path):
    path = home / "config.toml"
    cfgmod.save(cfgmod.Config(db_path=str(db_path), monitor=2), path)
    con, out = scripted([""])
    wiz = Wizard(path, con, list_monitors=lambda: ONE_MONITOR)
    assert wiz.preflight()
    assert cfgmod.load(path).monitor == 1


def test_ensure_server_uses_a_running_one_and_explains_a_missing_one(tmp_path, home):
    path = home / "config.toml"
    with MockLLM() as srv:
        cfg = cfgmod.Config()
        cfg.text.url = srv.url
        cfgmod.save(cfg, path)
        con, out = scripted([])
        assert Wizard(path, con).ensure_server()
        assert any("is running" in line for line in out)
    cfg.text.url = f"http://127.0.0.1:{free_port()}"
    cfgmod.save(cfg, path)
    con, out = scripted([])
    assert not Wizard(path, con).ensure_server()
    assert any("No llama-server is set up" in line for line in out)


@pytest.mark.skipif(not POSIX, reason="fake llama-server is a shell script")
def test_ensure_server_explains_a_crash(tmp_path, home):
    exe = tmp_path / "llama-server"
    exe.write_text('#!/bin/sh\necho "llama_model_load: error loading model: invalid magic"\nexit 1\n')
    exe.chmod(0o755)
    model = big(tmp_path / "m.gguf")
    path = home / "config.toml"
    cfg = cfgmod.Config()
    cfg.server = cfgmod.Server(exe=str(exe), model=str(model), port=free_port())
    cfg.text.url = f"http://127.0.0.1:{cfg.server.port}"
    cfgmod.save(cfg, path)
    con, out = scripted([])
    wiz = Wizard(path, con)
    assert not wiz.ensure_server()
    text = "\n".join(out)
    assert "stopped before it was ready" in text and "Download it again" in text and "Full log" in text
