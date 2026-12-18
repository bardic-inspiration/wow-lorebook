"""Find, start and stop llama.cpp's `llama-server` for the launcher, and explain its failures.

The search looks only in a few named places, shallowly (see `default_roots`): PATH, the config's
own paths, llama.cpp's and Hugging Face's download caches, and folders such as ~/llama.cpp, ~/dev,
~/models and ~/Downloads (on Windows also `dev`, `llama.cpp`, `models` and `AI` at the top of each
drive). It never walks a whole drive."""
from __future__ import annotations

import os
import re
import shlex
import shutil
import signal
import socket
import string
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from .config import Server

EXE_NAMES = ("llama-server.exe", "llama-server")
WINDOWS = os.name == "nt"
MIN_MODEL_BYTES = 20_000_000  # anything smaller is a stub or an unfinished download
# Names that suggest the model the README recommends (D-25), best first.
PREFERRED = ("gemma-4-e4b", "gemma4-e4b", "lfm3-omni-2b")


@dataclass
class GGUF:
    path: Path
    size: int

    @property
    def is_mmproj(self) -> bool:
        return "mmproj" in self.path.name.lower()

    @property
    def label(self) -> str:
        return f"{self.path.name}  ({self.size / 1e9:.1f} GB)  in {self.path.parent}"


def default_roots() -> list[Path]:
    home = Path.home()
    roots = [home / n for n in ("llama.cpp", "dev", "models", "Downloads", "Desktop", "AI")]
    roots += [home / ".cache" / "llama.cpp", home / ".cache" / "huggingface" / "hub", home / ".lmstudio" / "models"]
    for var in ("LLAMA_CACHE", "HF_HOME", "HF_HUB_CACHE"):
        if os.environ.get(var):
            roots.append(Path(os.environ[var]))
    if WINDOWS:
        if os.environ.get("LOCALAPPDATA"):
            roots.append(Path(os.environ["LOCALAPPDATA"]) / "llama.cpp")
        for letter in string.ascii_uppercase[2:]:  # C: onward
            drive = Path(f"{letter}:\\")
            if drive.exists():
                roots += [drive / n for n in ("dev", "llama.cpp", "models", "AI", "tools")]
    seen, out = set(), []
    for r in roots:
        key = str(r).lower()
        if key not in seen and r.is_dir():
            seen.add(key)
            out.append(r)
    return out


def _walk(root: Path, depth: int) -> Iterable[Path]:
    """Files under root, at most `depth` folders down, skipping hidden and venv folders."""
    try:
        entries = list(os.scandir(root))
    except OSError:
        return
    for e in entries:
        try:
            if e.is_file():
                yield Path(e.path)
            elif e.is_dir() and depth > 0 and not e.name.startswith(".") and e.name not in (
                    "node_modules", "__pycache__", "site-packages", ".venv", "venv", "blobs"):
                yield from _walk(Path(e.path), depth - 1)
        except OSError:
            continue


def find_exe(extra: Iterable[Path] = (), roots: Iterable[Path] | None = None, depth: int = 4) -> list[Path]:
    """llama-server executables, the ones named in `extra` and on PATH first."""
    found: list[Path] = []

    def add(p: Path) -> None:
        if p.is_file() and p.name.lower() in EXE_NAMES and p.resolve() not in [f.resolve() for f in found]:
            found.append(p)

    for p in extra:
        if not p:
            continue
        p = Path(p)
        if p.is_dir():
            for n in EXE_NAMES:
                add(p / n)
        else:
            add(p)
    for n in EXE_NAMES:
        hit = shutil.which(n)
        if hit:
            add(Path(hit))
    for root in default_roots() if roots is None else roots:
        for f in _walk(Path(root), depth):
            add(f)
    return found


def find_models(roots: Iterable[Path] | None = None, depth: int = 5) -> list[GGUF]:
    """.gguf files big enough to be real (a missing Hugging Face blob counts as not there)."""
    out: dict[str, GGUF] = {}
    for root in default_roots() if roots is None else roots:
        for f in _walk(Path(root), depth):
            if f.suffix.lower() != ".gguf":
                continue
            try:
                real = f.resolve()
                size = real.stat().st_size
            except OSError:
                continue
            if size >= MIN_MODEL_BYTES and str(real) not in out:
                out[str(real)] = GGUF(f, size)
    return sorted(out.values(), key=lambda g: (g.is_mmproj, _rank(g.path.name), g.path.name.lower()))


def _rank(name: str) -> int:
    low = name.lower().replace("_", "-")
    for i, key in enumerate(PREFERRED):
        if key in low:
            return i
    return len(PREFERRED)


def _tokens(name: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", name.lower()) if t and t not in ("gguf", "mmproj", "f16", "bf16", "f32")}


def pair_mmproj(model: Path, candidates: Iterable[GGUF]) -> Path | None:
    """The projector for `model`: one in its own folder first, then the one sharing most name parts."""
    projs = [g.path for g in candidates if g.is_mmproj]
    same_dir = [p for p in projs if p.parent == model.parent]
    pool = same_dir or projs
    if not pool:
        return None
    mt = _tokens(model.stem)
    best = max(pool, key=lambda p: len(mt & _tokens(p.stem)))
    if not same_dir and not (mt & _tokens(best.stem)):
        return None
    return best


def build_command(server: Server) -> list[str]:
    cmd = [server.exe, "-m", server.model]
    if server.mmproj:
        cmd += ["--mmproj", server.mmproj]
    cmd += ["--host", "127.0.0.1", "--port", str(server.port), "-c", str(server.ctx), "--parallel", "1",
            "-ngl", str(server.gpu_layers)]
    if server.reasoning_off:
        cmd += ["--reasoning", "off"]
    if server.extra_args.strip():
        cmd += shlex.split(server.extra_args, posix=not WINDOWS)
    return cmd


def missing_files(server: Server) -> list[str]:
    """Plain-words problems with the configured paths ([] when all is there)."""
    out = []
    if not server.exe:
        out.append("No llama-server is set up. Run setup and pick it, or start llama-server yourself.")
    elif not Path(server.exe).is_file():
        out.append(f"llama-server isn't at {server.exe}. Run setup again to find it.")
    if server.exe and not server.model:
        out.append("No model file is set up. Run setup and pick a .gguf model.")
    elif server.model and not Path(server.model).is_file():
        out.append(f"The model file isn't at {server.model}. Run setup again to pick it.")
    if server.mmproj and not Path(server.mmproj).is_file():
        out.append(f"The vision projector isn't at {server.mmproj}; Inspect won't work. Run setup again.")
    return out


def health(url: str, timeout: float = 2.0) -> int | None:
    """HTTP status of `<url>/health` (200 ready, 503 loading), or None if nothing answers."""
    base = url.rstrip("/").removesuffix("/v1/chat/completions").removesuffix("/v1")
    try:
        with urllib.request.urlopen(base + "/health", timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except Exception:
        return None


def port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


# Log lines -> what went wrong and what to do, in plain words. First match per pattern wins.
LOG_HINTS: list[tuple[str, str]] = [
    (r"out of (device )?memory|ErrorOutOfDeviceMemory|failed to allocate|cudaMalloc failed|unable to allocate",
     "The GPU ran out of memory. Run setup, choose 'Change server settings' and lower GPU layers "
     "(try 24), or pick the light 2B model, and close other programs that use the GPU."),
    (r"address already in use|couldn't bind|bind failed|failed to bind|only one usage of each socket",
     "Another program already uses that port, most likely a llama-server left running. Close it "
     "(menu: Stop llama-server), or change the port in setup."),
    (r"invalid argument: --reasoning|unknown argument: --reasoning|error: unrecognized.*reasoning",
     "This llama.cpp build is too old for --reasoning. Update llama.cpp, or set "
     "reasoning_off = false under [server] (then thinking models may answer late)."),
    (r"mmproj|clip_model_load|failed to load (the )?vision|clip_init",
     "The vision projector (mmproj) didn't load. Pick the mmproj file that came with the same model."),
    (r"failed to load model|error loading model|llama_model_load: error|unknown model architecture|invalid magic",
     "The model file didn't load: it may be unfinished, damaged, or newer than this llama.cpp. "
     "Download it again, or update llama.cpp."),
    (r"no (usable )?(vulkan )?devices? found|ggml_vulkan: no devices|failed to initialize vulkan",
     "llama.cpp can't see the GPU. Update the graphics driver, or use a CPU build (slow)."),
    (r"no such file or directory|cannot find the file|the system cannot find",
     "A file in the llama-server command isn't there. Run setup again to pick the files."),
]


def diagnose_log(text: str) -> list[str]:
    hints = []
    for pattern, hint in LOG_HINTS:
        if re.search(pattern, text, re.IGNORECASE) and hint not in hints:
            hints.append(hint)
    return hints


def pid_file() -> Path:
    from .config import HOME

    return HOME / "llama-server.pid"


def _pid_is_llama(pid: int) -> bool:
    try:
        if WINDOWS:
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                                 timeout=5).stdout
            return "llama-server" in out.lower()
        cmdline = Path(f"/proc/{pid}/cmdline")
        if cmdline.exists():
            return "llama-server" in cmdline.read_bytes().decode("utf-8", "replace")
        os.kill(pid, 0)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def recorded_pid() -> int | None:
    """The PID of a llama-server this launcher started and that is still running, if any."""
    try:
        pid = int(pid_file().read_text().strip())
    except (OSError, ValueError):
        return None
    return pid if _pid_is_llama(pid) else None


def stop_pid(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass
    pid_file().unlink(missing_ok=True)


class ServerProcess:
    """One llama-server started in the background, its output going to a log file."""

    def __init__(self, server: Server, log_path: Path, cmd: list[str] | None = None):
        self.server = server
        self.log_path = log_path
        self.cmd = cmd or build_command(server)
        self.proc: subprocess.Popen | None = None
        self._log = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.port}"

    def start(self) -> None:
        self._log = open(self.log_path, "w", encoding="utf-8", errors="replace")
        self._log.write("$ " + " ".join(shlex.quote(c) for c in self.cmd) + "\n\n")
        self._log.flush()
        kwargs: dict = {}
        if WINDOWS:  # no window of its own, and Ctrl+C in the launcher doesn't reach it
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kwargs["start_new_session"] = True
        self.proc = subprocess.Popen(self.cmd, stdout=self._log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                     **kwargs)
        pid_file().parent.mkdir(parents=True, exist_ok=True)
        pid_file().write_text(str(self.proc.pid))

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def wait_ready(self, timeout: float = 180.0, tick: Callable[[float], None] = lambda s: None,
                   interval: float = 0.5) -> bool:
        """True once /health answers 200; False if the process ends or `timeout` passes."""
        start = time.monotonic()
        while time.monotonic() - start < timeout:
            if not self.alive():
                return False
            if health(self.url) == 200:
                return True
            tick(time.monotonic() - start)
            time.sleep(interval)
        return False

    def log_text(self) -> str:
        if self._log:
            self._log.flush()
        try:
            return self.log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def stop(self, wait: float = 10.0) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(wait)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(5)
        if self._log:
            self._log.close()
            self._log = None
        pid_file().unlink(missing_ok=True)
