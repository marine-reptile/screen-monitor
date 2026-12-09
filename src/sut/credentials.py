from __future__ import annotations

import os
import tempfile
from pathlib import Path


class CredentialStore:
    """Windows DPAPI encryption scoped to the signed-in Windows account."""
    def __init__(self, path: Path):
        self.path = Path(path)

    def get(self) -> str:
        if not self.path.exists():
            return ""
        if os.name != "nt":
            raise RuntimeError("Saved API credentials require Windows")
        import win32crypt
        try:
            _, plaintext = win32crypt.CryptUnprotectData(self.path.read_bytes(), None, None, None, 0)
            return plaintext.decode("utf-8")
        except Exception:
            raise RuntimeError("无法读取已保存的 API Key，请在设置中重新填写。") from None

    def set(self, value: str) -> None:
        value = value.strip()
        if not value:
            self.path.unlink(missing_ok=True)
            return
        if os.name != "nt":
            raise RuntimeError("Saving API credentials requires Windows")
        if len(value) > 4096 or any(c.isspace() for c in value):
            raise ValueError("API Key 格式无效")
        import win32crypt
        encrypted = win32crypt.CryptProtectData(value.encode("utf-8"), "Screen Usage Tracker", None, None, None, 0)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, prefix=".sut-key-", delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(encrypted)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()

    def configured(self) -> bool:
        return bool(self.get())
