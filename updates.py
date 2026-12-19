"""Stage a verified, architecture-specific GitHub release beside the running build."""

import hashlib, json, os, platform, queue, re, ssl, subprocess, sys, tarfile, tempfile, threading, time, zipfile
from pathlib import Path
from urllib.request import Request, urlopen
from tkinter import messagebox
import certifi
from engine import HOME
from widgets import has_grab

VERSION = "6.7.1"
ROOT = HOME / "updates"
REPO = "Hootsworth/Bankbridge"
LIMIT = 300 * 1024**2
FROZEN = getattr(sys, "frozen", False)


def version(s):
    if not re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", s):
        raise ValueError(
            "Unexpected release number. Only stable releases can be installed."
        )
    return tuple(map(int, s.split(".")))


def asset(system, machine):
    cpu = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(
        machine.lower()
    )
    if (
        not cpu
        or system not in ("darwin", "linux", "win32")
        or system == "win32"
        and cpu != "x64"
    ):
        raise ValueError(
            "This processor has no compatible release. Keep your existing installation."
        )
    name = {"win32": "Windows", "linux": "Linux", "darwin": "macOS"}[system]
    return f"Lakeside-{name}-{cpu}" + (".zip" if system == "win32" else ".tar.gz")


def executable(folder):
    return (
        folder
        / {
            "win32": "Lakeside.exe",
            "darwin": "Lakeside.app/Contents/MacOS/Lakeside",
            "linux": "Lakeside",
        }[sys.platform]
    )


def fetch(url):
    return urlopen(
        Request(url, headers={"User-Agent": "Lakeside/" + VERSION}),
        timeout=25,
        context=ssl.create_default_context(cafile=certifi.where()),
    )


def latest():
    with fetch(f"https://api.github.com/repos/{REPO}/releases/latest") as r:
        data = json.loads(r.read(1024**2))
    tag = data["tag_name"]
    if (
        data["draft"]
        or data["prerelease"]
        or not tag.startswith("v")
        or version(tag[1:]) <= version(VERSION)
    ):
        return
    name = asset(sys.platform, platform.machine())
    item = next((x for x in data["assets"] if x["name"] == name), None)
    if not item:
        raise ValueError(
            f"Release {tag} has no {name}. Try again after packaging completes."
        )
    url = f"https://github.com/{REPO}/releases/download/{tag}/{name}"
    if (
        item["browser_download_url"] != url
        or not re.fullmatch("sha256:[0-9a-f]{64}", item.get("digest") or "")
        or not 0 < item["size"] <= LIMIT
    ):
        raise ValueError(
            "GitHub did not supply a valid download, size and SHA-256 digest. Update blocked."
        )
    return tag[1:], url, item["digest"][7:], item["size"]


def download(stream, path, digest, size):
    h = hashlib.sha256()
    with path.open("xb") as out:
        while chunk := stream.read(256 * 1024):
            if out.tell() + len(chunk) > size:
                raise ValueError(
                    "Update exceeds the advertised size. Download rejected."
                )
            out.write(chunk)
            h.update(chunk)
        if out.tell() != size or h.hexdigest() != digest:
            raise ValueError(
                "Incomplete download or SHA-256 mismatch. Try downloading again."
            )


def unpack(path, folder):
    if sys.platform == "win32":
        with zipfile.ZipFile(path) as z:
            if z.getinfo("Lakeside.exe").file_size > LIMIT:
                raise ValueError("Unexpected executable size.")
            z.extract("Lakeside.exe", folder)
    else:
        with tarfile.open(path, "r:gz") as t:
            total = 0
            for item in t:
                total += item.size
                if total > LIMIT * 3:
                    raise ValueError("Archive exceeds the installation limit.")
                if item.name.startswith("/") or ".." in Path(item.name).parts:
                    raise ValueError("Unsafe archive path.")
                t.extract(item, folder, filter="data")
    app = executable(folder)
    if (
        app.is_symlink()
        or not app.is_file()
        or not app.resolve().is_relative_to(folder.resolve())
    ):
        raise ValueError("The release does not contain a usable Lakeside application.")
    app.chmod(0o700)


def launch(app, *args, **kw):
    return subprocess.Popen(
        [str(app), *args], env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"), **kw
    )


def verify_build():
    if not FROZEN:
        return
    folder = Path(sys.executable).resolve().parent
    if sys.platform == "darwin":
        folder = folder.parents[2]
    if folder.name == "build" and folder.parent.parent == ROOT.resolve():
        (folder.parent / "version").write_text(VERSION)


def cached_archive(info):
    _, url, digest, size = info
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    cache = ROOT / "download"
    if cache.is_file() and not cache.is_symlink() and cache.stat().st_size == size:
        with cache.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() == digest:
                return cache
    with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
        part = Path(tmp) / "partial"
        with fetch(url) as stream:
            download(stream, part, digest, size)
        os.replace(part, cache)
    return cache


def stage(info):
    v, url, digest, size = info
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        tmp = Path(temp)
        with cached_archive(info).open("rb") as stream:
            download(stream, tmp / "archive", digest, size)
        folder = tmp / "build"
        folder.mkdir()
        unpack(tmp / "archive", folder)
        result = tmp / "version"
        process = launch(executable(folder), "--verify-build")
        try:
            code = process.wait(timeout=60)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
            raise RuntimeError("The staged update did not respond. Restart and retry.")
        if code != 0 or not result.exists() or result.read_text() != v:
            raise ValueError("The staged build failed its startup check.")
        target = ROOT / (v + "-" + digest[:16] + "-" + os.urandom(4).hex())
        for attempt in range(20):
            try:
                folder.rename(target)
                break
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.25)
        return target


def activate(folder):
    marker = folder / "started"
    marker.unlink(missing_ok=True)
    proc = launch(executable(folder), "--updated")
    for _ in range(300):
        if proc.poll() is not None:
            break
        if marker.exists():
            with tempfile.NamedTemporaryFile(mode="w", dir=ROOT, delete=False) as f:
                f.write(folder.name)
            try:
                os.replace(f.name, ROOT / "active")
            except OSError:
                proc.terminate()
                Path(f.name).unlink(missing_ok=True)
                raise
            return proc
        time.sleep(0.2)
    if proc.poll() is None:
        proc.terminate()
    raise RuntimeError(
        "Updated app did not finish startup. Your current version remains available."
    )


def redirect():
    if not FROZEN or len(sys.argv) > 1:
        return False
    try:
        name = (ROOT / "active").read_text()
        if not re.fullmatch(r"[0-9.]+-[0-9a-f]{16}-[0-9a-f]{8}", name) or version(
            name.split("-")[0]
        ) <= version(VERSION):
            return False
        folder = ROOT / name
        if (
            not folder.is_symlink()
            and executable(folder).resolve().is_relative_to(folder.resolve())
            and executable(folder).is_file()
            and (folder / "started").exists()
        ):
            activate(folder)
            return True
    except (ValueError, OSError, RuntimeError):
        pass
    return False


def ready():
    if FROZEN and "--updated" in sys.argv:
        folder = Path(sys.executable).resolve().parent
        if sys.platform == "darwin":
            folder = folder.parents[2]
        if folder.parent == ROOT.resolve():
            (folder / "started").touch()


class Updates:
    def __init__(self, gui, top):
        from widgets import menu_button

        self.gui = gui
        self.root = gui.root
        self.queue = queue.Queue()
        self.last_error = ""
        self.running = False
        self.pending = None
        self.installing = False
        self.off = ROOT / "manual"
        self.menu = menu_button(
            top,
            "v" + VERSION,
            [
                ("Check for updates", lambda: self.check(True)),
                ("Update status", self.status),
                ("Automatic downloads…", self.settings),
                ("Restart to update", self.restart),
            ],
        )
        self.menu.pack(side="right", padx=18)
        if not gui.testing:
            self.root.after(500, self.poll)
            if FROZEN and not os.getenv("LAKESIDE_TEST_UPDATE"):
                self.root.after(4000, self.periodic)

    def status(self):
        messagebox.showinfo(
            "Update status",
            f"Installed {VERSION} · automatic downloads {'off' if self.off.exists() else 'on'}\n"
            + (
                "Working…"
                if self.running
                else self.last_error
                or (
                    f"{self.pending[0]} ready. Choose Restart to update."
                    if self.pending
                    else "Use Check for updates to check GitHub now."
                )
            ),
            parent=self.root,
        )

    def periodic(self):
        self.root.after(8 * 60 * 60 * 1000, self.periodic)
        if not self.pending:
            self.check()

    def settings(self):
        if not FROZEN:
            return messagebox.showinfo(
                "Source checkout",
                "Automatic installation is available in packaged builds only.",
                parent=self.root,
            )
        answer = messagebox.askyesnocancel(
            "Automatic downloads",
            f"Currently {'off' if self.off.exists() else 'on'}. Check GitHub on startup and download verified releases? Lakeside asks before restarting.",
            parent=self.root,
        )
        if answer is None:
            return
        ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
        if answer:
            self.off.unlink(missing_ok=True)
        else:
            self.off.touch()

    def check(self, manual=False):
        if self.running or (not manual and self.off.exists()):
            return
        if self.pending:
            return self.restart()
        self.running = True
        self.menu.configure(text="Checking…")

        def worker():
            try:
                info = latest()
                result = cached_archive(info) if info and FROZEN else None
                self.queue.put((manual, result, None, info))
            except Exception as exc:
                self.queue.put((manual, None, str(exc), None))

        threading.Thread(target=worker, daemon=True).start()

    def poll(self):
        self.root.after(500, self.poll)
        if self.gui.busy or has_grab(self.root) or self.queue.empty():
            return
        manual, result, error, info = self.queue.get()
        self.running = False
        self.menu.configure(text="v" + VERSION)
        installing = self.installing
        self.installing = False
        if installing and result:
            try:
                activate(result)
            except Exception as exc:
                self.menu.configure(text="Retry update")
                messagebox.showerror(
                    "Restart failed",
                    f"{exc}\nYour current app is still open. Retry from the version menu.",
                    parent=self.root,
                )
                return
            self.root.destroy()
            return
        self.last_error = error or ""
        if error:
            if installing:
                self.pending = None
            if manual:
                messagebox.showerror(
                    "Update unavailable",
                    error
                    + "\nCheck your network and disk space, then retry. Your current app is unchanged.",
                    parent=self.root,
                )
        elif result:
            if not manual and self.off.exists():
                return
            self.pending = info
            self.menu.configure(text="Update ready")
            self.restart()
        elif manual:
            messagebox.showinfo(
                "Lakeside",
                (
                    f"Version {info[0]} is available. Update your source checkout manually."
                    if info
                    else "You have the latest stable release."
                ),
                parent=self.root,
            )

    def restart(self):
        if self.running:
            return
        if not self.pending:
            return messagebox.showinfo(
                "Updates",
                "Use Check for updates to download a newer build.",
                parent=self.root,
            )
        if self.gui.busy or has_grab(self.root):
            return
        if messagebox.askyesno(
            "Restart Lakeside",
            f"Version {self.pending[0]} is verified. Restart now? Unsaved reviews will close. Choose No to finish your work first.",
            parent=self.root,
            default="no",
        ):
            self.running = self.installing = True
            self.menu.configure(text="Preparing…")

            def install():
                try:
                    self.queue.put((True, stage(self.pending), None, self.pending))
                except Exception as exc:
                    self.queue.put((True, None, str(exc), self.pending))

            threading.Thread(target=install, daemon=True).start()
