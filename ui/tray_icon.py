"""System tray icon integration using pystray for desktop controls and state feedback."""

import threading
from collections.abc import Callable

import pystray
from PIL import Image

from ui.control_panel import ControlPanel, PanelButton
from ui.icon_art import draw_waveform_icon
from utils.logger import get_logger


class SystemTrayApp:
    """Manages system tray menu, icon generation, and user control callbacks."""

    def __init__(
        self,
        on_pause_monitoring: Callable[[], None],
        on_resume_monitoring: Callable[[], None],
        is_monitoring: Callable[[], bool],
        on_pause_audio: Callable[[], None],
        on_resume_audio: Callable[[], None],
        on_skip_document: Callable[[], None],
        on_stop_audio: Callable[[], None],
        on_replay_document: Callable[[], None],
        on_exit: Callable[[], None],
        on_toggle_audio: Callable[[], None] | None = None,
        is_audio_paused: Callable[[], bool] | None = None,
    ):
        """Initializes tray application callbacks, menu structures and the left-click button panel."""
        self.on_pause_monitoring = on_pause_monitoring
        self.on_resume_monitoring = on_resume_monitoring
        self.is_monitoring = is_monitoring
        self.on_pause_audio = on_pause_audio
        self.on_resume_audio = on_resume_audio
        self.on_skip_document = on_skip_document
        self.on_stop_audio = on_stop_audio
        self.on_replay_document = on_replay_document
        self.on_exit = on_exit
        self.on_toggle_audio = on_toggle_audio
        self.is_audio_paused = is_audio_paused or (lambda: False)

        self.logger = get_logger()
        self.icon: pystray.Icon | None = None
        self._thread: threading.Thread | None = None
        self.panel = ControlPanel(self._panel_buttons())

    def _panel_buttons(self) -> list[PanelButton]:
        """The left-click panel: big square buttons for the everyday controls (Exit stays in the menu)."""
        toggle_audio = self.on_toggle_audio or self.on_pause_audio
        return [
            PanelButton("🔁", "Replay", self.on_replay_document),
            PanelButton("⏭️", "Skip", self.on_skip_document),
            PanelButton("⏯️", lambda: "Resume audio" if self.is_audio_paused() else "Pause audio", toggle_audio),
            PanelButton("⏹️", "Stop audio", self.on_stop_audio),
            PanelButton(
                "📋", lambda: "Pause monitoring" if self.is_monitoring() else "Resume monitoring",
                self._toggle_monitoring,
            ),
            PanelButton("✖️", "Close", lambda: None),
        ]

    def _create_icon_image(self, paused: bool = False) -> Image.Image:
        """Returns the 64x64 tray icon: coloured waveform when active, grey when paused."""
        return draw_waveform_icon(64, paused=paused)

    def _toggle_monitoring(self, item=None) -> None:
        """Toggles clipboard monitoring state."""
        if self.is_monitoring():
            self.on_pause_monitoring()
        else:
            self.on_resume_monitoring()
        self._refresh_monitoring_state()

    def _refresh_monitoring_state(self) -> None:
        """Shows the monitoring state: coloured icon when active, grey icon and 'Paused' tooltip when paused."""
        if not self.icon:
            return
        active = self.is_monitoring()
        self.icon.icon = self._create_icon_image(paused=not active)
        self.icon.title = "AI Listener - Active" if active else "AI Listener - Paused (not monitoring)"
        self.icon.update_menu()

    def _build_menu(self) -> pystray.Menu:
        """Constructs system tray context menu items."""
        return pystray.Menu(
            # Hidden default item: a left-click on the icon opens the button panel; right-click shows this menu.
            pystray.MenuItem("Open controls", lambda: self.panel.show(), default=True, visible=False),
            pystray.MenuItem(
                lambda item: "⏸️ Pause Monitoring" if self.is_monitoring() else "▶️ Resume Monitoring",
                self._toggle_monitoring
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("⏯️ Pause Audio", lambda: self.on_pause_audio()),
            pystray.MenuItem("▶️ Resume Audio", lambda: self.on_resume_audio()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("⏭️ Skip Current Document", lambda: self.on_skip_document()),
            pystray.MenuItem("🔁 Replay Current Document", lambda: self.on_replay_document()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("⏹️ Stop Audio", lambda: self.on_stop_audio()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("❌ Exit AI Listener", lambda: self.stop())
        )

    def start_non_blocking(self) -> None:
        """Starts system tray icon in a dedicated background thread."""
        self.icon = pystray.Icon(
            "AIListener",
            icon=self._create_icon_image(),
            title="AI Listener - Active",
            menu=self._build_menu()
        )
        self.panel.start()
        self._thread = threading.Thread(target=self.icon.run, daemon=True, name="TrayIconThread")
        self._thread.start()
        self.logger.info("System tray icon started.")

    def notify(self, message: str, title: str | None = None) -> None:
        """Shows a balloon/toast notification from the tray icon, if supported."""
        if not self.icon:
            return
        try:
            self.icon.notify(message, title or "AI Listener")
        except Exception as e:  # noqa: BLE001 - notifications are best effort
            self.logger.debug(f"Tray notification skipped or unsupported: {e}")

    def flash(self, message: str) -> None:
        """Shows a small notice near the tray that closes itself after a few seconds."""
        self.panel.toast(message)

    def set_title(self, title: str) -> None:
        """Updates the tray icon tooltip text."""
        if self.icon:
            self.icon.title = title

    def run(self, on_ready: Callable[["SystemTrayApp"], None] | None = None) -> None:
        """Runs system tray icon loop on the main thread (blocking).

        The icon is made visible immediately; if on_ready is provided it runs in a
        background thread afterwards, so slow startup work never delays the icon.
        """
        self.icon = pystray.Icon(
            "AIListener",
            icon=self._create_icon_image(),
            title="AI Listener - Starting...",
            menu=self._build_menu()
        )
        self.panel.start()

        def setup(icon) -> None:
            icon.visible = True
            self.logger.info("System tray icon is now visible.")
            if on_ready:
                on_ready(self)

        self.logger.info("System tray icon running on main thread.")
        self.icon.run(setup=setup)

    def stop(self) -> None:
        """Stops system tray icon."""
        self.logger.info("Stopping system tray application...")
        self.panel.stop()
        if self.icon:
            self.icon.stop()
