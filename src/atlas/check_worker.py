"""Bounded file worker. Only the parent talks to GitHub, OSV and SQLite."""

import ctypes
import json
import re
import sys
import tomllib

MAX_MANIFEST_BYTES = 512 * 1024
MAX_ASSET_BYTES = 16 * 1024 * 1024
MEMORY_BYTES = 256 * 1024 * 1024


class CheckError(Exception):
    """The requested coverage could not be established."""


def limit_memory() -> None:
    if sys.platform == "linux":
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
        return
    if sys.platform != "win32":
        raise CheckError("Ограничение памяти на этой платформе не поддерживается.")

    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION. Keep the job alive until process exit.
    from ctypes import c_size_t, c_uint32, c_uint64, c_void_p

    class Limits(ctypes.Structure):
        _fields_ = [
            ("time", c_uint64 * 2), ("flags", c_uint32),
            ("working_set", c_size_t * 2), ("processes", c_uint32),
            ("affinity", c_size_t), ("priority", c_uint32), ("scheduling", c_uint32),
            ("io", c_uint64 * 6), ("memory", c_size_t), ("other_limits", c_size_t * 3),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = c_void_p
    job = c_void_p(kernel.CreateJobObjectW(None, None))
    limits = Limits(flags=0x100 | 0x8, processes=1, memory=MEMORY_BYTES)
    if (not job.value or not kernel.SetInformationJobObject(
            job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            or not kernel.AssignProcessToJobObject(job, c_void_p(-1))):
        raise CheckError("Не удалось установить ограничения процесса.")


def pinned_packages(filename: str, content: str) -> tuple[list[tuple[str, str]], int]:
    """Return supported name/version pairs and the number of skipped declarations."""
    if len(content.encode("utf-8")) > MAX_MANIFEST_BYTES:
        raise CheckError("Превышен лимит размера манифеста.")
    pairs = []
    skipped = 0
    if filename == "requirements.txt":
        for line in content.splitlines():
            line = line.partition("#")[0].strip()
            if not line:
                continue
            match = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*(\d+(?:\.\d+)*(?:(?:a|b|rc)\d+)?)", line)
            if match:
                pairs.append(match.groups())
            else:
                skipped += 1
    elif filename == "pylock.toml":
        try:
            lock = tomllib.loads(content)
        except tomllib.TOMLDecodeError as exc:
            raise CheckError("Некорректный pylock.toml.") from exc
        if lock.get("lock-version") != "1.0" or not isinstance(lock.get("packages"), list):
            raise CheckError("Ожидался pylock.toml 1.0 с packages.")
        for package in lock["packages"]:
            if not isinstance(package, dict):
                raise CheckError("Некорректная запись pylock.toml.")
            name, version = package.get("name"), package.get("version")
            if (isinstance(name, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", name)
                    and isinstance(version, str) and re.fullmatch(r"[0-9][a-zA-Z0-9.!+_-]*", version)
                    and not {"directory", "vcs", "archive"}.intersection(package)):
                pairs.append((name, version))
            else:
                skipped += 1
    elif filename == "package-lock.json":
        lock = json.loads(content)
        if (not isinstance(lock, dict) or lock.get("lockfileVersion") not in (2, 3)
                or not isinstance(lock.get("packages"), dict)):
            raise CheckError("Ожидался package-lock.json версии 2 или 3.")
        for path, package in lock["packages"].items():
            if not path:
                continue
            if not isinstance(package, dict):
                raise CheckError("Некорректная запись package-lock.json.")
            name = package.get("name", path.rpartition("node_modules/")[2])
            version = package.get("version")
            if ("node_modules/" in path and not package.get("link")
                    and isinstance(name, str) and re.fullmatch(r"(@[\w.-]+/)?[\w.-]+", name, re.ASCII)
                    and isinstance(version, str) and re.fullmatch(r"\d+\.\d+\.\d+(?:-[\w.-]+)?", version)):
                pairs.append((name, version))
            else:
                skipped += 1
    elif filename == "package.json":
        try:
            data = json.loads(content)
        except (ValueError, RecursionError) as exc:
            raise CheckError("Некорректный package.json.") from exc
        if not isinstance(data, dict):
            raise CheckError("Некорректный package.json.")
        for key in ("dependencies", "devDependencies"):
            deps = data.get(key, {})
            if not isinstance(deps, dict):
                raise CheckError(f"Некорректная секция {key}.")
            for name, version in deps.items():
                if (re.fullmatch(r"(@[\w.-]+/)?[\w.-]+", name, re.ASCII)
                        and isinstance(version, str) and re.fullmatch(r"\d+\.\d+\.\d+", version)):
                    pairs.append((name, version))
                else:
                    skipped += 1
    else:
        raise CheckError("Формат не поддерживается.")
    return list(dict.fromkeys(pairs)), skipped



def scan_buffer(data: bytes) -> tuple[str, str]:
    """Send bytes to the registered Windows antimalware provider without writing a file."""
    if sys.platform != "win32":
        raise CheckError("Для проверки файлов требуется Windows с AMSI.")
    if not data or len(data) > MAX_ASSET_BYTES:
        raise CheckError("Недопустимый размер файла.")
    from ctypes import POINTER, byref, c_long, c_uint32, c_void_p, c_wchar_p

    amsi = ctypes.WinDLL("amsi.dll", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    amsi.AmsiInitialize.argtypes = [c_wchar_p, POINTER(c_void_p)]
    amsi.AmsiInitialize.restype = c_long
    amsi.AmsiUninitialize.argtypes = [c_void_p]
    amsi.AmsiUninitialize.restype = None
    amsi.AmsiScanBuffer.argtypes = [
        c_void_p, c_void_p, c_uint32, c_wchar_p, c_void_p, POINTER(c_uint32)
    ]
    amsi.AmsiScanBuffer.restype = c_long
    context = c_void_p()
    if amsi.AmsiInitialize("Atlas/1.0", byref(context)) != 0 or not context.value:
        raise CheckError("AMSI недоступен.")
    try:
        result = c_uint32()
        hr = amsi.AmsiScanBuffer(context, data, len(data), "Atlas release asset",
                                 None, byref(result))
        if hr != 0:
            raise CheckError("AMSI не завершил проверку.")
        if result.value >= 32768 or 16384 <= result.value <= 20479:
            return "critical", "AMSI обнаружил угрозу или заблокировал файл."
        if result.value > 1:
            return "warning", "AMSI вернул неопределённый уровень риска."
        return "no_findings", "AMSI не обнаружил угроз. Это не гарантирует безопасность."
    finally:
        amsi.AmsiUninitialize(context)


def main() -> None:
    limit_memory()
    task = sys.argv[1]
    if task == "asset":
        print(json.dumps(scan_buffer(sys.stdin.buffer.read(MAX_ASSET_BYTES + 1))))
        return
    data = sys.stdin.buffer.read(MAX_MANIFEST_BYTES + 1)
    if len(data) > MAX_MANIFEST_BYTES:
        raise CheckError("Файл превышает лимит.")
    pairs, skipped = pinned_packages(task, data.decode("utf-8-sig"))
    if len(pairs) > 2000:
        raise CheckError("Более 2000 уникальных зависимостей.")
    print(json.dumps([pairs, skipped]))


if __name__ == "__main__":
    try:
        main()
    except CheckError as exc:
        print(json.dumps({"error": str(exc)}))
    except (OSError, ValueError, MemoryError, RecursionError):
        sys.exit(1)
