"""Read-only APK checks using Android SDK tools. No APK code is loaded or installed."""

from __future__ import annotations

import os
import re
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import BinaryIO


class IndexValidationError(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise IndexValidationError(message)


def validate_arm64(stream: BinaryIO, size: int) -> None:
    elf = stream.read(64)
    require(len(elf) == 64 and elf[:6] == b"\x7fELF\x02\x01", "expected a little-endian ELF64 library")
    require(struct.unpack_from("<HH", elf, 16) == (3, 183), "expected an ARM64 shared library")
    offset, = struct.unpack_from("<Q", elf, 32)
    length, count = struct.unpack_from("<HH", elf, 54)
    require(length == 56 and 1 <= count <= 1024 and 64 <= offset <= 65536 and
            offset + length * count <= size, "invalid ELF program header table")
    stream.read(offset - 64)
    loads = 0
    for _ in range(count):
        header = stream.read(length)
        require(len(header) == length, "incomplete ELF program header")
        kind, _, start, addr, _, file_size, _, align = struct.unpack("<IIQQQQQQ", header)
        if kind == 1:
            require(start + file_size <= size and align >= 16384 and not align & (align - 1)
                    and start % align == addr % align, "ARM64 LOAD segments must support 16 KiB pages")
            loads += 1
    require(loads > 0, "ELF file has no LOAD segments")


def build_tools() -> Path:
    home = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    require(bool(home), "set ANDROID_HOME to verify extension APKs")
    directory = Path(home) / "build-tools"
    versions = [p for p in directory.iterdir() if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", p.name)
                and all((p / tool).is_file() for tool in ("zipalign", "aapt2", "apksigner"))]
    require(bool(versions), "install Android SDK Build-Tools 35 or newer")
    latest = max(versions, key=lambda p: tuple(map(int, p.name.split("."))))
    require(int(latest.name.split(".")[0]) >= 35, "install Android SDK Build-Tools 35 or newer")
    return latest


def _tool(path: Path, *args: str) -> str:
    with tempfile.TemporaryFile() as output:
        try:
            result = subprocess.run([str(path), *args], check=False, stdin=subprocess.DEVNULL,
                                    stdout=output, stderr=subprocess.STDOUT, timeout=90)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise IndexValidationError(f"{path.name} failed to run") from error
        require(result.returncode == 0, f"{path.name} failed to verify the APK")
        require(output.tell() <= 4 * 1024 * 1024, f"{path.name} produced too much output")
        output.seek(0)
        return output.read().decode("utf-8", errors="strict")


def _manifest_tree(dump: str) -> ET.Element:
    """Reconstruct the element hierarchy of aapt2's xmltree dump, preserving Android namespaces."""
    wrapper = ET.Element("document")
    stack = [(-1, wrapper)]
    for line in dump.splitlines():
        text = line.lstrip()
        depth = len(line) - len(text)
        if text.startswith("E: "):
            name = text[3:].split()[0]
            while stack[-1][0] >= depth:
                stack.pop()
            stack.append((depth, ET.SubElement(stack[-1][1], name)))
        elif text.startswith("A: "):
            key, sep, value = text[3:].partition("=")
            require(bool(sep) and len(stack) > 1, "malformed Android attribute")
            key = key.split("(", 1)[0].replace("http://schemas.android.com/apk/res/android:", "android:")
            value = value.split(" (Raw:", 1)[0].strip().strip('"')
            require(key not in stack[-1][1].attrib, "duplicate Android attribute")
            stack[-1][1].set(key, value)
    require(len(wrapper) == 1 and wrapper[0].tag == "manifest", "missing Android manifest")
    return wrapper[0]


def validate_android_manifest(dump: str, manifest: dict) -> None:
    root = _manifest_tree(dump)
    package = manifest["packageName"]
    require(root.get("package") == package, "APK packageName differs from manifest")
    require(root.get("android:versionName") == manifest["version"], "APK version differs from manifest")
    code = root.get("android:versionCode", "")
    require(code.isdecimal() and int(code) > 0, "missing or invalid APK versionCode")
    application = root.find("application")
    require(application is not None, "APK has no application")
    require(application.get("android:enabled", "true") == "true", "extension application is disabled")
    require(application.get("android:debuggable", "false") == "false", "debug APKs cannot be indexed")
    for service in application.findall("service"):
        name = service.get("android:name", "")
        if name.startswith("."):
            name = package + name
        elif "." not in name:
            name = package + "." + name
        if name != manifest["serviceClass"]:
            continue
        require(service.get("android:exported") == "true" and service.get("android:enabled", "true") == "true",
                "extension service must be enabled and exported")
        require(not service.get("android:permission", application.get("android:permission")),
                "extension service requires a permission not held by the host")
        require(any(action.get("android:name") == "io.pocketosc.extension.BIND"
                    for action in service.findall("./intent-filter/action")), "missing extension bind action")
        return
    raise IndexValidationError("APK does not declare the extension service")


def verify_signed_apk(path: Path, manifest: dict, signer_sha256: str) -> None:
    sdk = build_tools()
    certs = _tool(sdk / "apksigner", "verify", "--print-certs", str(path))
    signers = {item.lower() for item in re.findall(r"certificate SHA-256 digest:\s*([0-9a-fA-F]{64})\b", certs)}
    require(signers == {signer_sha256}, "APK signer does not match signerSha256")
    _tool(sdk / "zipalign", "-c", "-P", "16", "4", str(path))
    dump = _tool(sdk / "aapt2", "dump", "xmltree", "--file", "AndroidManifest.xml", str(path))
    validate_android_manifest(dump, manifest)
