"""Maintainer-only, offline signing and verification. Never imported by the app."""
from __future__ import annotations

import argparse
import getpass
import os
from pathlib import Path
import shutil
import subprocess
import sys

from nacl.signing import SigningKey

from atlas import VERSION
from updates import EXE, PUBLIC_KEY, SIGNATURE, Release, UpdateError, sha256

ROOT = Path(__file__).resolve().parent


def key_path():
    return Path(os.environ["LOCALAPPDATA"]) / "PromiliaCompassPublisher" / "release-ed25519.dpapi"


def check_key(seed):
    key = SigningKey(seed)
    if key.verify_key != PUBLIC_KEY:
        raise SystemExit("金鑰與專案公鑰不符，已停止。")
    return key


def load_key():
    import win32crypt
    path = key_path()
    if not path.is_file():
        raise SystemExit("此 Windows 帳戶沒有發布金鑰。請先還原加密備份。")
    seed = win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 1)[1]
    return check_key(seed)


def verify(directory):
    path = directory / EXE
    release = Release(VERSION, path.stat().st_size, sha256(path))
    release.verify_file(path)
    signature = directory / SIGNATURE
    if signature.stat().st_size != 64:
        raise SystemExit("簽章大小不符。")
    release.verify(signature.read_bytes())
    print(f"v{VERSION}  {EXE}  {release.size} bytes\nSHA-256  {release.digest}\n簽章驗證通過。")


def sign(directory):
    source = directory / "StarEggMap.exe"
    target = directory / EXE
    if source.is_symlink() or not source.is_file():
        raise SystemExit("請先用 StarEggMap.spec 建置程式。")
    expected = sha256(source)
    result = subprocess.run([str(source), "--self-test", VERSION], cwd=directory, timeout=120,
                            env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))
    if result.returncode != 0:
        raise SystemExit("EXE 的版本或啟動測試未通過，未簽章。")
    release = Release(VERSION, source.stat().st_size, expected)
    key = load_key()
    # Write new files only. Never sign an existing differently named binary.
    with source.open("rb") as src, target.open("xb") as output:
        shutil.copyfileobj(src, output)
    release.verify_file(target)
    with (directory / SIGNATURE).open("xb") as output:
        output.write(key.sign(release.message()).signature)
    verify(directory)


def backup(path):
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if not sys.stdin.isatty():
        raise SystemExit("請在互動式終端機執行備份。")
    path = path.resolve()
    if path.is_relative_to(ROOT) or path.suffix.lower() != ".pem":
        raise SystemExit("請指定專案以外的新 .pem 路徑。")
    private = Ed25519PrivateKey.from_private_bytes(bytes(load_key()))
    password = getpass.getpass("請輸入備份密碼（至少 16 個字元） ")
    if len(password) < 16 or password != getpass.getpass("請再輸入一次 "):
        raise SystemExit("密碼太短或兩次輸入不同。")
    encrypted = private.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8,
                                      ser.BestAvailableEncryption(password.encode()))
    with path.open("xb") as f:
        f.write(encrypted)
    print("已匯出加密備份。請與密碼分開保管，勿上傳到 GitHub。")


def restore(path):
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    import win32crypt
    if not sys.stdin.isatty():
        raise SystemExit("請在互動式終端機執行還原。")
    password = getpass.getpass("請輸入備份密碼 ").encode()
    private = ser.load_pem_private_key(path.read_bytes(), password)
    if not isinstance(private, Ed25519PrivateKey):
        raise SystemExit("備份金鑰類型不符。")
    key = check_key(private.private_bytes_raw())
    protected = win32crypt.CryptProtectData(bytes(key), "Promilia Compass", None, None, None, 1)
    target = key_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as f:
        f.write(protected)
    print("已還原發布金鑰，公鑰比對通過。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("verify", "sign"):
        cmd = actions.add_parser(name)
        cmd.add_argument("--directory", type=Path, default=ROOT / "dist")
    for name in ("backup-key", "restore-key"):
        actions.add_parser(name).add_argument("path", type=Path)
    args = parser.parse_args()
    if args.action in ("sign", "verify"):
        (sign if args.action == "sign" else verify)(args.directory.resolve())
    else:
        (backup if args.action == "backup-key" else restore)(args.path)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, UpdateError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(str(exc)) from exc
