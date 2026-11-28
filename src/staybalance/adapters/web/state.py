"""Web 进程状态：一份缓存 App、一把可重入锁、显式重建。

所有 API 调用共用同一把锁。当前 SQLite 适配器每次操作自行开连接，
MemoryStore 不保证跨线程写安全；统一串行化比引入连接池更小也更可审计。
"""

from __future__ import annotations

import os
import threading

from staybalance.bootstrap import App, build_app
from staybalance.config import (
    Settings,
    apply_settings_overrides,
    load_settings,
    read_settings_overlay,
    settings_file_path,
    validate_settings,
    write_settings_overlay,
)


class AppState:
    def __init__(self, settings_file: str | None = None) -> None:
        self.lock = threading.RLock()
        self.settings_file = os.path.abspath(settings_file_path(settings_file))
        self.settings: Settings = load_settings(self.settings_file)
        self.overlay: dict[str, object] = read_settings_overlay(self.settings_file)
        self.app: App = build_app(self.settings, with_provider=False)
        self.store = self.app.store

    def rebuild(self, settings: Settings | None = None) -> None:
        candidate = settings or self.settings
        self.app = build_app(candidate, with_provider=False, store=self.store)
        self.settings = candidate

    def update_settings(self, overlay: dict[str, object]) -> App:
        candidate = apply_settings_overrides(Settings.from_env(), overlay)
        validate_settings(candidate, require_provider=True)
        app = build_app(candidate, with_provider=False, store=self.store)
        write_settings_overlay(self.settings_file, overlay)
        self.overlay = read_settings_overlay(self.settings_file)
        self.settings = candidate
        self.app = app
        return app
