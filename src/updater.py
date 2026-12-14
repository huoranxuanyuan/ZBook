# SPDX-License-Identifier: AGPL-3.0-only
"""On-demand updates from signed stable GitHub releases of this project."""

import base64
import ctypes as C
import hashlib
from io import BytesIO
from requests import RequestException
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import uuid
import zipfile

from branding import TEST_BUILD, VERSION
from safe_network import get

REPOSITORY = "huoranxuanyuan/ZBook"
API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
CHANNEL = f"https://github.com/{REPOSITORY}/releases"
SUMS = "SHA256SUMS.txt"
SIGNATURE = SUMS + ".sig"
LIMIT = 96 * 1024**2


def version_number(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"(?:0|[1-9]\d{0,4})(?:\.(?:0|[1-9]\d{0,4})){2}", value
    ):
        raise ValueError("GitHub 版本号格式无效")
    return tuple(map(int, value.split(".")))


def newer(value, local=VERSION, testing=TEST_BUILD):
    remote, current = version_number(value), version_number(local)
    return remote > current or (remote == current and testing)


def bundle_name(version):
    version_number(version)
    return f"ZBook-{version}-Windows-x64"


def latest():
    try:
        obj = get(
            API,
            headers={"Accept": "application/vnd.github+json", "User-Agent": "ZBook/" + VERSION},
            max_bytes=1024**2,
            budget=20,
        ).json()
    except RequestException:
        # The public API is rate limited per IP. GitHub also redirects /latest
        # to the latest stable tag. The installer still requires a signed manifest.
        release = get(
            CHANNEL + "/latest",
            headers={"User-Agent": "ZBook/" + VERSION},
            max_bytes=2 * 1024**2,
            budget=25,
        )
        prefix = CHANNEL + "/tag/v"
        if not release.url.startswith(prefix):
            raise ValueError("无法确认 GitHub 正式版标签")
        version = release.url[len(prefix) :]
        version_number(version)
        return version
    if (
        not isinstance(obj, dict)
        or obj.get("draft") is not False
        or obj.get("prerelease") is not False
    ):
        raise ValueError("GitHub 未返回正式发布版本")
    tag = obj.get("tag_name", "")
    if not isinstance(tag, str) or not tag.startswith("v"):
        raise ValueError("无法识别版本标签")
    version = tag[1:]
    package = bundle_name(version) + ".zip"
    names = {
        row.get("name")
        for row in obj.get("assets", [])
        if isinstance(row, dict) and row.get("state") == "uploaded"
    }
    if not {package, SUMS, SIGNATURE} <= names:
        raise ValueError("当前发布缺少安装包或签名，已保留原程序")
    return version


def raw_signature(blob):
    """Convert the sign_release.ps1 ASN.1 ECDSA signature to CNG's pair of integers."""
    if not 8 <= len(blob) <= 72 or blob[:2] != bytes([48, len(blob) - 2]):
        raise ValueError("签名格式无效")
    pos = 2
    result = b""
    for _ in range(2):
        if pos + 2 > len(blob) or blob[pos] != 2:
            raise ValueError("签名字段无效")
        n = blob[pos + 1]
        value = blob[pos + 2 : pos + 2 + n]
        if (
            not 1 <= n <= 33
            or len(value) != n
            or value[0] & 128
            or (n == 33 and value[0] != 0)
            or (n > 1 and value[0] == 0 and value[1] < 128)
        ):
            raise ValueError("签名坐标无效")
        result += value[-32:].rjust(32, b"\0")
        pos += 2 + n
    if pos != len(blob):
        raise ValueError("签名长度无效")
    return result


def verify_signature(data, signature):
    base = (
        Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    )
    pem = (base / "tools/release-public.pem").read_text(encoding="ascii")
    point = base64.b64decode("".join(pem.splitlines()[1:-1]), validate=True)
    prefix = bytes.fromhex("3059301306072a8648ce3d020106082a8648ce3d03010703420004")
    if len(point) != len(prefix) + 64 or not point.startswith(prefix):
        raise ValueError("内置更新公钥无效")
    blob = b"ECS1" + (32).to_bytes(4, "little") + point[-64:]
    raw = raw_signature(signature)
    digest = hashlib.sha256(data).digest()
    dll = C.WinDLL("bcrypt.dll", winmode=0x800)
    alg = C.c_void_p()
    key = C.c_void_p()
    try:
        if dll.BCryptOpenAlgorithmProvider(C.byref(alg), "ECDSA_P256", None, 0):
            raise ValueError("当前系统无法验证更新签名")
        if dll.BCryptImportKeyPair(alg, None, "ECCPUBLICBLOB", C.byref(key), blob, len(blob), 0):
            raise ValueError("更新公钥不可用")
        if dll.BCryptVerifySignature(key, None, digest, len(digest), raw, len(raw), 0):
            raise ValueError("更新签名不匹配，已保留当前程序")
    finally:
        if key.value:
            dll.BCryptDestroyKey(key)
        if alg.value:
            dll.BCryptCloseAlgorithmProvider(alg, 0)


def hashes(version, data, sig):
    verify_signature(data, sig)
    name = bundle_name(version)
    values = {}
    for line in data.decode("utf-8-sig").splitlines():
        row = re.fullmatch(r"([0-9a-f]{64})  (.+)", line)
        if not row or row[2] in values:
            raise ValueError("更新校验清单无效")
        values[row[2]] = row[1]
    if name + ".zip" not in values or name + "/ZBook.exe" not in values:
        raise ValueError("签名与目标版本不一致")
    return values[name + ".zip"], values[name + "/ZBook.exe"]


def download(version, name, limit):
    version_number(version)
    if name not in (SUMS, SIGNATURE, bundle_name(version) + ".zip"):
        raise ValueError("更新文件名无效")
    return get(
        f"{CHANNEL}/download/v{version}/{name}",
        headers={"User-Agent": "ZBook/" + VERSION},
        max_bytes=limit,
        budget=180 if limit == LIMIT else 30,
    ).content


def unpack(version, payload, zip_hash, exe_hash):
    if hashlib.sha256(payload).hexdigest() != zip_hash:
        raise ValueError("更新包校验失败")
    exe = bundle_name(version) + "/ZBook.exe"
    with zipfile.ZipFile(BytesIO(payload)) as archive:
        if archive.namelist().count(exe) != 1 or archive.getinfo(exe).file_size > LIMIT:
            raise ValueError("安装包内没有唯一的 ZBook.exe")
        data = archive.read(exe)
    if not data.startswith(b"MZ") or hashlib.sha256(data).hexdigest() != exe_hash:
        raise ValueError("新版程序校验失败")
    return data


def stage(version, executable):
    if not newer(version):
        raise ValueError("当前版本已是最新，禁止降级")
    exe = Path(executable).resolve()
    if exe.name.casefold() != "zbook.exe":
        raise ValueError("请使用原名 ZBook.exe 运行更新")
    checks = download(version, SUMS, 32768)
    signature = download(version, SIGNATURE, 1024)
    zip_hash, exe_hash = hashes(version, checks, signature)
    if file_digest(exe) == exe_hash:
        raise ValueError("当前运行的程序与发布版完全一致")
    payload = download(version, bundle_name(version) + ".zip", LIMIT)
    data = unpack(version, payload, zip_hash, exe_hash)
    folder = exe.parent / (".zbook-update-" + uuid.uuid4().hex)
    folder.mkdir()
    (folder / SUMS).write_bytes(checks)
    (folder / SIGNATURE).write_bytes(signature)
    (folder / "next.bin").write_bytes(data)
    shutil.copy2(exe, folder / "install.exe")
    return folder


def file_digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def start_process(path, *args):
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    return subprocess.Popen([str(path), *args], cwd=path.parent, env=env, close_fds=True)


def launch_update(folder, version):
    if not getattr(sys, "frozen", False):
        raise ValueError("请在独立运行版中更新")
    if file_digest(folder / "install.exe") != file_digest(Path(sys.executable)):
        raise ValueError("更新程序副本校验失败")
    start_process(folder / "install.exe", "--install-release", version)


def replace_program(target, stage_dir, expected, launch=start_process):
    previous = stage_dir / "previous.exe"
    pending = stage_dir / "next.bin"
    if previous.exists():
        raise ValueError("此更新已经执行过")
    shutil.copy2(target, previous)
    before = file_digest(previous)
    deadline = time.monotonic() + 60
    while True:
        try:
            if file_digest(target) != before or file_digest(pending) != expected:
                raise ValueError("更新文件发生变化，已取消安装")
            os.replace(pending, target)
            break
        except PermissionError:
            if time.monotonic() >= deadline:
                raise OSError("程序仍在使用中，请关闭其他 ZBook 窗口")
            time.sleep(0.5)
    try:
        if file_digest(target) != expected:
            raise ValueError("安装后校验失败")
        child = launch(target)
        try:
            status = child.wait(timeout=8)
            if status != 0:
                raise OSError("新版程序启动失败")
        except subprocess.TimeoutExpired:
            pass
    except Exception:
        if file_digest(previous) == before:
            os.replace(previous, target)
            launch(target)
        raise


def installer(version):
    try:
        if not getattr(sys, "frozen", False) or not newer(version):
            raise ValueError("版本不允许更新")
        helper = Path(sys.executable).resolve()
        folder = helper.parent
        if helper.name != "install.exe" or not re.fullmatch(
            r"\.zbook-update-[0-9a-f]{32}", folder.name
        ):
            raise ValueError("更新位置无效")
        target = folder.parent / "ZBook.exe"
        if target.resolve() != target or file_digest(helper) != file_digest(target):
            raise ValueError("原程序已变化")
        pending = folder / "next.bin"
        if pending.resolve() != pending or pending.stat().st_size > LIMIT:
            raise ValueError("新版文件无效")
        _, expected = hashes(
            version, (folder / SUMS).read_bytes(), (folder / SIGNATURE).read_bytes()
        )
        replace_program(target, folder, expected)
        return 0
    except Exception as exc:
        C.windll.user32.MessageBoxW(None, str(exc), "ZBook 更新未完成", 0x10)
        return 1
