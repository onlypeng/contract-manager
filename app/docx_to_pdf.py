"""Convert a filled DOCX to PDF with a real layout engine.

A hand-written renderer can never match Word's layout (fonts, tables, images,
floating shapes, pagination). Instead of re-implementing that, the filled DOCX
is handed to whichever engine is installed:

* ``libreoffice`` — headless ``soffice``, free and cross-platform (Docker)
* ``wps``         — ``Kwps.Application`` COM automation (Windows)
* ``word``        — ``Word.Application`` COM automation (Windows)

``PDF_CONVERTER`` selects the order: ``auto`` (default) tries libreoffice,
wps, then word; a concrete name pins one engine. When nothing is available the
caller keeps using the built-in renderer, so contract creation never fails.

Every engine works on a temporary copy, so the stored template is untouched.
"""
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path

ENGINE_NAMES = ("gotenberg", "libreoffice", "wps", "word")
LIBREOFFICE_CANDIDATES = (
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    "/usr/bin/soffice",
    "/usr/bin/libreoffice",
    "/usr/local/bin/soffice",
    "/usr/lib/libreoffice/program/soffice",
    "/snap/bin/libreoffice",
    "/opt/libreoffice/program/soffice",
)
# WPS for Linux ships its own binary; its converter CLI is best-effort only.
WPS_LINUX_CANDIDATES = (
    "/usr/bin/wps",
    "/usr/local/bin/wps",
    "/opt/kingsoft/wps-office/office6/wps",
)
# Windows: WPS also ships wpscli.exe (a CLI converter exposed through the
# kwpsconvert.exe shim). It does not need COM registration and is the more
# reliable engine — per-user installs frequently lack the Kwps.Application
# LocalServer32 registration while the CLI still works. The shim is used
# because wpscli.exe alone fails the parent-process signature check when
# launched from a non-WPS parent.
WPS_CLI_CANDIDATES = (
    r"kwpsconvert.exe",  # resolved via PATH / glob below
)
WPS_CLI_GLOBS = (
    r"%LOCALAPPDATA%\Kingsoft\WPS Office\*\office6\kwpsconvert.exe",
    r"C:\Program Files (x86)\Kingsoft\WPS Office\*\office6\kwpsconvert.exe",
    r"C:\Program Files\Kingsoft\WPS Office\*\office6\kwpsconvert.exe",
)
WPS_PROGID = "Kwps.Application"
WORD_PROGID = "Word.Application"

# Availability probes are cached: a missing engine will not appear mid-session,
# and probing COM engines repeatedly is slow.
_availability = {}


def configured_engine():
    """Engine selection: env var first, then Flask config, default ``auto``."""
    value = os.environ.get("PDF_CONVERTER")
    if value:
        return value.strip().lower()
    try:
        from flask import current_app

        return str(current_app.config.get("PDF_CONVERTER") or "auto").strip().lower()
    except Exception:
        return "auto"


def engine_order():
    """Ordered engine names to attempt; ``builtin`` means "give up"."""
    choice = configured_engine()
    if choice == "builtin":
        return ["builtin"]
    if choice in ENGINE_NAMES:
        # A pinned engine still degrades to the built-in renderer on failure.
        return [choice, "builtin"]
    order = list(ENGINE_NAMES)
    if _gotenberg_url():
        # A reachable HTTP service is preferred: it keeps CPU-heavy conversion
        # out of the app container.
        order.remove("gotenberg")
        order.insert(0, "gotenberg")
    return [*order, "builtin"]


def _gotenberg_url():
    """Configured Gotenberg base URL, or ``None`` when not in use.

    Only an explicit setting enables the engine: silently defaulting to a
    localhost port would make every conversion wait for a server that may not
    be running.
    """
    value = os.environ.get("GOTENBERG_URL")
    if not value:
        try:
            from flask import current_app

            value = current_app.config.get("GOTENBERG_URL")
        except Exception:
            value = None
    return value.rstrip("/") if value else None


def _soffice_binary():
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    for candidate in LIBREOFFICE_CANDIDATES:
        if os.path.isfile(candidate):
            return candidate
    return None


def _wps_linux_binary():
    """Path to the WPS for Linux binary, or ``None``."""
    found = shutil.which("wps")
    if found:
        return found
    for candidate in WPS_LINUX_CANDIDATES:
        if os.path.isfile(candidate):
            return candidate
    return None


def _com_executable(progid):
    """Resolve the executable a COM ProgID points at, or ``None``.

    A ProgID can survive an uninstall, which used to make the engine look
    available and then hang when ``DispatchEx`` tried to start a missing
    server. Checking the registered server binary is reliable and cheap.
    """
    try:
        import winreg
    except ImportError:
        return None
    try:
        clsid = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, f"{progid}\\CLSID")
    except OSError:
        return None
    for server in ("LocalServer32", "InprocServer32"):
        try:
            command = winreg.QueryValue(
                winreg.HKEY_CLASSES_ROOT, f"CLSID\\{clsid}\\{server}"
            )
        except OSError:
            continue
        path = (command or "").strip()
        if path.startswith('"'):
            path = path[1:].split('"', 1)[0]
        else:
            # Unquoted commands may append switches after the path.
            for marker in (" -", " /"):
                index = path.find(marker)
                if index > 0:
                    path = path[:index]
                    break
        if path and os.path.isfile(path):
            return path
    return None


def _wps_cli_binary():
    """Path to WPS's ``kwpsconvert.exe`` CLI shim on Windows, or ``None``."""
    if platform.system() != "Windows":
        return None
    found = shutil.which("kwpsconvert.exe")
    if found:
        return found
    import glob
    for pattern in WPS_CLI_GLOBS:
        expanded = os.path.expandvars(pattern)
        for candidate in sorted(glob.glob(expanded), reverse=True):
            if os.path.isfile(candidate):
                return candidate
    return None


def _com_ready(progid):
    if platform.system() != "Windows":
        return False
    try:
        import win32com.client  # noqa: F401
    except ImportError:
        return False
    return _com_executable(progid) is not None


def is_available(engine):
    """True when the engine can actually be invoked."""
    if engine == "builtin":
        return True
    if engine not in _availability:
        if engine == "gotenberg":
            _availability[engine] = _gotenberg_url() is not None
        elif engine == "libreoffice":
            _availability[engine] = _soffice_binary() is not None
        elif engine == "wps":
            if platform.system() == "Windows":
                # CLI works without COM registration; COM is the fallback.
                _availability[engine] = (
                    _wps_cli_binary() is not None or _com_ready(WPS_PROGID)
                )
            else:
                _availability[engine] = _wps_linux_binary() is not None
        elif engine == "word":
            _availability[engine] = _com_ready(WORD_PROGID)
        else:
            _availability[engine] = False
    return _availability[engine]


def available_engines():
    """Diagnostics payload: every engine and whether it can run here."""
    return [
        {"engine": name, "available": is_available(name)}
        for name in ENGINE_NAMES
    ]


def cjk_fonts_present():
    """True when the system can render Chinese (Linux fonts check).

    Missing CJK fonts are the usual reason a converted PDF shows empty boxes,
    so the diagnostics surface it instead of letting users guess.
    """
    if platform.system() != "Linux":
        return True
    if "cjk" in _availability:
        return _availability["cjk"]
    try:
        result = subprocess.run(
            ["fc-list", ":lang=zh"], timeout=10, capture_output=True, text=True
        )
        _availability["cjk"] = bool(result.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        _availability["cjk"] = False
    return _availability["cjk"]


def describe():
    """Human-readable status for logs and the settings page."""
    choice = configured_engine()
    usable = [name for name in engine_order() if name != "builtin" and is_available(name)]
    active = usable[0] if usable else "builtin"
    return {
        "platform": platform.system(),
        "configured": choice,
        "active": active,
        "engines": available_engines(),
        "cjk_fonts": cjk_fonts_present(),
        "fallback": "builtin",
        "warning": "" if active != "builtin" else
        "未检测到排版引擎，正文 PDF 由内置渲染生成（格式为近似还原）。",
    }


# ---------------------------------------------------------------------------
# LibreOffice
# ---------------------------------------------------------------------------
def _convert_libreoffice(docx_bytes, timeout):
    binary = _soffice_binary()
    if binary is None:
        raise RuntimeError("LibreOffice 未安装。")
    with tempfile.TemporaryDirectory(prefix="lo-convert-") as tmp:
        src = Path(tmp) / "input.docx"
        src.write_bytes(docx_bytes)
        profile = (Path(tmp) / "profile").as_uri()
        # A writable HOME is required on minimal Linux images where the service
        # account has no home directory; a profile lock otherwise hangs the run.
        env = dict(os.environ)
        env["HOME"] = tmp
        env.setdefault("SAL_USE_VCLPLUGIN", "svp")  # headless VCL backend
        result = subprocess.run(
            [
                binary,
                "--headless",
                "--norestore",
                "--nolockcheck",
                "--nodefault",
                "--nologo",
                f"-env:UserInstallation={profile}",
                "--convert-to", "pdf:writer_pdf_Export",
                "--outdir", tmp,
                str(src),
            ],
            timeout=timeout,
            capture_output=True,
            env=env,
        )
        output = Path(tmp) / "input.pdf"
        if result.returncode != 0 or not output.is_file():
            message = (result.stderr or b"").decode("utf-8", "replace").strip()
            raise RuntimeError(f"LibreOffice 转换失败：{message[:200]}")
        return output.read_bytes()


# ---------------------------------------------------------------------------
# WPS / Word COM (Windows only)
# ---------------------------------------------------------------------------
def _convert_com(docx_bytes, timeout, progid, save):
    """Shared COM driver; ``save`` performs the engine-specific export."""
    if platform.system() != "Windows":
        raise RuntimeError("COM 转换仅支持 Windows。")
    import pythoncom
    import win32com.client

    with tempfile.TemporaryDirectory(prefix="com-convert-") as tmp:
        src = str(Path(tmp) / "input.docx")
        out = str(Path(tmp) / "input.pdf")
        Path(src).write_bytes(docx_bytes)
        pythoncom.CoInitialize()
        app = None
        document = None
        try:
            app = win32com.client.DispatchEx(progid)
            app.Visible = False
            try:
                app.DisplayAlerts = 0
            except Exception:
                pass
            document = app.Documents.Open(src, ReadOnly=True)
            save(app, document, out)
            if not os.path.isfile(out):
                raise RuntimeError(f"{progid} 未生成 PDF。")
            return Path(out).read_bytes()
        finally:
            # Never leave a headless office process behind.
            try:
                if document is not None:
                    document.Close(False)
            except Exception:
                pass
            try:
                if app is not None:
                    app.Quit()
            except Exception:
                pass
            try:
                pythoncom.CoUninitialize()
            except Exception:
                pass


def _wps_save(app, document, out):
    document.ExportAsFixedFormat(OutputFileName=out, ExportFormat=17)


def _word_save(app, document, out):
    # 17 = wdFormatPDF; SaveAs2 exists from Word 2010 onwards.
    try:
        document.SaveAs2(out, FileFormat=17)
    except Exception:
        document.ExportAsFixedFormat(OutputFileName=out, ExportFormat=17)


def _convert_wps(docx_bytes, timeout):
    if platform.system() != "Windows":
        return _convert_wps_cli(docx_bytes, timeout)
    # Prefer the CLI shim: it works for per-user installs where COM is not
    # registered, and produces the same native WPS layout as the UI.
    binary = _wps_cli_binary()
    if binary:
        try:
            return _convert_wps_win_cli(binary, docx_bytes, timeout)
        except Exception:
            pass
    return _convert_com(docx_bytes, timeout, WPS_PROGID, _wps_save)


def _convert_wps_win_cli(binary, docx_bytes, timeout):
    """Convert via WPS's official ``kwpsconvert.exe word2pdf`` command."""
    with tempfile.TemporaryDirectory(prefix="wps-cli-") as tmp:
        src = Path(tmp) / "input.docx"
        out_dir = Path(tmp) / "out"
        out_dir.mkdir(exist_ok=True)
        src.write_bytes(docx_bytes)
        env = dict(os.environ)
        env["HOME"] = tmp
        result = subprocess.run(
            [binary, "word2pdf", str(src), "-o", str(out_dir), "--timeout",
             str(max(30, int(timeout)))],
            timeout=timeout + 30,
            capture_output=True,
            env=env,
        )
        # WPS names the output after the input stem.
        candidates = list(out_dir.glob("input*.pdf")) + list(Path(tmp).glob("input*.pdf"))
        for pdf in candidates:
            if pdf.is_file() and pdf.read_bytes()[:5] == b"%PDF-":
                return pdf.read_bytes()
        detail = (result.stderr or b"").decode("utf-8", "replace").strip()
        raise RuntimeError(f"WPS CLI 转换失败（{result.returncode}）：{detail[:160]}")


def _convert_wps_cli(docx_bytes, timeout):
    """Best-effort WPS for Linux conversion.

    The Linux build has no documented converter CLI, so this only tries the
    ``--convert-to`` form some builds accept and gives up quickly; LibreOffice
    remains the reliable Linux engine.
    """
    binary = _wps_linux_binary()
    if binary is None:
        raise RuntimeError("WPS 未安装。")
    with tempfile.TemporaryDirectory(prefix="wps-convert-") as tmp:
        src = Path(tmp) / "input.docx"
        src.write_bytes(docx_bytes)
        env = dict(os.environ)
        env["HOME"] = tmp
        result = subprocess.run(
            [binary, "--headless", "--convert-to", "pdf", "--outdir", tmp, str(src)],
            timeout=min(timeout, 45),
            capture_output=True,
            env=env,
        )
        output = Path(tmp) / "input.pdf"
        if result.returncode != 0 or not output.is_file():
            raise RuntimeError("WPS Linux 命令行转换不可用。")
        return output.read_bytes()


def _convert_word(docx_bytes, timeout):
    return _convert_com(docx_bytes, timeout, WORD_PROGID, _word_save)


# ---------------------------------------------------------------------------
# Gotenberg (MIT, self-hosted HTTP service wrapping LibreOffice)
# ---------------------------------------------------------------------------
def _convert_gotenberg(docx_bytes, timeout):
    """POST the DOCX to Gotenberg and read the PDF back."""
    import urllib.error
    import urllib.request
    import uuid

    base = _gotenberg_url()
    if not base:
        raise RuntimeError("未配置 GOTENBERG_URL。")
    boundary = "----gotenberg" + uuid.uuid4().hex
    body = b"".join([
        f"--{boundary}\r\n".encode(),
        b'Content-Disposition: form-data; name="files"; filename="input.docx"\r\n',
        b"Content-Type: application/vnd.openxmlformats-officedocument."
        b"wordprocessingml.document\r\n\r\n",
        docx_bytes,
        f"\r\n--{boundary}--\r\n".encode(),
    ])
    request = urllib.request.Request(
        f"{base}/forms/libreoffice/convert",
        data=body,
        method="POST",
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/pdf",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:200].decode("utf-8", "replace")
        raise RuntimeError(f"Gotenberg 返回 {exc.code}：{detail}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"Gotenberg 不可达：{exc}") from exc
    if not payload.startswith(b"%PDF"):
        raise RuntimeError("Gotenberg 未返回 PDF。")
    return payload


_ENGINES = {
    "gotenberg": _convert_gotenberg,
    "libreoffice": _convert_libreoffice,
    "wps": _convert_wps,
    "word": _convert_word,
}


def convert_docx(docx_bytes, timeout=120):
    """Return PDF bytes from the first working engine, or ``None``."""
    if not docx_bytes:
        return None
    for name in engine_order():
        if name == "builtin":
            break
        if not is_available(name):
            continue
        engine = _ENGINES.get(name)
        if engine is None:
            continue
        try:
            pdf = engine(docx_bytes, timeout)
        except Exception:
            # One engine failing must not stop the next attempt.
            continue
        if pdf and pdf[:5] == b"%PDF-":
            return pdf
    return None
