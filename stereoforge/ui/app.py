"""StereoForge Modern Desktop GUI (Qt 6 / PySide6).

Imagined by writesimply.bcc • Coded by Gemini
"""

import sys
from pathlib import Path
from typing import Optional, Dict, List, Any

try:
    from PySide6.QtWidgets import (
        QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
        QLabel, QPushButton, QFileDialog, QSlider, QComboBox, QCheckBox,
        QProgressBar, QTextEdit, QGroupBox, QSplitter, QLineEdit,
        QScrollArea, QFrame, QSizePolicy, QTabWidget, QTableWidget,
        QTableWidgetItem, QHeaderView, QAbstractItemView, QDialog, QMessageBox,
        QListWidget, QListWidgetItem
    )
    from PySide6.QtCore import Qt, QThread, Signal, QSettings
    from PySide6.QtGui import QIcon, QFont, QColor, QClipboard
    HAS_PYSIDE6 = True
except ImportError:
    HAS_PYSIDE6 = False

from stereoforge import __version__
from stereoforge.pipeline.orchestrator import StereoForgePipeline, EncodeJob, BatchProgress, JobResult
from stereoforge.pipeline.ingest import IngestionEngine, StereoFormat, find_matching_eye_file, MediaProfile
from stereoforge.pipeline.pass1_base import detect_best_h264_encoder, get_available_h264_encoders
from stereoforge.pipeline.muxer import find_tsmuxer, find_subwoofa
from stereoforge.pipeline.burner import OpticalDrive, DiscMediaAdvisor, detect_optical_drives, BurnerEngine
from stereoforge.pipeline.chapters import Chapter, extract_chapters
from stereoforge.cli import scan_batch_jobs
from stereoforge_core.python.native_bridge import NativeMVCEngine
from stereoforge.ui.preview import AnaglyphPreviewDialog


THEMES: Dict[str, Dict[str, str]] = {
    # Light Themes (4 Options)
    "☀️ Clean Light": {
        "bg": "#F8FAFC",
        "card_bg": "#FFFFFF",
        "input_bg": "#F1F5F9",
        "border": "#CBD5E1",
        "checkbox_border": "#64748B",
        "accent": "#0284C7",
        "accent_hover": "#0369A1",
        "text": "#0F172A",
        "text_dim": "#64748B",
        "header_color": "#0284C7",
        "btn_text": "#FFFFFF",
        "console_bg": "#0F172A",
        "console_text": "#38BDF8",
    },
    "🏛️ Nordic Frost": {
        "bg": "#EDF2F7",
        "card_bg": "#FFFFFF",
        "input_bg": "#E2E8F0",
        "border": "#CBD5E0",
        "checkbox_border": "#718096",
        "accent": "#3182CE",
        "accent_hover": "#2B6CB0",
        "text": "#1A202C",
        "text_dim": "#718096",
        "header_color": "#2B6CB0",
        "btn_text": "#FFFFFF",
        "console_bg": "#1A202C",
        "console_text": "#63B3ED",
    },
    "🌅 Warm Sandstone": {
        "bg": "#FAF7F2",
        "card_bg": "#FFFFFF",
        "input_bg": "#F3EFE6",
        "border": "#E6DFD3",
        "checkbox_border": "#78716C",
        "accent": "#D97706",
        "accent_hover": "#B45309",
        "text": "#292524",
        "text_dim": "#78716C",
        "header_color": "#B45309",
        "btn_text": "#FFFFFF",
        "console_bg": "#292524",
        "console_text": "#FBBF24",
    },
    "🌿 Mint Paper": {
        "bg": "#F2F9F5",
        "card_bg": "#FFFFFF",
        "input_bg": "#E6F4EC",
        "border": "#CCE7D8",
        "checkbox_border": "#4B7B6B",
        "accent": "#059669",
        "accent_hover": "#047857",
        "text": "#064E3B",
        "text_dim": "#4B7B6B",
        "header_color": "#047857",
        "btn_text": "#FFFFFF",
        "console_bg": "#064E3B",
        "console_text": "#34D399",
    },
    # Dark Themes (4 Options)
    "🌌 Cyber Neon": {
        "bg": "#0B132B",
        "card_bg": "#141D38",
        "input_bg": "#1C2541",
        "border": "#2E3B5B",
        "checkbox_border": "#38BDF8",
        "accent": "#00F5FF",
        "accent_hover": "#38BDF8",
        "text": "#E2E8F0",
        "text_dim": "#8D99AE",
        "header_color": "#00F5FF",
        "btn_text": "#0B132B",
        "console_bg": "#080E20",
        "console_text": "#00F5FF",
    },
    "🎬 Studio Slate": {
        "bg": "#1E222B",
        "card_bg": "#252B37",
        "input_bg": "#2F3646",
        "border": "#3E4759",
        "checkbox_border": "#64748B",
        "accent": "#4D96FF",
        "accent_hover": "#6BA6FF",
        "text": "#F1F5F9",
        "text_dim": "#94A3B8",
        "header_color": "#60A5FA",
        "btn_text": "#FFFFFF",
        "console_bg": "#171A21",
        "console_text": "#93C5FD",
    },
    "🌘 Midnight OLED": {
        "bg": "#000000",
        "card_bg": "#0F0F0F",
        "input_bg": "#181818",
        "border": "#2E2E2E",
        "checkbox_border": "#525252",
        "accent": "#38BDF8",
        "accent_hover": "#60A5FA",
        "text": "#FFFFFF",
        "text_dim": "#A3A3A3",
        "header_color": "#38BDF8",
        "btn_text": "#000000",
        "console_bg": "#080808",
        "console_text": "#38BDF8",
    },
    "⚡ Obsidian Amber": {
        "bg": "#18181B",
        "card_bg": "#202024",
        "input_bg": "#27272A",
        "border": "#3F3F46",
        "checkbox_border": "#71717A",
        "accent": "#F59E0B",
        "accent_hover": "#FBBF24",
        "text": "#F4F4F5",
        "text_dim": "#A1A1AA",
        "header_color": "#F59E0B",
        "btn_text": "#18181B",
        "console_bg": "#101012",
        "console_text": "#FCD34D",
    }
}


class WorkerThread(QThread if HAS_PYSIDE6 else object):
    """Background worker for non-blocking encoding."""
    if HAS_PYSIDE6:
        progress_signal = Signal(str, float)
        finished_signal = Signal(bool, str)

    def __init__(self, job: EncodeJob):
        if HAS_PYSIDE6:
            super().__init__()
        self.job = job

    def run(self):
        pipeline = StereoForgePipeline()
        def on_progress(msg: str, pct: float):
            if HAS_PYSIDE6:
                self.progress_signal.emit(msg, pct)

        try:
            success = pipeline.run(self.job, progress_cb=on_progress)
            if HAS_PYSIDE6:
                self.finished_signal.emit(success, str(self.job.output_file))
        except Exception as e:
            if HAS_PYSIDE6:
                self.progress_signal.emit(f"❌ Error during encode: {e}", 0.0)
                self.finished_signal.emit(False, str(e))


class BatchWorkerThread(QThread if HAS_PYSIDE6 else object):
    """Background worker for batch queue processing."""
    if HAS_PYSIDE6:
        batch_progress_signal = Signal(object)
        job_progress_signal = Signal(int, str, float)
        batch_finished_signal = Signal(list)

    def __init__(self, jobs):
        if HAS_PYSIDE6:
            super().__init__()
        self.jobs = jobs
        self.pipeline = StereoForgePipeline()
        self._is_cancelled = False

    def cancel(self):
        self._is_cancelled = True

    def run(self):
        def on_batch_prog(bp: BatchProgress):
            if HAS_PYSIDE6 and not self._is_cancelled:
                self.batch_progress_signal.emit(bp)

        def on_job_prog(msg: str, pct: float):
            pass

        try:
            results = self.pipeline.run_batch(
                self.jobs,
                batch_progress_cb=on_batch_prog,
                job_progress_cb=on_job_prog,
                stop_on_error=False
            )
            if HAS_PYSIDE6:
                self.batch_finished_signal.emit(results)
        except Exception as e:
            if HAS_PYSIDE6:
                self.batch_finished_signal.emit([])


class BurnWorkerThread(QThread if HAS_PYSIDE6 else object):
    """Background worker for direct optical disc burning."""
    if HAS_PYSIDE6:
        log_signal = Signal(str)
        finished_signal = Signal(bool)

    def __init__(self, iso_path: Path, drive_target: str, speed: str, verify: bool):
        if HAS_PYSIDE6:
            super().__init__()
        self.iso_path = iso_path
        self.drive_target = drive_target
        self.speed = speed
        self.verify = verify

    def run(self):
        engine = BurnerEngine()
        success = engine.burn(
            iso_path=self.iso_path,
            drive_target=self.drive_target,
            write_speed=self.speed,
            verify=self.verify,
            log_callback=lambda msg: self.log_signal.emit(msg) if HAS_PYSIDE6 else None
        )
        if HAS_PYSIDE6:
            self.finished_signal.emit(success)


class BurnDiscDialog(QDialog if HAS_PYSIDE6 else object):
    """Interactive Direct Disc Burner Dialog."""

    def __init__(self, iso_path: Path, parent=None):
        if not HAS_PYSIDE6:
            return
        super().__init__(parent)
        self.iso_path = iso_path
        self.worker: Optional[BurnWorkerThread] = None
        self.drives: List[OpticalDrive] = []
        self.setWindowTitle("StereoForge — Direct 3D Blu-ray Disc Burner")
        self.setMinimumSize(580, 480)
        self.init_ui()

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # Header Banner
        header = QLabel("💿 Direct 3D Blu-ray Burning Suite")
        header.setFont(QFont("Segoe UI", 14, QFont.Bold))
        layout.addWidget(header)

        # ISO Info Box
        iso_box = QGroupBox("Target Disc Image (ISO)")
        iso_layout = QVBoxLayout(iso_box)
        self.iso_path_lbl = QLabel(f"<b>Path:</b> {self.iso_path}")
        self.iso_path_lbl.setWordWrap(True)
        iso_layout.addWidget(self.iso_path_lbl)

        # Sizing Advisor
        size_bytes = self.iso_path.stat().st_size if self.iso_path.exists() else 0
        advisor = DiscMediaAdvisor.analyze(size_bytes)
        badge_color = "#16A34A" if advisor["fits_bd25"] else "#D97706"
        self.size_lbl = QLabel(
            f"<b>Capacity Advisor:</b> {advisor['note']}<br>"
            f"<b>Recommended Media:</b> <span style='color: {badge_color}; font-weight: bold;'>{advisor['recommended_media']}</span>"
        )
        self.size_lbl.setWordWrap(True)
        iso_layout.addWidget(self.size_lbl)
        layout.addWidget(iso_box)

        # Drive & Settings Box
        burn_box = QGroupBox("Burning Hardware & Options")
        burn_layout = QVBoxLayout(burn_box)
        burn_layout.setSpacing(8)

        # Drive row
        d_row = QHBoxLayout()
        d_row.addWidget(QLabel("Target Optical Drive:"))
        self.drive_combo = QComboBox()
        self.refresh_drives_btn = QPushButton("🔄 Refresh")
        self.refresh_drives_btn.clicked.connect(self.populate_drives)
        d_row.addWidget(self.drive_combo, stretch=1)
        d_row.addWidget(self.refresh_drives_btn)
        burn_layout.addLayout(d_row)

        # Speed and options row
        opt_row = QHBoxLayout()
        opt_row.addWidget(QLabel("Write Speed:"))
        self.speed_combo = QComboBox()
        self.speed_combo.addItems(["2x (Recommended / Lowest Jitter)", "4x (Balanced)", "8x", "Maximum"])
        opt_row.addWidget(self.speed_combo, stretch=1)

        self.verify_cb = QCheckBox("Verify Disc After Burning")
        self.verify_cb.setChecked(True)
        opt_row.addWidget(self.verify_cb)
        burn_layout.addLayout(opt_row)

        # Detected Engine info
        engine_info = BurnerEngine().get_preferred_burner()
        eng_lbl = QLabel(f"⚡ <b>Detected Burner Engine:</b> {engine_info['label']}")
        eng_lbl.setStyleSheet("color: #64748B; font-size: 11px;")
        burn_layout.addWidget(eng_lbl)
        layout.addWidget(burn_box)

        # Console Log
        self.log_edit = QTextEdit()
        self.log_edit.setReadOnly(True)
        self.log_edit.setFixedHeight(120)
        self.log_edit.setStyleSheet("background: #0F172A; color: #38BDF8; font-family: Consolas, monospace; font-size: 11px;")
        layout.addWidget(self.log_edit)

        # Buttons
        btn_row = QHBoxLayout()
        self.burn_btn = QPushButton("🔥 Start Disc Burn")
        self.burn_btn.setFixedHeight(40)
        self.burn_btn.setFont(QFont("Segoe UI", 11, QFont.Bold))
        self.burn_btn.clicked.connect(self.start_burn)
        btn_row.addWidget(self.burn_btn, stretch=1)

        close_btn = QPushButton("Close")
        close_btn.setFixedHeight(40)
        close_btn.clicked.connect(self.reject)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

        self.populate_drives()

    def populate_drives(self):
        self.drive_combo.clear()
        self.drives = detect_optical_drives()
        if self.drives:
            for d in self.drives:
                self.drive_combo.addItem(str(d), d.drive_letter)
        else:
            self.drive_combo.addItem("No optical burner detected (Insert disc or attach USB BD burner)", "")

    def append_log(self, msg: str):
        self.log_edit.append(msg)

    def start_burn(self):
        cur_data = self.drive_combo.currentData()
        if not cur_data:
            QMessageBox.warning(self, "No Drive Selected", "Please select a valid optical writer drive.")
            return

        selected_speed = self.speed_combo.currentText().split()[0]
        verify = self.verify_cb.isChecked()

        self.burn_btn.setEnabled(False)
        self.refresh_drives_btn.setEnabled(False)
        self.append_log(f"Preparing burn: {self.iso_path.name} -> {cur_data} at {selected_speed}...")

        self.worker = BurnWorkerThread(self.iso_path, cur_data, selected_speed, verify)
        self.worker.log_signal.connect(self.append_log)
        self.worker.finished_signal.connect(self.on_burn_finished)
        self.worker.start()

    def on_burn_finished(self, success: bool):
        self.burn_btn.setEnabled(True)
        self.refresh_drives_btn.setEnabled(True)
        if success:
            self.append_log("🎉 Disc burning and verification completed successfully!")
            QMessageBox.information(self, "Burn Complete", "3D Blu-ray disc burned successfully!")
        else:
            self.append_log("❌ Disc burning failed or was aborted.")
            QMessageBox.critical(self, "Burn Failed", "Disc burning failed. Check log for details.")


class AudioTrackManagerDialog(QDialog if HAS_PYSIDE6 else object):
    """Dialog allowing users to set default audio track, rearrange stream priority, or delete tracks."""

    def __init__(self, streams: List[Dict[str, Any]], parent=None):
        if not HAS_PYSIDE6:
            return
        super().__init__(parent)
        self.original_streams = [dict(s) for s in streams]
        self.tracks = [dict(s) for s in streams]

        self.setWindowTitle("Change Default Audio & Reorder Tracks")
        self.setMinimumSize(560, 420)
        self.resize(600, 440)
        self.init_ui()

    def init_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # Header Banner
        header = QLabel("🎵 Audio Track Priority & Default Manager")
        header.setFont(QFont("Segoe UI", 13, QFont.Bold))
        layout.addWidget(header)

        desc = QLabel(
            "Home theater AVR receivers and standalone 3D Blu-ray players automatically play the "
            "<b>first audio track at the top</b> by default.<br>"
            "Rearrange tracks to set your primary surround track (e.g. 5.1/7.1), or delete tracks you do not want in the output."
        )
        desc.setWordWrap(True)
        desc.setStyleSheet("color: #4a5568; font-size: 11px;")
        layout.addWidget(desc)

        # Main content row: List on left, buttons on right
        content_row = QHBoxLayout()

        self.track_list = QListWidget()
        self.track_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.populate_list()
        self.track_list.currentRowChanged.connect(self.update_button_states)
        content_row.addWidget(self.track_list, stretch=1)

        # Action Buttons on right
        btn_box = QVBoxLayout()
        btn_box.setSpacing(8)

        self.set_default_btn = QPushButton("⭐ Set as Default")
        self.set_default_btn.setToolTip("Move selected track to the top as the primary default track.")
        self.set_default_btn.clicked.connect(self.set_selected_as_default)
        btn_box.addWidget(self.set_default_btn)

        self.move_up_btn = QPushButton("▲ Move Up")
        self.move_up_btn.clicked.connect(self.move_up)
        btn_box.addWidget(self.move_up_btn)

        self.move_down_btn = QPushButton("▼ Move Down")
        self.move_down_btn.clicked.connect(self.move_down)
        btn_box.addWidget(self.move_down_btn)

        btn_box.addSpacing(10)

        self.delete_btn = QPushButton("🗑️ Delete Track")
        self.delete_btn.setStyleSheet("color: #E53E3E;")
        self.delete_btn.setToolTip("Exclude this audio track from the final output file.")
        self.delete_btn.clicked.connect(self.delete_selected)
        btn_box.addWidget(self.delete_btn)

        self.reset_btn = QPushButton("🔄 Reset to Original")
        self.reset_btn.setToolTip("Restore original source track order and inclusions.")
        self.reset_btn.clicked.connect(self.reset_original)
        btn_box.addWidget(self.reset_btn)

        btn_box.addStretch()
        content_row.addLayout(btn_box)
        layout.addLayout(content_row)

        # Bottom Buttons
        bottom_row = QHBoxLayout()
        bottom_row.addStretch()

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        bottom_row.addWidget(cancel_btn)

        self.apply_btn = QPushButton("Apply & Save Order")
        self.apply_btn.setStyleSheet("background-color: #0284C7; color: white; font-weight: bold; padding: 6px 14px; border-radius: 4px;")
        self.apply_btn.clicked.connect(self.accept)
        bottom_row.addWidget(self.apply_btn)

        layout.addLayout(bottom_row)
        self.update_button_states()

    def populate_list(self):
        self.track_list.clear()
        for idx, t in enumerate(self.tracks):
            codec = str(t.get("codec", "unknown")).upper()
            ch = t.get("channels", 2)
            sr = t.get("sample_rate", 48000)
            lang = t.get("language", "und")
            orig_idx = t.get("audio_index", idx)
            ch_str = "5.1" if ch == 6 else ("7.1" if ch == 8 else f"{ch}.0")

            if idx == 0:
                label_text = f"★ [DEFAULT] Track 1: {codec} ({ch_str}ch, {sr}Hz, lang={lang})  [Source ID: {orig_idx}]"
            else:
                label_text = f"   Track {idx+1}: {codec} ({ch_str}ch, {sr}Hz, lang={lang})  [Source ID: {orig_idx}]"

            item = QListWidgetItem(label_text)
            item.setData(Qt.UserRole, t)
            if idx == 0:
                item.setFont(QFont("Segoe UI", 10, QFont.Bold))
                item.setForeground(QColor("#0284C7"))
            self.track_list.addItem(item)

    def set_selected_as_default(self):
        row = self.track_list.currentRow()
        if row > 0:
            track = self.tracks.pop(row)
            self.tracks.insert(0, track)
            self.populate_list()
            self.track_list.setCurrentRow(0)

    def move_up(self):
        row = self.track_list.currentRow()
        if row > 0:
            self.tracks[row], self.tracks[row - 1] = self.tracks[row - 1], self.tracks[row]
            self.populate_list()
            self.track_list.setCurrentRow(row - 1)

    def move_down(self):
        row = self.track_list.currentRow()
        if 0 <= row < len(self.tracks) - 1:
            self.tracks[row], self.tracks[row + 1] = self.tracks[row + 1], self.tracks[row]
            self.populate_list()
            self.track_list.setCurrentRow(row + 1)

    def delete_selected(self):
        row = self.track_list.currentRow()
        if 0 <= row < len(self.tracks):
            if len(self.tracks) <= 1:
                QMessageBox.warning(self, "Cannot Delete", "At least one audio track must remain.")
                return
            del self.tracks[row]
            self.populate_list()
            new_row = min(row, len(self.tracks) - 1)
            self.track_list.setCurrentRow(new_row)

    def reset_original(self):
        self.tracks = [dict(s) for s in self.original_streams]
        self.populate_list()
        self.track_list.setCurrentRow(0)

    def update_button_states(self):
        row = self.track_list.currentRow()
        n = len(self.tracks)
        has_sel = 0 <= row < n
        self.set_default_btn.setEnabled(has_sel and row > 0)
        self.move_up_btn.setEnabled(has_sel and row > 0)
        self.move_down_btn.setEnabled(has_sel and row < n - 1)
        self.delete_btn.setEnabled(has_sel and n > 1)

    def get_configured_tracks(self) -> List[Dict[str, Any]]:
        return self.tracks


class StereoForgeWindow(QMainWindow if HAS_PYSIDE6 else object):
    """Main Application Window for StereoForge."""

    def __init__(self):
        if not HAS_PYSIDE6:
            raise RuntimeError("PySide6 is required to run the graphical interface.")
        super().__init__()

        self.settings = QSettings("StereoForge", "StereoForgeGUI")
        self.setWindowTitle(f"StereoForge v{__version__} - Stereoscopic 3D MVC Suite")
        self.resize(1200, 780)
        self.setMinimumSize(960, 640)

        self.input_file: Optional[Path] = None
        self.right_file: Optional[Path] = None
        self.worker: Optional[WorkerThread] = None
        self.current_profile: Optional[MediaProfile] = None
        self.current_audio_streams: List[Dict[str, Any]] = []
        self.swap_eyes: bool = False

        self.batch_jobs = []
        self.batch_worker = None

        self.init_ui()

        # Load persisted theme (Default: ☀️ Clean Light)
        saved_theme = self.settings.value("theme", "☀️ Clean Light")
        if saved_theme in THEMES:
            idx = list(THEMES.keys()).index(saved_theme)
            self.theme_combo.setCurrentIndex(idx)
            self.apply_theme(saved_theme)
        else:
            self.apply_theme("☀️ Clean Light")

    def init_ui(self):
        main_widget = QWidget()
        self.setCentralWidget(main_widget)
        root_layout = QVBoxLayout(main_widget)
        root_layout.setSpacing(10)
        root_layout.setContentsMargins(16, 14, 16, 14)

        # Top Bar: Header + Theme Switcher
        top_bar = QHBoxLayout()
        header_vbox = QVBoxLayout()
        header_vbox.setSpacing(2)

        self.header_label = QLabel("StereoForge")
        self.header_label.setFont(QFont("Segoe UI", 22, QFont.Bold))
        header_vbox.addWidget(self.header_label)

        self.subhead_label = QLabel("Imagined by writesimply.bcc • Coded by Gemini • Audio by Subwoofa")
        self.subhead_label.setFont(QFont("Segoe UI", 10))
        header_vbox.addWidget(self.subhead_label)
        top_bar.addLayout(header_vbox, stretch=1)

        # Theme Selector in Top Bar
        theme_box = QHBoxLayout()
        theme_lbl = QLabel("🎨 Theme:")
        theme_lbl.setFont(QFont("Segoe UI", 10, QFont.Bold))
        self.theme_combo = QComboBox()
        self.theme_combo.addItems(list(THEMES.keys()))
        self.theme_combo.currentTextChanged.connect(self.on_theme_changed)
        self.theme_combo.setFixedWidth(165)
        theme_box.addWidget(theme_lbl)
        theme_box.addWidget(self.theme_combo)
        top_bar.addLayout(theme_box)

        root_layout.addLayout(top_bar)

        # Hardware & Native Engine Status Bar
        engine_bar = QHBoxLayout()
        engine_bar.setSpacing(10)

        hw_enc = detect_best_h264_encoder()
        gpu_badge = f"⚡ GPU: {hw_enc.upper()} Active" if hw_enc != "libx264" else "💻 CPU: libx264"
        self.gpu_status_lbl = QLabel(gpu_badge)
        self.gpu_status_lbl.setStyleSheet("background: rgba(34, 197, 94, 0.15); color: #16A34A; font-weight: bold; font-size: 11px; padding: 4px 10px; border-radius: 6px; border: 1px solid rgba(34, 197, 94, 0.3);")

        c_available = NativeMVCEngine.is_available()
        c_badge = "⚡ stereoforge-core (C/C++): Active" if c_available else "⚠️ stereoforge-core: Inactive"
        self.c_status_lbl = QLabel(c_badge)
        self.c_status_lbl.setStyleSheet("background: rgba(14, 165, 233, 0.15); color: #0284C7; font-weight: bold; font-size: 11px; padding: 4px 10px; border-radius: 6px; border: 1px solid rgba(14, 165, 233, 0.3);")

        tsmuxer_bin = find_tsmuxer()
        import shutil
        ts_ok = shutil.which(tsmuxer_bin) is not None or Path(tsmuxer_bin).is_file()
        ts_badge = "💿 tsMuxeR: Ready (3D BD / ISO)" if ts_ok else "💿 tsMuxeR: Not Found"
        self.ts_status_lbl = QLabel(ts_badge)
        self.ts_status_lbl.setStyleSheet("background: rgba(168, 85, 247, 0.15); color: #9333EA; font-weight: bold; font-size: 11px; padding: 4px 10px; border-radius: 6px; border: 1px solid rgba(168, 85, 247, 0.3);")

        subwoofa_bin = find_subwoofa()
        sub_ok = shutil.which(subwoofa_bin) is not None or Path(subwoofa_bin).is_file()
        sub_badge = "🔊 Subwoofa: Active (DTS-HD MA)" if sub_ok else "🔊 Subwoofa: Not Found (LPCM Fallback)"
        self.sub_status_lbl = QLabel(sub_badge)
        self.sub_status_lbl.setToolTip("DTS-HD Master Audio authoring engine by Callum (@callumcomplains)")
        self.sub_status_lbl.setStyleSheet("background: rgba(234, 179, 8, 0.15); color: #CA8A04; font-weight: bold; font-size: 11px; padding: 4px 10px; border-radius: 6px; border: 1px solid rgba(234, 179, 8, 0.3);")

        engine_bar.addWidget(self.gpu_status_lbl)
        engine_bar.addWidget(self.c_status_lbl)
        engine_bar.addWidget(self.ts_status_lbl)
        engine_bar.addWidget(self.sub_status_lbl)
        engine_bar.addStretch()

        root_layout.addLayout(engine_bar)

        # Global Temp Workspace Selector (persisted via QSettings, applies to Single & Batch)
        temp_bar = QHBoxLayout()
        temp_bar.setSpacing(8)
        temp_lbl = QLabel("🗂️ Temp Folder:")
        temp_lbl.setFont(QFont("Segoe UI", 9, QFont.Bold))
        temp_lbl.setToolTip(
            "Directory where temporary Pass 1 / Pass 2 / muxing files are written during encoding. "
            "Leave blank to automatically use the output file's drive."
        )
        self.temp_dir_edit = QLineEdit()
        self.temp_dir_edit.setPlaceholderText("Auto (alongside output file — avoids filling C:\\Temp)")
        saved_temp = str(self.settings.value("temp_dir", "") or "").strip()
        if saved_temp:
            self.temp_dir_edit.setText(saved_temp)
        self.temp_dir_edit.textChanged.connect(self.on_temp_dir_changed)

        temp_browse_btn = QPushButton("Browse...")
        temp_browse_btn.setFixedWidth(82)
        temp_browse_btn.clicked.connect(self.browse_temp_dir)

        temp_clear_btn = QPushButton("Auto")
        temp_clear_btn.setFixedWidth(56)
        temp_clear_btn.setToolTip("Clear custom temp folder and automatically use the output file's drive.")
        temp_clear_btn.clicked.connect(lambda: self.temp_dir_edit.clear())

        self.temp_space_lbl = QLabel("")
        self.temp_space_lbl.setStyleSheet("font-size: 11px; font-weight: bold; padding: 2px 6px;")

        temp_bar.addWidget(temp_lbl)
        temp_bar.addWidget(self.temp_dir_edit, stretch=1)
        temp_bar.addWidget(temp_browse_btn)
        temp_bar.addWidget(temp_clear_btn)
        temp_bar.addWidget(self.temp_space_lbl)
        root_layout.addLayout(temp_bar)
        self.update_temp_dir_space_label()

        # Main Splitter (Left Column ~50%, Right Column ~50%)
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)

        # ==========================================
        # LEFT COLUMN: Pipeline Configuration
        # ==========================================
        left_container = QWidget()
        left_layout = QVBoxLayout(left_container)
        left_layout.setContentsMargins(0, 0, 8, 0)
        left_layout.setSpacing(10)

        # 1. Input 3D Media Box
        drop_box = QGroupBox("📁 1. Input 3D Media")
        drop_layout = QVBoxLayout(drop_box)
        drop_layout.setSpacing(8)

        file_row = QHBoxLayout()
        self.file_label = QLabel("Left Eye: No file selected")
        self.file_label.setStyleSheet("font-size: 13px; font-weight: 500;")
        browse_btn = QPushButton("Browse...")
        browse_btn.clicked.connect(self.browse_file)
        file_row.addWidget(self.file_label, stretch=1)
        file_row.addWidget(browse_btn)
        drop_layout.addLayout(file_row)

        right_row = QHBoxLayout()
        self.right_file_label = QLabel("Right Eye: (Auto-detected or packed)")
        self.right_file_label.setStyleSheet("font-size: 12px;")
        browse_right_btn = QPushButton("Browse Right...")
        browse_right_btn.clicked.connect(self.browse_right_file)
        right_row.addWidget(self.right_file_label, stretch=1)
        right_row.addWidget(browse_right_btn)
        drop_layout.addLayout(right_row)

        layout_row = QHBoxLayout()
        layout_row.addWidget(QLabel("3D Layout:"))
        self.layout_combo = QComboBox()
        self.layout_combo.addItems([
            "Auto-Detect (Aspect ratio & filename)",
            "Side-by-Side (SBS / Half-SBS / 4K SBS)",
            "Top-and-Bottom (TAB / Over-Under / 4K TAB)",
            "Separate Left & Right Files (Dual Files)"
        ])
        layout_row.addWidget(self.layout_combo, stretch=1)
        drop_layout.addLayout(layout_row)

        preview_row = QHBoxLayout()
        self.preview_btn = QPushButton("👓 Preview 3D Anaglyph (Check Eye Orientation)")
        self.preview_btn.setFixedHeight(34)
        self.preview_btn.setFont(QFont("Segoe UI", 10, QFont.Bold))
        self.preview_btn.clicked.connect(self.open_anaglyph_preview)
        preview_row.addWidget(self.preview_btn)
        drop_layout.addLayout(preview_row)

        left_layout.addWidget(drop_box)

        # 2. Encoding Profile & Bitrate Box
        settings_box = QGroupBox("⚙️ 2. Encoding Profile & Bitrate")
        set_layout = QVBoxLayout(settings_box)
        set_layout.setSpacing(8)

        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Preset:"))
        self.preset_combo = QComboBox()
        self.preset_combo.addItems([
            "VR & Home Streaming (CRF / 20 Mbps) - Recommended",
            "Strict BD-50 Disc (40 Mbps VBV Cap)",
            "Strict BD-25 Disc (23 Mbps VBV Cap)",
            "Custom / Uncapped Bitrate"
        ])
        self.preset_combo.currentIndexChanged.connect(self.on_preset_changed)
        preset_row.addWidget(self.preset_combo, stretch=1)
        set_layout.addLayout(preset_row)

        slider_row = QHBoxLayout()
        self.bitrate_label = QLabel("Target Bitrate: 35 Mbps (Left: 24.5 Mbps | Right: 10.5 Mbps)")
        slider_row.addWidget(self.bitrate_label)
        set_layout.addLayout(slider_row)

        self.bitrate_slider = QSlider(Qt.Horizontal)
        self.bitrate_slider.setRange(5, 80)
        self.bitrate_slider.setValue(35)
        self.bitrate_slider.valueChanged.connect(self.on_bitrate_changed)
        set_layout.addWidget(self.bitrate_slider)

        engine_row = QHBoxLayout()
        engine_row.addWidget(QLabel("Engine Mode:"))
        self.engine_mode_combo = QComboBox()
        self.engine_mode_combo.addItems([
            "🔬 True MVC Inter-View Engine (stereoforge-core) - Recommended",
            "🚀 GPU Hardware Turbo (Fastest Simulcast Dual-Stream)"
        ])
        engine_row.addWidget(self.engine_mode_combo, stretch=1)
        set_layout.addLayout(engine_row)

        hw_row = QHBoxLayout()
        hw_row.addWidget(QLabel("GPU Hardware:"))
        self.hw_encoder_combo = QComboBox()
        self.populate_hardware_encoders()
        self.hw_encoder_combo.currentIndexChanged.connect(self.on_hw_encoder_changed)
        hw_row.addWidget(self.hw_encoder_combo, stretch=1)
        set_layout.addLayout(hw_row)

        opts_row = QHBoxLayout()
        self.auto_fix_inverted_cb = QCheckBox("Auto-Fix Inverted Eyes")
        self.auto_fix_inverted_cb.setChecked(False)
        self.auto_fix_inverted_cb.setToolTip(
            "Automatically samples video frames to detect and correct swapped Left/Right channels during encoding "
            "(disabled by default; use Preview 3D Anaglyph to verify visually)"
        )
        self.bluray_cap_cb = QCheckBox("Strict Blu-ray VBV Cap (Max 40 Mbps)")
        self.bluray_cap_cb.setChecked(False)
        opts_row.addWidget(self.auto_fix_inverted_cb)
        opts_row.addWidget(self.bluray_cap_cb)
        opts_row.addStretch()
        set_layout.addLayout(opts_row)

        left_layout.addWidget(settings_box)

        # 3. Output Destination & Metadata Box
        output_box = QGroupBox("💾 3. Output Settings & Destination")
        out_layout = QVBoxLayout(output_box)
        out_layout.setSpacing(8)

        fmt_row = QHBoxLayout()
        fmt_row.addWidget(QLabel("Output Container:"))
        self.output_format_combo = QComboBox()
        self.output_format_combo.addItems([
            "3D MVC Matroska (.mkv) — Meta Quest, Vision Pro, 4XVR, VLC",
            "3D Blu-ray ISO (.iso) — Physical 3D Disc & Projectors (tsMuxeR)",
            "3D Blu-ray Folder (BDMV) — Directory Structure (tsMuxeR)"
        ])
        self.output_format_combo.currentIndexChanged.connect(self.on_output_format_changed)
        fmt_row.addWidget(self.output_format_combo, stretch=1)
        out_layout.addLayout(fmt_row)

        self.format_note_lbl = QLabel("💡 Matroska (.mkv): Universal dual-track/MVC for Quest, Vision Pro, 4XVR, VLC. Supports arbitrary framerates (24, 30, 48, 60 fps).")
        self.format_note_lbl.setWordWrap(True)
        self.format_note_lbl.setStyleSheet("font-size: 11px; color: #64748B; padding: 2px 4px;")
        out_layout.addWidget(self.format_note_lbl)

        dest_row = QHBoxLayout()
        dest_row.addWidget(QLabel("Save To:"))
        self.output_path_edit = QLineEdit()
        self.output_path_edit.setPlaceholderText("Select input file or click Browse...")
        browse_out_btn = QPushButton("Browse...")
        browse_out_btn.clicked.connect(self.browse_output_file)
        dest_row.addWidget(self.output_path_edit, stretch=1)
        dest_row.addWidget(browse_out_btn)
        out_layout.addLayout(dest_row)

        title_row = QHBoxLayout()
        title_row.addWidget(QLabel("Title (Optional):"))
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("Leave blank to display filename in players...")
        title_row.addWidget(self.title_edit, stretch=1)
        out_layout.addLayout(title_row)

        chap_row = QHBoxLayout()
        chap_row.addWidget(QLabel("Chapters:"))
        self.chapter_mode_combo = QComboBox()
        self.chapter_mode_combo.addItems([
            "Auto-Preserve Source (or Interval 5m)",
            "Interval: Every 5 minutes",
            "Interval: Every 10 minutes",
            "Disabled (No Chapters)"
        ])
        chap_row.addWidget(self.chapter_mode_combo, stretch=1)
        out_layout.addLayout(chap_row)

        # Audio Input Row
        self.audio_input_row = QHBoxLayout()
        self.audio_in_lbl = QLabel("Audio Input:")
        self.audio_in_lbl.setToolTip("Detected audio stream(s) in source media.")
        self.audio_input_row.addWidget(self.audio_in_lbl)

        # 1) If single audio input (or none), show label (no drop down menu)
        self.audio_input_label = QLabel("None (No file loaded)")
        self.audio_input_label.setStyleSheet("color: #4a5568; font-weight: bold;")
        self.audio_input_row.addWidget(self.audio_input_label, stretch=1)

        # If two or more audio inputs, show drop down menu
        self.audio_input_combo = QComboBox()
        self.audio_input_combo.setVisible(False)
        self.audio_input_combo.currentIndexChanged.connect(self.on_audio_input_changed)
        self.audio_input_row.addWidget(self.audio_input_combo, stretch=1)

        # Button: Change Default Audio (only appears if there are 2 or more audio tracks)
        self.change_default_audio_btn = QPushButton("Change Default Audio...")
        self.change_default_audio_btn.setToolTip("Rearrange track priority, set primary default audio track for AVR/Blu-ray players, or delete unwanted tracks.")
        self.change_default_audio_btn.setVisible(False)
        self.change_default_audio_btn.clicked.connect(self.open_audio_track_manager)
        self.audio_input_row.addWidget(self.change_default_audio_btn)

        out_layout.addLayout(self.audio_input_row)

        # Audio Output Row
        self.audio_output_row = QHBoxLayout()
        self.audio_out_lbl = QLabel("Audio Output:")
        self.audio_out_lbl.setToolTip("Target audio output handling: Passthrough, DTS-HD MA, or Dolby TrueHD.")
        self.audio_output_row.addWidget(self.audio_out_lbl)

        # 2) Audio Output is shown as a drop down menu
        # 4) Audio drop down menu has Passthrough, DTS-HD MA, and Dolby TrueHD
        self.audio_output_combo = QComboBox()
        self.audio_output_combo.addItems([
            "Passthrough",
            "DTS-HD MA",
            "Dolby TrueHD"
        ])
        self.audio_output_combo.currentIndexChanged.connect(self.on_audio_output_changed)
        self.audio_output_row.addWidget(self.audio_output_combo, stretch=1)
        out_layout.addLayout(self.audio_output_row)

        # 3) Inform the user about audio encoding status
        self.audio_info_note = QLabel("ℹ️ Passthrough: Encoded audio streams will pass through bit-perfect without re-encoding.")
        self.audio_info_note.setStyleSheet("color: #718096; font-size: 11px; font-style: italic; margin-left: 2px;")
        out_layout.addWidget(self.audio_info_note)

        left_layout.addWidget(output_box)
        left_layout.addStretch()

        # Wrap left side in a scroll area to guarantee nothing ever gets clipped
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.NoFrame)
        left_scroll.setWidget(left_container)
        splitter.addWidget(left_scroll)

        # ==========================================
        # RIGHT COLUMN: Action & Real-Time Monitor
        # ==========================================
        right_container = QWidget()
        right_layout = QVBoxLayout(right_container)
        right_layout.setContentsMargins(8, 0, 0, 0)
        right_layout.setSpacing(10)

        monitor_box = QGroupBox("🚀 4. Process & Real-Time Monitor")
        mon_layout = QVBoxLayout(monitor_box)
        mon_layout.setSpacing(10)

        # Action Buttons (Start + Burn)
        action_row = QHBoxLayout()
        self.start_btn = QPushButton("🚀 Start 3D Encode")
        self.start_btn.setFixedHeight(50)
        self.start_btn.setFont(QFont("Segoe UI", 13, QFont.Bold))
        self.start_btn.setCursor(Qt.PointingHandCursor)
        self.start_btn.clicked.connect(self.start_encode)
        action_row.addWidget(self.start_btn, stretch=3)

        self.burn_btn = QPushButton("🔥 Burn ISO...")
        self.burn_btn.setFixedHeight(50)
        self.burn_btn.setFont(QFont("Segoe UI", 11, QFont.Bold))
        self.burn_btn.setCursor(Qt.PointingHandCursor)
        self.burn_btn.setToolTip("Directly burn 3D Blu-ray ISO to a physical BD-R / BD-RE disc")
        self.burn_btn.clicked.connect(self.on_burn_clicked)
        action_row.addWidget(self.burn_btn, stretch=1)
        mon_layout.addLayout(action_row)

        # Status Label + Progress Bar
        status_row = QHBoxLayout()
        self.status_label = QLabel("Status: Ready to encode")
        self.status_label.setFont(QFont("Segoe UI", 10, QFont.Bold))
        status_row.addWidget(self.status_label)
        mon_layout.addLayout(status_row)

        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedHeight(26)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        mon_layout.addWidget(self.progress_bar)

        # Console Header + Action Buttons
        log_header = QHBoxLayout()
        log_lbl = QLabel("Execution Log:")
        log_lbl.setFont(QFont("Segoe UI", 10, QFont.Bold))
        log_header.addWidget(log_lbl)
        log_header.addStretch()

        copy_btn = QPushButton("📋 Copy Log")
        copy_btn.setFixedHeight(26)
        copy_btn.clicked.connect(self.copy_log)
        clear_btn = QPushButton("🗑️ Clear")
        clear_btn.setFixedHeight(26)
        clear_btn.clicked.connect(self.clear_log)
        log_header.addWidget(copy_btn)
        log_header.addWidget(clear_btn)
        mon_layout.addLayout(log_header)

        # Expandable Real-Time Console Log
        self.console = QTextEdit()
        self.console.setReadOnly(True)
        self.console.setFont(QFont("Consolas", 10))
        self.console.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        mon_layout.addWidget(self.console, stretch=1)

        right_layout.addWidget(monitor_box)
        splitter.addWidget(right_container)

        # 50/50 initial proportion
        splitter.setSizes([550, 550])

        # Main Tab Widget (Single File vs Batch Queue)
        self.tab_widget = QTabWidget()

        # Tab 1: Single File
        single_tab = QWidget()
        single_layout = QVBoxLayout(single_tab)
        single_layout.setContentsMargins(0, 8, 0, 0)
        single_layout.addWidget(splitter)
        self.tab_widget.addTab(single_tab, "🎬 Single File")

        # Tab 2: Batch Queue
        batch_tab = self.create_batch_tab()
        self.tab_widget.addTab(batch_tab, "📋 Batch Queue")

        root_layout.addWidget(self.tab_widget, stretch=1)

    def create_batch_tab(self) -> QWidget:
        batch_widget = QWidget()
        batch_layout = QVBoxLayout(batch_widget)
        batch_layout.setSpacing(10)
        batch_layout.setContentsMargins(0, 8, 0, 0)

        # Batch Toolbar - Row 1: File Actions & Suffix
        batch_actions_bar = QHBoxLayout()
        batch_actions_bar.setSpacing(8)

        add_files_btn = QPushButton("➕ Add Video Files...")
        add_files_btn.clicked.connect(self.batch_add_files)
        add_folder_btn = QPushButton("📂 Add Folder...")
        add_folder_btn.clicked.connect(self.batch_add_folder)
        remove_btn = QPushButton("❌ Remove Selected")
        remove_btn.clicked.connect(self.batch_remove_selected)
        clear_btn = QPushButton("🧹 Clear All")
        clear_btn.clicked.connect(self.batch_clear_all)

        batch_actions_bar.addWidget(add_files_btn)
        batch_actions_bar.addWidget(add_folder_btn)
        batch_actions_bar.addWidget(remove_btn)
        batch_actions_bar.addWidget(clear_btn)
        batch_actions_bar.addStretch()

        suffix_lbl = QLabel("Output Suffix:")
        self.batch_suffix_edit = QLineEdit("_3D")
        self.batch_suffix_edit.setFixedWidth(80)
        self.batch_suffix_edit.setToolTip("Filename suffix appended to batch outputs (e.g. _3D, [3D], or leave blank).")
        self.batch_suffix_edit.textChanged.connect(self.on_batch_suffix_changed)
        batch_actions_bar.addWidget(suffix_lbl)
        batch_actions_bar.addWidget(self.batch_suffix_edit)
        batch_layout.addLayout(batch_actions_bar)

        # Table Widget (8 Columns: Detailed Overview & Live Selection)
        self.batch_table = QTableWidget()
        self.batch_table.setColumnCount(8)
        self.batch_table.setHorizontalHeaderLabels([
            "#", "Status", "Input Media", "3D Format", "Audio Configuration", "Bitrate", "Engine", "Target Output"
        ])
        self.batch_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.batch_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.batch_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.batch_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.batch_table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.batch_table.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeToContents)
        self.batch_table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeToContents)
        self.batch_table.horizontalHeader().setSectionResizeMode(7, QHeaderView.Stretch)
        self.batch_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.batch_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.batch_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.batch_table.itemSelectionChanged.connect(self.on_batch_row_selected)

        batch_layout.addWidget(self.batch_table, stretch=1)

        # Selected Item Settings (Per-file Customization Panel)
        self.selected_job_box = QGroupBox("⚙️ Selected Item Settings (Customize File)")
        self.selected_job_box.setEnabled(False)
        sel_box_layout = QVBoxLayout(self.selected_job_box)
        sel_box_layout.setSpacing(8)

        # Header Row: File Label + Reset Button
        sel_header_row = QHBoxLayout()
        self.sel_file_lbl = QLabel("No file selected. Click a row in the table above to customize its individual settings.")
        self.sel_file_lbl.setStyleSheet("font-weight: bold; font-size: 11px;")
        sel_header_row.addWidget(self.sel_file_lbl)
        sel_header_row.addStretch()

        self.sel_reset_btn = QPushButton("🔄 Reset to Batch Defaults")
        self.sel_reset_btn.setToolTip("Revert this file's individual settings back to the batch top bar defaults.")
        self.sel_reset_btn.clicked.connect(self.on_selected_job_reset_defaults)
        sel_header_row.addWidget(self.sel_reset_btn)
        sel_box_layout.addLayout(sel_header_row)

        # Row 1: Output Filename, Destination & Title Tag
        sel_name_row = QHBoxLayout()
        sel_name_row.setSpacing(8)
        sel_name_row.addWidget(QLabel("Output File:"))
        self.sel_name_edit = QLineEdit()
        self.sel_name_edit.setPlaceholderText("Enter custom output filename (e.g. MyMovie_3D.mkv)...")
        self.sel_name_edit.textEdited.connect(self.on_selected_job_name_edited)
        self.sel_name_edit.editingFinished.connect(self.on_selected_job_name_finished)
        sel_name_row.addWidget(self.sel_name_edit, stretch=1)

        self.sel_browse_out_btn = QPushButton("📁 Browse...")
        self.sel_browse_out_btn.setToolTip("Select custom output destination or filename for this file.")
        self.sel_browse_out_btn.clicked.connect(self.on_selected_job_browse_output)
        sel_name_row.addWidget(self.sel_browse_out_btn)

        sel_name_row.addWidget(QLabel("Title / Tag:"))
        self.sel_title_edit = QLineEdit()
        self.sel_title_edit.setPlaceholderText("Optional MKV title tag (blank = use filename)...")
        self.sel_title_edit.setToolTip("Metadata title tag written to MKV container (leave blank to display filename in players).")
        self.sel_title_edit.textEdited.connect(self.on_selected_job_title_edited)
        sel_name_row.addWidget(self.sel_title_edit, stretch=1)
        sel_box_layout.addLayout(sel_name_row)

        # Row 1: Format, Engine, Audio Output, Auto-Fix
        sel_controls_row = QHBoxLayout()
        sel_controls_row.setSpacing(10)

        sel_controls_row.addWidget(QLabel("Output Format:"))
        self.sel_fmt_combo = QComboBox()
        self.sel_fmt_combo.addItems(["3D Matroska (.mkv)", "3D Blu-ray ISO (.iso)"])
        self.sel_fmt_combo.currentIndexChanged.connect(self.on_selected_job_format_changed)
        sel_controls_row.addWidget(self.sel_fmt_combo)

        sel_controls_row.addWidget(QLabel("Engine:"))
        self.sel_eng_combo = QComboBox()
        self.sel_eng_combo.addItems(["🔬 True MVC (stereoforge-core)", "🚀 GPU Hardware Turbo"])
        self.sel_eng_combo.currentIndexChanged.connect(self.on_selected_job_engine_changed)
        sel_controls_row.addWidget(self.sel_eng_combo)

        sel_controls_row.addWidget(QLabel("Audio Output:"))
        self.sel_audio_combo = QComboBox()
        self.sel_audio_combo.addItems(["Passthrough", "DTS-HD MA", "Dolby TrueHD"])
        self.sel_audio_combo.currentIndexChanged.connect(self.on_selected_job_audio_changed)
        sel_controls_row.addWidget(self.sel_audio_combo)

        self.sel_auto_fix_cb = QCheckBox("Auto-Fix Inverted")
        self.sel_auto_fix_cb.stateChanged.connect(self.on_selected_job_auto_fix_changed)
        sel_controls_row.addWidget(self.sel_auto_fix_cb)

        sel_controls_row.addStretch()
        sel_box_layout.addLayout(sel_controls_row)

        # Row 2: Bitrate Preset, Interactive Slider & Live Left/Right Allocation
        sel_bitrate_row = QHBoxLayout()
        sel_bitrate_row.setSpacing(10)

        sel_bitrate_row.addWidget(QLabel("Bitrate Preset:"))
        self.sel_bitrate_combo = QComboBox()
        self.sel_bitrate_combo.addItems([
            "20 Mbps (VR & Streaming)",
            "23 Mbps (BD-25 Standard)",
            "35 Mbps (Standard HQ)",
            "40 Mbps (BD-50 Max VBV)",
            "Custom Bitrate"
        ])
        self.sel_bitrate_combo.currentIndexChanged.connect(self.on_selected_job_bitrate_combo_changed)
        sel_bitrate_row.addWidget(self.sel_bitrate_combo)

        sel_bitrate_row.addWidget(QLabel("Slider:"))
        self.sel_bitrate_slider = QSlider(Qt.Horizontal)
        self.sel_bitrate_slider.setRange(5, 80)
        self.sel_bitrate_slider.setValue(35)
        self.sel_bitrate_slider.setTickPosition(QSlider.TicksBelow)
        self.sel_bitrate_slider.setTickInterval(5)
        self.sel_bitrate_slider.valueChanged.connect(self.on_selected_job_bitrate_slider_changed)
        sel_bitrate_row.addWidget(self.sel_bitrate_slider, stretch=2)

        self.sel_bitrate_val_lbl = QLabel("35 Mbps (Left: 24.5 Mbps | Right: 10.5 Mbps)")
        self.sel_bitrate_val_lbl.setFont(QFont("Segoe UI", 9, QFont.Bold))
        self.sel_bitrate_val_lbl.setStyleSheet("min-width: 230px;")
        sel_bitrate_row.addWidget(self.sel_bitrate_val_lbl)

        sel_box_layout.addLayout(sel_bitrate_row)

        # Row 3: Action Buttons (Audio Reordering & 3D Preview) + Sidecar / Summary Note
        sel_actions_row = QHBoxLayout()
        sel_actions_row.setSpacing(8)

        self.sel_audio_btn = QPushButton("🎵 Change Default Audio / Reorder Tracks...")
        self.sel_audio_btn.setToolTip("Set primary default audio track (e.g. 5.1/7.1 surround), rearrange track priority, or delete tracks for this file.")
        self.sel_audio_btn.clicked.connect(self.on_selected_job_manage_audio)
        sel_actions_row.addWidget(self.sel_audio_btn)

        self.sel_preview_btn = QPushButton("👁️ Preview 3D (Anaglyph)...")
        self.sel_preview_btn.setToolTip("Preview stereoscopic 3D depth and check eye orientation for this file.")
        self.sel_preview_btn.clicked.connect(self.on_selected_job_preview)
        sel_actions_row.addWidget(self.sel_preview_btn)

        self.sel_note_lbl = QLabel("")
        self.sel_note_lbl.setStyleSheet("color: #475569; font-size: 11px; padding: 3px 8px; border-radius: 4px;")
        sel_actions_row.addWidget(self.sel_note_lbl, stretch=1)

        sel_box_layout.addLayout(sel_actions_row)
        batch_layout.addWidget(self.selected_job_box)

        # Bottom Batch Monitor & Action Area
        bottom_box = QVBoxLayout()
        bottom_box.setSpacing(6)

        status_row = QHBoxLayout()
        self.batch_status_lbl = QLabel("Batch Queue: 0 jobs queued (Idle)")
        self.batch_status_lbl.setFont(QFont("Segoe UI", 10, QFont.Bold))
        status_row.addWidget(self.batch_status_lbl)
        status_row.addStretch()

        self.batch_open_output_btn = QPushButton("📂 Open Output Folder")
        self.batch_open_output_btn.setEnabled(False)
        self.batch_open_output_btn.clicked.connect(self.open_batch_output_folder)
        status_row.addWidget(self.batch_open_output_btn)

        self.batch_burn_btn = QPushButton("🔥 Burn Selected ISO...")
        self.batch_burn_btn.clicked.connect(self.on_batch_burn_clicked)
        status_row.addWidget(self.batch_burn_btn)
        bottom_box.addLayout(status_row)

        self.batch_progress_bar = QProgressBar()
        self.batch_progress_bar.setFixedHeight(24)
        self.batch_progress_bar.setRange(0, 100)
        self.batch_progress_bar.setValue(0)
        bottom_box.addWidget(self.batch_progress_bar)

        btn_row = QHBoxLayout()
        self.batch_start_btn = QPushButton("🚀 Start Batch Queue")
        self.batch_start_btn.setFixedHeight(44)
        self.batch_start_btn.setFont(QFont("Segoe UI", 12, QFont.Bold))
        self.batch_start_btn.clicked.connect(self.start_batch_encode)
        btn_row.addWidget(self.batch_start_btn, stretch=3)

        self.batch_stop_btn = QPushButton("⏹️ Cancel Batch")
        self.batch_stop_btn.setFixedHeight(44)
        self.batch_stop_btn.setFont(QFont("Segoe UI", 11, QFont.Bold))
        self.batch_stop_btn.setEnabled(False)
        self.batch_stop_btn.clicked.connect(self.stop_batch_encode)
        btn_row.addWidget(self.batch_stop_btn, stretch=1)

        bottom_box.addLayout(btn_row)
        batch_layout.addLayout(bottom_box)

        return batch_widget

    def batch_add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Select 3D Video Files for Batch Queue",
            "",
            "Video Files (*.mp4 *.mkv *.mov *.avi *.mts *.m2ts *.ts)"
        )
        if not paths:
            return

        output_format = "mkv"
        engine_mode = "native_mvc"
        bitrate = 35
        auto_fix = False

        suffix = self.batch_suffix_edit.text().rstrip() if hasattr(self, "batch_suffix_edit") else "_3D"

        for p_str in paths:
            p = Path(p_str)
            if any(j.input_file == p for j in self.batch_jobs):
                continue

            matched_right = find_matching_eye_file(p)
            paired = None
            if matched_right and matched_right.exists() and matched_right != p:
                paired = matched_right

            out_dir = p.parent / "StereoForge_Output"
            out_dir.mkdir(parents=True, exist_ok=True)
            stem = p.stem.replace("_left", "").replace("_Left", "").replace("_L", "")
            out_file = out_dir / f"{stem}{suffix}.{output_format}"

            job = EncodeJob(
                input_file=p,
                output_file=out_file,
                right_file=paired,
                target_bitrate_mbps=bitrate,
                strict_bluray=(output_format == "iso" or bitrate in (23, 40)),
                auto_detect_inverted_eyes=auto_fix,
                engine_mode=engine_mode,
                lossless_audio_format="passthrough"
            )
            job._customized = False
            self.batch_jobs.append(job)

        self.refresh_batch_table()

    def batch_add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Select Folder Containing 3D Videos")
        if not folder:
            return

        folder_path = Path(folder)
        output_format = "mkv"
        engine_mode = "native_mvc"
        bitrate = 35
        auto_fix = False
        suffix = self.batch_suffix_edit.text().rstrip() if hasattr(self, "batch_suffix_edit") else "_3D"
        out_dir = folder_path / "StereoForge_Output"
        out_dir.mkdir(parents=True, exist_ok=True)

        scanned = scan_batch_jobs(
            batch_dir=folder_path,
            output_dir=out_dir,
            output_format=output_format,
            bitrate=bitrate,
            strict_bluray=(output_format == "iso" or bitrate in (23, 40)),
            auto_detect_inverted_eyes=auto_fix,
            engine_mode=engine_mode
        )
        for job in scanned:
            if not any(j.input_file == job.input_file for j in self.batch_jobs):
                if suffix != "_3D":
                    stem = job.output_file.stem.removesuffix("_3D")
                    job.output_file = job.output_file.with_name(f"{stem}{suffix}.{output_format}")
                job._customized = False
                job.lossless_audio_format = "passthrough"
                self.batch_jobs.append(job)

        self.refresh_batch_table()

    def batch_remove_selected(self):
        selected_rows = sorted(set(idx.row() for idx in self.batch_table.selectedIndexes()), reverse=True)
        for row in selected_rows:
            if 0 <= row < len(self.batch_jobs):
                del self.batch_jobs[row]
        self.refresh_batch_table()
        self.on_batch_row_selected()

    def batch_clear_all(self):
        if self.batch_worker and self.batch_worker.isRunning():
            self.stop_batch_encode()
        self.batch_jobs.clear()
        self.refresh_batch_table()
        self.on_batch_row_selected()

    def on_batch_suffix_changed(self, new_suffix: str):
        """Live-updates output filenames for non-customized pending jobs when Output Suffix changes."""
        suffix = new_suffix.rstrip()
        selected_idx = self.get_selected_batch_job_index()
        for idx, job in enumerate(self.batch_jobs):
            if getattr(job, "_customized", False):
                continue
            ext = job.output_file.suffix or ".mkv"
            stem = job.input_file.stem.replace("_left", "").replace("_Left", "").replace("_L", "")
            job.output_file = job.output_file.parent / f"{stem}{suffix}{ext}"
            self.update_batch_table_row(idx)
            if idx == selected_idx and hasattr(self, "sel_name_edit"):
                self.sel_name_edit.blockSignals(True)
                self.sel_name_edit.setText(job.output_file.name)
                self.sel_name_edit.blockSignals(False)

    def on_batch_settings_changed(self):
        """Maintained for backward compatibility."""
        pass

    def format_job_audio_desc(self, job: EncodeJob) -> str:
        """Formats a concise audio summary string for batch table display."""
        lossless = getattr(job, "lossless_audio_format", "passthrough")
        if lossless == "dtshd-ma":
            lossless_tag = " [DTS-HD MA]"
        elif lossless == "truehd":
            lossless_tag = " [TrueHD]"
        else:
            lossless_tag = " [Passthrough]"

        tracks = job.custom_audio_streams
        if not tracks:
            if not hasattr(job, "_probed_audio"):
                try:
                    prof = IngestionEngine().probe(job.input_file)
                    job._probed_audio = prof.audio_streams or []
                except Exception:
                    job._probed_audio = []
            tracks = job._probed_audio

        if tracks:
            first = tracks[0]
            codec = str(first.get("codec", "audio")).upper()
            ch = first.get("channels", 2)
            ch_str = "5.1" if ch == 6 else ("7.1" if ch == 8 else f"{ch}ch")
            n = len(tracks)
            is_custom = bool(job.custom_audio_streams)
            star = "★ " if is_custom else ""
            return f"{star}{codec} ({ch_str}){lossless_tag} ({n} trk)"
        return f"Audio{lossless_tag}"

    def update_batch_table_row(self, row: int):
        """Updates display cells for a single row without resetting table selection."""
        if not (0 <= row < len(self.batch_jobs)):
            return
        job = self.batch_jobs[row]
        it_status = self.batch_table.item(row, 1)
        if it_status and "Pending" in it_status.text():
            it_status.setText("⏳ Pending ✏️" if getattr(job, "_customized", False) else "⏳ Pending")
        it_aud = self.batch_table.item(row, 4)
        if it_aud:
            it_aud.setText(self.format_job_audio_desc(job))
        it_bit = self.batch_table.item(row, 5)
        if it_bit:
            it_bit.setText(f"{job.target_bitrate_mbps} Mbps")
        it_eng = self.batch_table.item(row, 6)
        if it_eng:
            eng_str = "🔬 True MVC" if job.engine_mode == "native_mvc" else "🚀 GPU Turbo"
            it_eng.setText(eng_str)
        it_out = self.batch_table.item(row, 7)
        if it_out:
            it_out.setText(str(job.output_file.name))

    def get_selected_batch_job_index(self) -> Optional[int]:
        selected = self.batch_table.selectedIndexes()
        if not selected:
            return None
        row = selected[0].row()
        if 0 <= row < len(self.batch_jobs):
            return row
        return None

    def on_batch_row_selected(self):
        """Populates the Selected Item Settings panel when a user selects a row in the batch table."""
        idx = self.get_selected_batch_job_index()
        if idx is None:
            self.selected_job_box.setEnabled(False)
            self.sel_file_lbl.setText("No file selected. Click a row in the table above to customize its individual settings.")
            self.sel_note_lbl.setText("")
            if hasattr(self, "sel_name_edit"):
                self.sel_name_edit.blockSignals(True)
                self.sel_name_edit.clear()
                self.sel_name_edit.blockSignals(False)
            if hasattr(self, "sel_title_edit"):
                self.sel_title_edit.blockSignals(True)
                self.sel_title_edit.clear()
                self.sel_title_edit.blockSignals(False)
            return

        job = self.batch_jobs[idx]
        self.selected_job_box.setEnabled(True)
        custom_tag = " [Customized]" if getattr(job, "_customized", False) else " [Batch Defaults]"
        self.sel_file_lbl.setText(f"Editing Job #{idx+1:02d}: {job.input_file.name}{custom_tag}")

        self.sel_fmt_combo.blockSignals(True)
        self.sel_bitrate_combo.blockSignals(True)
        self.sel_bitrate_slider.blockSignals(True)
        self.sel_audio_combo.blockSignals(True)
        self.sel_eng_combo.blockSignals(True)
        self.sel_auto_fix_cb.blockSignals(True)

        is_iso = job.output_file.suffix.lower() == ".iso"
        self.sel_fmt_combo.setCurrentIndex(1 if is_iso else 0)

        # Bitrate Slider & Combo
        val = job.target_bitrate_mbps
        val_clamped = max(5, min(80, val))
        self.sel_bitrate_slider.setValue(val_clamped)
        left = val_clamped * 0.70
        right = val_clamped * 0.30
        self.sel_bitrate_val_lbl.setText(f"{val_clamped} Mbps (Left: {left:.1f} | Right: {right:.1f})")

        if val == 20:
            self.sel_bitrate_combo.setCurrentIndex(0)
        elif val == 23:
            self.sel_bitrate_combo.setCurrentIndex(1)
        elif val == 35:
            self.sel_bitrate_combo.setCurrentIndex(2)
        elif val == 40:
            self.sel_bitrate_combo.setCurrentIndex(3)
        else:
            self.sel_bitrate_combo.setCurrentIndex(4)  # Custom

        lossless = getattr(job, "lossless_audio_format", "passthrough")
        if lossless == "dtshd-ma":
            self.sel_audio_combo.setCurrentIndex(1)
        elif lossless == "truehd":
            self.sel_audio_combo.setCurrentIndex(2)
        else:
            self.sel_audio_combo.setCurrentIndex(0)

        self.sel_eng_combo.setCurrentIndex(0 if job.engine_mode == "native_mvc" else 1)
        self.sel_auto_fix_cb.setChecked(bool(job.auto_detect_inverted_eyes))

        # Output Filename & Title Tag Edits
        if hasattr(self, "sel_name_edit"):
            self.sel_name_edit.blockSignals(True)
            self.sel_name_edit.setText(job.output_file.name)
            self.sel_name_edit.blockSignals(False)
        if hasattr(self, "sel_title_edit"):
            self.sel_title_edit.blockSignals(True)
            self.sel_title_edit.setText(job.title or "")
            self.sel_title_edit.blockSignals(False)

        self.sel_fmt_combo.blockSignals(False)
        self.sel_bitrate_combo.blockSignals(False)
        self.sel_bitrate_slider.blockSignals(False)
        self.sel_audio_combo.blockSignals(False)
        self.sel_eng_combo.blockSignals(False)
        self.sel_auto_fix_cb.blockSignals(False)

        self.update_selected_job_note(job)

    def update_selected_job_note(self, job: EncodeJob):
        is_iso = job.output_file.suffix.lower() == ".iso"
        lossless = getattr(job, "lossless_audio_format", "passthrough")
        custom_cnt = len(job.custom_audio_streams) if job.custom_audio_streams else 0
        audio_str = f"custom order ({custom_cnt} trk)" if custom_cnt > 0 else "source default"
        fmt_str = "3D Blu-ray ISO" if is_iso else "3D Matroska (MKV)"
        title_str = f' | Title: "{job.title}"' if job.title else ""
        custom_tag = "✏️ Custom Overrides Active" if getattr(job, "_customized", False) else "⚙️ Using Batch Defaults"
        self.sel_note_lbl.setText(f"Sidecar: [{fmt_str}] {job.target_bitrate_mbps} Mbps{title_str} | Audio: {lossless.upper()} ({audio_str}) | {custom_tag}")

    def on_selected_job_name_edited(self, new_name: str):
        """Allows directly editing and renaming the output filename for the selected batch file."""
        idx = self.get_selected_batch_job_index()
        if idx is None:
            return
        job = self.batch_jobs[idx]
        new_name = new_name.strip()
        if not new_name:
            return
        parent_dir = job.output_file.parent
        job.output_file = parent_dir / new_name
        job._customized = True
        self.update_batch_table_row(idx)
        self.update_selected_job_note(job)

    def on_selected_job_name_finished(self):
        """Ensures the edited output filename retains a valid .mkv/.iso extension."""
        idx = self.get_selected_batch_job_index()
        if idx is None:
            return
        job = self.batch_jobs[idx]
        cur_name = self.sel_name_edit.text().strip()
        if not cur_name:
            self.sel_name_edit.blockSignals(True)
            self.sel_name_edit.setText(job.output_file.name)
            self.sel_name_edit.blockSignals(False)
            return
        expected_ext = ".iso" if self.sel_fmt_combo.currentIndex() == 1 else ".mkv"
        p = job.output_file.parent / cur_name
        if p.suffix.lower() not in (".mkv", ".iso", ".m2ts"):
            p = p.with_name(p.name + expected_ext)
            job.output_file = p
            self.sel_name_edit.blockSignals(True)
            self.sel_name_edit.setText(p.name)
            self.sel_name_edit.blockSignals(False)
            self.update_batch_table_row(idx)
            self.update_selected_job_note(job)

    def on_selected_job_title_edited(self, new_title: str):
        """Allows setting or clearing the MKV metadata title tag for the selected batch file."""
        idx = self.get_selected_batch_job_index()
        if idx is None:
            return
        job = self.batch_jobs[idx]
        job.title = new_title.strip() or None
        job._customized = True
        self.update_batch_table_row(idx)
        self.update_selected_job_note(job)

    def on_selected_job_browse_output(self):
        """Allows browsing to select a custom destination folder or filename for this specific file."""
        idx = self.get_selected_batch_job_index()
        if idx is None:
            return
        job = self.batch_jobs[idx]
        cur_path = str(job.output_file)
        is_iso = job.output_file.suffix.lower() == ".iso"
        filter_str = "3D Blu-ray ISO (*.iso);;All Files (*.*)" if is_iso else "3D Matroska Video (*.mkv);;All Files (*.*)"

        new_file, _ = QFileDialog.getSaveFileName(
            self,
            "Select Output Destination and Filename",
            cur_path,
            filter_str
        )
        if new_file:
            p = Path(new_file)
            job.output_file = p
            job._customized = True
            if hasattr(self, "sel_name_edit"):
                self.sel_name_edit.blockSignals(True)
                self.sel_name_edit.setText(p.name)
                self.sel_name_edit.blockSignals(False)

            is_now_iso = p.suffix.lower() == ".iso"
            self.sel_fmt_combo.blockSignals(True)
            self.sel_fmt_combo.setCurrentIndex(1 if is_now_iso else 0)
            self.sel_fmt_combo.blockSignals(False)
            job.strict_bluray = (is_now_iso or job.target_bitrate_mbps in (23, 40))

            self.update_batch_table_row(idx)
            self.update_selected_job_note(job)

    def on_selected_job_format_changed(self):
        idx = self.get_selected_batch_job_index()
        if idx is None:
            return
        job = self.batch_jobs[idx]
        job._customized = True
        new_fmt = "mkv" if self.sel_fmt_combo.currentIndex() == 0 else "iso"
        job.output_file = job.output_file.with_suffix(f".{new_fmt}")
        job.strict_bluray = (new_fmt == "iso" or job.target_bitrate_mbps in (23, 40))
        if hasattr(self, "sel_name_edit"):
            self.sel_name_edit.blockSignals(True)
            self.sel_name_edit.setText(job.output_file.name)
            self.sel_name_edit.blockSignals(False)
        self.update_batch_table_row(idx)
        self.update_selected_job_note(job)

    def on_selected_job_bitrate_slider_changed(self, val: int):
        idx = self.get_selected_batch_job_index()
        if idx is None:
            return
        job = self.batch_jobs[idx]
        job._customized = True
        job.target_bitrate_mbps = val
        job.strict_bluray = (job.output_file.suffix.lower() == ".iso" or val in (23, 40))

        left = val * 0.70
        right = val * 0.30
        self.sel_bitrate_val_lbl.setText(f"{val} Mbps (Left: {left:.1f} | Right: {right:.1f})")

        # Sync Preset Combo without recursion
        self.sel_bitrate_combo.blockSignals(True)
        if val == 20:
            self.sel_bitrate_combo.setCurrentIndex(0)
        elif val == 23:
            self.sel_bitrate_combo.setCurrentIndex(1)
        elif val == 35:
            self.sel_bitrate_combo.setCurrentIndex(2)
        elif val == 40:
            self.sel_bitrate_combo.setCurrentIndex(3)
        else:
            self.sel_bitrate_combo.setCurrentIndex(4)  # Custom
        self.sel_bitrate_combo.blockSignals(False)

        self.update_batch_table_row(idx)
        self.update_selected_job_note(job)

    def on_selected_job_bitrate_combo_changed(self, c_idx: int):
        idx = self.get_selected_batch_job_index()
        if idx is None:
            return
        bitrate_map = {0: 20, 1: 23, 2: 35, 3: 40}
        if c_idx in bitrate_map:
            val = bitrate_map[c_idx]
            self.sel_bitrate_slider.setValue(val)

    def on_selected_job_reset_defaults(self):
        idx = self.get_selected_batch_job_index()
        if idx is None:
            return
        job = self.batch_jobs[idx]
        job._customized = False

        output_format = "mkv"
        engine_mode = "native_mvc"
        bitrate = 35
        auto_fix = False
        suffix = self.batch_suffix_edit.text().rstrip() if hasattr(self, "batch_suffix_edit") else "_3D"

        out_dir = job.input_file.parent / "StereoForge_Output"
        stem = job.input_file.stem.replace("_left", "").replace("_Left", "").replace("_L", "")
        job.output_file = out_dir / f"{stem}{suffix}.{output_format}"
        job.title = None
        job.engine_mode = engine_mode
        job.target_bitrate_mbps = bitrate
        job.auto_detect_inverted_eyes = auto_fix
        job.lossless_audio_format = "passthrough"
        job.custom_audio_streams = None
        job.strict_bluray = (output_format == "iso" or bitrate in (23, 40))

        if hasattr(self, "sel_name_edit"):
            self.sel_name_edit.setText(job.output_file.name)
        if hasattr(self, "sel_title_edit"):
            self.sel_title_edit.setText("")

        self.on_batch_row_selected()
        self.update_batch_table_row(idx)

    def on_selected_job_audio_changed(self):
        idx = self.get_selected_batch_job_index()
        if idx is None:
            return
        job = self.batch_jobs[idx]
        job._customized = True
        opts = ["passthrough", "dtshd-ma", "truehd"]
        job.lossless_audio_format = opts[self.sel_audio_combo.currentIndex()]
        self.update_batch_table_row(idx)
        self.update_selected_job_note(job)

    def on_selected_job_engine_changed(self):
        idx = self.get_selected_batch_job_index()
        if idx is None:
            return
        job = self.batch_jobs[idx]
        job._customized = True
        job.engine_mode = "native_mvc" if self.sel_eng_combo.currentIndex() == 0 else "gpu_turbo"
        self.update_batch_table_row(idx)

    def on_selected_job_auto_fix_changed(self):
        idx = self.get_selected_batch_job_index()
        if idx is None:
            return
        job = self.batch_jobs[idx]
        job._customized = True
        job.auto_detect_inverted_eyes = self.sel_auto_fix_cb.isChecked()

    def on_selected_job_manage_audio(self):
        idx = self.get_selected_batch_job_index()
        if idx is None:
            return
        job = self.batch_jobs[idx]
        streams = job.custom_audio_streams
        if not streams:
            if hasattr(job, "_probed_audio") and job._probed_audio:
                streams = job._probed_audio
            else:
                try:
                    prof = IngestionEngine().probe(job.input_file)
                    streams = prof.audio_streams or []
                    job._probed_audio = streams
                except Exception:
                    streams = []

        if not streams:
            QMessageBox.information(self, "No Audio Tracks", f"No audio tracks detected in {job.input_file.name}.")
            return

        dialog = AudioTrackManagerDialog(streams, parent=self)
        if dialog.exec():
            job.custom_audio_streams = dialog.get_configured_tracks()
            job._customized = True
            self.update_batch_table_row(idx)
            self.update_selected_job_note(job)

    def on_selected_job_preview(self):
        idx = self.get_selected_batch_job_index()
        if idx is None:
            return
        job = self.batch_jobs[idx]
        try:
            profile = IngestionEngine().probe(job.input_file)
            fmt = profile.stereo_format
            duration = profile.duration if profile.duration > 0 else 60.0
        except Exception:
            fmt = StereoFormat.HALF_SBS
            duration = 60.0

        dialog = AnaglyphPreviewDialog(
            parent=self,
            input_file=job.input_file,
            right_file=job.right_file,
            format_type=fmt,
            swap_eyes=job.swap_eyes,
            duration=duration
        )
        if dialog.exec():
            job.swap_eyes = dialog.swap_eyes
            job._customized = True

    def refresh_batch_table(self):
        cur_row = self.batch_table.currentRow()
        self.batch_table.blockSignals(True)
        self.batch_table.setRowCount(len(self.batch_jobs))
        for row, job in enumerate(self.batch_jobs):
            idx_item = QTableWidgetItem(f"{row+1:02d}")
            idx_item.setTextAlignment(Qt.AlignCenter)
            self.batch_table.setItem(row, 0, idx_item)

            status_text = "⏳ Pending ✏️" if getattr(job, "_customized", False) else "⏳ Pending"
            status_item = QTableWidgetItem(status_text)
            status_item.setTextAlignment(Qt.AlignCenter)
            self.batch_table.setItem(row, 1, status_item)

            pair_suffix = f" ➕ [{job.right_file.name}]" if job.right_file else ""
            in_item = QTableWidgetItem(f"{job.input_file.name}{pair_suffix}")
            self.batch_table.setItem(row, 2, in_item)

            format_desc = "3D Video"
            try:
                prof = IngestionEngine().probe(job.input_file)
                format_desc = f"{prof.stereo_format.value.upper()} ({prof.width}x{prof.height})"
            except Exception:
                pass

            fmt_item = QTableWidgetItem(format_desc)
            self.batch_table.setItem(row, 3, fmt_item)

            aud_item = QTableWidgetItem(self.format_job_audio_desc(job))
            self.batch_table.setItem(row, 4, aud_item)

            bit_item = QTableWidgetItem(f"{job.target_bitrate_mbps} Mbps")
            bit_item.setTextAlignment(Qt.AlignCenter)
            self.batch_table.setItem(row, 5, bit_item)

            eng_str = "🔬 True MVC" if job.engine_mode == "native_mvc" else "🚀 GPU Turbo"
            eng_item = QTableWidgetItem(eng_str)
            eng_item.setTextAlignment(Qt.AlignCenter)
            self.batch_table.setItem(row, 6, eng_item)

            out_item = QTableWidgetItem(str(job.output_file.name))
            self.batch_table.setItem(row, 7, out_item)

        self.batch_table.blockSignals(False)
        self.batch_status_lbl.setText(f"Batch Queue: {len(self.batch_jobs)} jobs queued (Idle)")
        if self.batch_jobs:
            self.batch_open_output_btn.setEnabled(True)
            if 0 <= cur_row < len(self.batch_jobs):
                self.batch_table.selectRow(cur_row)
            elif self.batch_table.rowCount() > 0:
                self.batch_table.selectRow(0)
        else:
            self.batch_open_output_btn.setEnabled(False)
            self.on_batch_row_selected()

    def start_batch_encode(self):
        if not self.batch_jobs:
            self.batch_status_lbl.setText("⚠️ Please add video files to the batch queue first.")
            return

        configured_temp = self.get_configured_temp_dir()
        for job in self.batch_jobs:
            job.temp_dir = configured_temp

        self.batch_start_btn.setEnabled(False)
        self.batch_stop_btn.setEnabled(True)
        self.batch_progress_bar.setValue(0)
        self.batch_status_lbl.setText(f"Starting batch queue execution (1 of {len(self.batch_jobs)})...")

        self.batch_worker = BatchWorkerThread(self.batch_jobs)
        self.batch_worker.batch_progress_signal.connect(self.on_batch_progress)
        self.batch_worker.batch_finished_signal.connect(self.on_batch_finished)
        self.batch_worker.start()

    def stop_batch_encode(self):
        if self.batch_worker:
            self.batch_worker.cancel()
            self.batch_status_lbl.setText("⏹️ Batch execution cancellation requested...")
            self.batch_stop_btn.setEnabled(False)

    def on_batch_progress(self, bp: BatchProgress):
        pct = int(bp.overall_progress * 100)
        self.batch_progress_bar.setValue(pct)
        cur_idx = bp.current_job_index

        for r_idx in range(len(self.batch_jobs)):
            if r_idx < cur_idx:
                it = self.batch_table.item(r_idx, 1)
                if it:
                    it.setText("✅ Done")
            elif r_idx == cur_idx:
                it = self.batch_table.item(r_idx, 1)
                if it:
                    it.setText(f"🔄 Encoding ({pct}%)")
            else:
                it = self.batch_table.item(r_idx, 1)
                if it and it.text() != "✅ Done":
                    it.setText("⏳ Pending")

        self.batch_status_lbl.setText(
            f"Batch Progress: Job {cur_idx + 1} of {bp.total_jobs} | Completed: {bp.completed_jobs} | Overall: {pct}%"
        )

    def on_batch_finished(self, results: List[JobResult]):
        self.batch_start_btn.setEnabled(True)
        self.batch_stop_btn.setEnabled(False)
        self.batch_progress_bar.setValue(100)

        success_cnt = sum(1 for r in results if r.success)
        fail_cnt = sum(1 for r in results if not r.success)

        for idx, res in enumerate(results):
            if idx < self.batch_table.rowCount():
                it = self.batch_table.item(idx, 1)
                if it:
                    if res.success:
                        sz_mb = res.output_size_bytes / (1024 * 1024)
                        it.setText(f"✅ Done ({sz_mb:.1f} MB)")
                    else:
                        it.setText("❌ Failed")

        self.batch_status_lbl.setText(
            f"🎉 Batch Finished: {success_cnt} Succeeded, {fail_cnt} Failed across {len(results)} jobs."
        )

    def open_batch_output_folder(self):
        if not self.batch_jobs:
            return
        out_dir = self.batch_jobs[0].output_file.parent
        if out_dir.exists():
            import os
            os.startfile(str(out_dir))

    def on_theme_changed(self, theme_name: str):
        self.settings.setValue("theme", theme_name)
        self.apply_theme(theme_name)

    def apply_theme(self, theme_name: str = "☀️ Clean Light"):
        theme = THEMES.get(theme_name, THEMES["☀️ Clean Light"])

        assets_dir = Path(__file__).parent / "assets"
        check_icon_file = "check_dark.png" if theme.get("btn_text", "#FFFFFF").lower() in ("#0b132b", "#0f172a", "#1a202c", "#000000", "#18181b") else "check_white.png"
        check_icon_path = str(assets_dir / check_icon_file).replace("\\", "/")
        cb_border = theme.get("checkbox_border", theme["border"])

        self.header_label.setStyleSheet(f"color: {theme['header_color']}; margin: 0;")
        self.subhead_label.setStyleSheet(f"color: {theme['text_dim']}; margin-bottom: 2px;")
        self.status_label.setStyleSheet(f"color: {theme['header_color']};")

        self.setStyleSheet(f"""
            QMainWindow {{ background-color: {theme['bg']}; }}
            QWidget {{ background-color: {theme['bg']}; color: {theme['text']}; }}
            QScrollArea {{ background-color: transparent; border: none; }}
            QScrollArea QWidget {{ background-color: transparent; }}
            QGroupBox {{
                background-color: {theme['card_bg']};
                color: {theme['header_color']};
                font-weight: bold;
                border: 1px solid {theme['border']};
                border-radius: 8px;
                margin-top: 12px;
                padding: 12px;
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 6px;
                background-color: {theme['card_bg']};
            }}
            QLabel {{ color: {theme['text']}; background-color: transparent; }}
            QPushButton {{
                background-color: {theme['input_bg']};
                color: {theme['text']};
                border: 1px solid {theme['border']};
                border-radius: 4px;
                padding: 6px 14px;
            }}
            QPushButton:hover {{
                background-color: {theme['border']};
            }}
            QLineEdit {{
                background-color: {theme['input_bg']};
                color: {theme['text']};
                border: 1px solid {theme['border']};
                border-radius: 4px;
                padding: 6px 10px;
                font-size: 13px;
            }}
            QComboBox {{
                background-color: {theme['input_bg']};
                color: {theme['text']};
                border: 1px solid {theme['border']};
                border-radius: 4px;
                padding: 5px 8px;
            }}
            QComboBox QAbstractItemView {{
                background-color: {theme['input_bg']};
                color: {theme['text']};
                selection-background-color: {theme['border']};
            }}
            QCheckBox {{
                color: {theme['text']};
                background-color: transparent;
                spacing: 8px;
                font-size: 13px;
                font-weight: 500;
            }}
            QCheckBox::indicator {{
                width: 17px;
                height: 17px;
                border: 2px solid {cb_border};
                border-radius: 4px;
                background-color: {theme['input_bg']};
            }}
            QCheckBox::indicator:hover {{
                border: 2px solid {theme['accent']};
                background-color: {theme['card_bg']};
            }}
            QCheckBox::indicator:checked {{
                border: 2px solid {theme['accent']};
                background-color: {theme['accent']};
                image: url("{check_icon_path}");
            }}
            QCheckBox::indicator:checked:hover {{
                border: 2px solid {theme['accent_hover']};
                background-color: {theme['accent_hover']};
                image: url("{check_icon_path}");
            }}
            QProgressBar {{
                border: 1px solid {theme['border']};
                border-radius: 5px;
                text-align: center;
                color: {theme['text']};
                background-color: {theme['input_bg']};
            }}
            QProgressBar::chunk {{
                background-color: {theme['accent']};
                border-radius: 4px;
            }}
            QSlider::groove:horizontal {{
                border: 1px solid {theme['border']};
                height: 6px;
                background: {theme['input_bg']};
                border-radius: 3px;
            }}
            QSlider::sub-page:horizontal {{
                background: {theme['accent']};
                border-radius: 3px;
            }}
            QSlider::handle:horizontal {{
                background: {theme['accent']};
                border: 1px solid {theme['border']};
                width: 16px;
                margin-top: -5px;
                margin-bottom: -5px;
                border-radius: 8px;
            }}
            QSplitter::handle {{
                background-color: {theme['border']};
                width: 2px;
            }}
            QTabWidget::pane {{
                border: 1px solid {theme['border']};
                background-color: {theme['bg']};
                border-radius: 6px;
                padding: 4px;
            }}
            QTabBar::tab {{
                background-color: {theme['card_bg']};
                color: {theme['text']};
                border: 1px solid {theme['border']};
                padding: 8px 18px;
                font-weight: bold;
                border-top-left-radius: 6px;
                border-top-right-radius: 6px;
                margin-right: 4px;
            }}
            QTabBar::tab:selected {{
                background-color: {theme['input_bg']};
                color: {theme['header_color']};
                border-bottom: 2px solid {theme['accent']};
            }}
            QTableWidget {{
                background-color: {theme['card_bg']};
                color: {theme['text']};
                gridline-color: {theme['border']};
                border: 1px solid {theme['border']};
                border-radius: 6px;
                selection-background-color: {theme['accent']};
                selection-color: {theme['btn_text']};
            }}
            QTableWidget::item {{
                padding: 4px 6px;
                border: none;
            }}
            QTableWidget::item:hover {{
                background-color: {theme['border']};
                color: {theme['text']};
            }}
            QTableWidget::item:selected {{
                background-color: {theme['accent']};
                color: {theme['btn_text']};
                font-weight: bold;
            }}
            QTableWidget::item:selected:hover {{
                background-color: {theme['accent_hover']};
                color: {theme['btn_text']};
                font-weight: bold;
            }}
            QHeaderView::section {{
                background-color: {theme['input_bg']};
                color: {theme['header_color']};
                font-weight: bold;
                padding: 6px;
                border: 1px solid {theme['border']};
            }}
        """)

        # Start Button distinct accent styling
        self.start_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {theme['accent']};
                color: {theme['btn_text']};
                border: none;
                border-radius: 6px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background-color: {theme['accent_hover']};
            }}
            QPushButton:disabled {{
                background-color: {theme['border']};
                color: {theme['text_dim']};
            }}
        """)

        # Batch Action Buttons styling
        self.batch_start_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {theme['accent']};
                color: {theme['btn_text']};
                border: none;
                border-radius: 6px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background-color: {theme['accent_hover']};
            }}
            QPushButton:disabled {{
                background-color: {theme['border']};
                color: {theme['text_dim']};
            }}
        """)

        self.batch_stop_btn.setStyleSheet(f"""
            QPushButton {{
                background-color: {theme['input_bg']};
                color: #EF4444;
                border: 1px solid #EF4444;
                border-radius: 6px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                background-color: rgba(239, 68, 68, 0.15);
            }}
            QPushButton:disabled {{
                background-color: {theme['border']};
                color: {theme['text_dim']};
                border: 1px solid {theme['border']};
            }}
        """)

        # Selected batch item audio button styling
        if hasattr(self, "sel_audio_btn"):
            self.sel_audio_btn.setStyleSheet(f"""
                QPushButton {{
                    background-color: {theme['accent']};
                    color: {theme['btn_text']};
                    border: none;
                    border-radius: 4px;
                    padding: 5px 12px;
                    font-weight: bold;
                }}
                QPushButton:hover {{
                    background-color: {theme['accent_hover']};
                }}
                QPushButton:disabled {{
                    background-color: {theme['border']};
                    color: {theme['text_dim']};
                }}
            """)

        # Console text edit specific theme
        self.console.setStyleSheet(f"""
            QTextEdit {{
                background-color: {theme['console_bg']};
                color: {theme['console_text']};
                border: 1px solid {theme['border']};
                border-radius: 6px;
                padding: 8px;
            }}
        """)

    def copy_log(self):
        clipboard = QApplication.clipboard()
        clipboard.setText(self.console.toPlainText())
        self.status_label.setText("Status: Log copied to clipboard!")

    def clear_log(self):
        self.console.clear()

    def browse_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Left Eye / 3D Video File",
            "",
            "Video Files (*.mp4 *.mkv *.mov *.avi *.mts *.m2ts)"
        )
        if path:
            self.input_file = Path(path)
            self.swap_eyes = False
            self.file_label.setText(f"Left: {self.input_file.name}")
            self.log(f"Ingested Left: {self.input_file}")

            # Auto-suggest output path
            fmt_idx = self.output_format_combo.currentIndex()
            ext = ".mkv" if fmt_idx == 0 else (".iso" if fmt_idx == 1 else "_BDMV")
            suggested = self.input_file.with_name(f"{self.input_file.stem}_3D{ext}")
            self.output_path_edit.setText(str(suggested))

            # Auto-populate title with clean filename stem
            clean_title = self.input_file.stem.replace("_", " ").replace(".", " ")
            self.title_edit.setText(clean_title)

            # Check for auto-paired right eye file
            paired_right = find_matching_eye_file(self.input_file)
            if paired_right:
                self.right_file = paired_right
                self.right_file_label.setText(f"Right Eye (Auto-paired): {self.right_file.name}")
                self.layout_combo.setCurrentIndex(3)
                self.log(f"🎉 Auto-paired matching Right Eye: {self.right_file.name}")
            else:
                self.right_file = None
                self.right_file_label.setText("Right Eye: (None / Packed in main file)")
                try:
                    profile = IngestionEngine().probe(self.input_file)
                    if profile.stereo_format in (StereoFormat.FULL_SBS, StereoFormat.HALF_SBS):
                        self.layout_combo.setCurrentIndex(1)
                        self.log(f"Detected 3D Format: Side-by-Side ({profile.width}x{profile.height})")
                    elif profile.stereo_format in (StereoFormat.FULL_TAB, StereoFormat.HALF_TAB):
                        self.layout_combo.setCurrentIndex(2)
                        self.log(f"Detected 3D Format: Top-and-Bottom ({profile.width}x{profile.height})")
                    else:
                        self.layout_combo.setCurrentIndex(0)

                    if profile.fps and not (23.97 <= profile.fps <= 24.01):
                        self.log(f"ℹ️ Framerate Note: Input is {profile.fps:.2f} fps. For physical 3D Blu-ray video discs on standalone players, 1080p @ 23.976 fps is strictly required. For VLC4MVC, Android, and network streaming, {profile.fps:.2f} fps will play normally.")

                    if profile.audio_streams:
                        for a in profile.audio_streams:
                            c = str(a.get("codec", "")).lower()
                            ch = a.get("channels", 2)
                            lang = a.get("language", "und")
                            idx = a.get("audio_index", 0)
                            if c in ("ac3", "dts", "dts-hd", "dtshd", "truehd", "eac3"):
                                action = "Direct Bitstream Passthrough"
                            elif c in ("flac", "pcm_s16le", "pcm_s24le", "pcm_s32le", "wav", "alac"):
                                action = "LPCM Input (User-selectable: Passthrough or DTS-HD MA/TrueHD encode)"
                            else:
                                action = "Transcode to AC-3 640k (Blu-ray requirement)"
                            self.log(f"   🔊 Audio Track {idx}: {c.upper()} ({ch}ch, {lang}) ➔ {action}")
                    self.update_audio_ui(profile)
                except Exception:
                    self.update_audio_ui(None)

    def update_audio_ui(self, profile: Optional[MediaProfile] = None, preserve_custom_audio: bool = False):
        """Updates the Audio Input and Audio Output controls per specification:
        1. Single audio input: show as text label (no drop down menu). Two or more: show drop down menu.
        2. Audio Output: drop down menu (Passthrough, DTS-HD MA, Dolby TrueHD). Default: Passthrough.
        3. If LPCM is detected: default to DTS-HD MA and inform user it will be encoded unless changed.
        4. Audio Output options: Passthrough, DTS-HD MA, Dolby TrueHD.
        5. Change Default Audio button: only appears when there are 2 or more audio tracks.
        """
        if profile is not None:
            self.current_profile = profile
        if not preserve_custom_audio:
            self.current_audio_streams = profile.audio_streams if (profile and profile.audio_streams) else []

        n = len(self.current_audio_streams)

        if n == 0:
            self.audio_input_combo.setVisible(False)
            self.change_default_audio_btn.setVisible(False)
            self.audio_input_label.setVisible(True)
            self.audio_input_label.setText("None (No audio streams detected)")
            self.audio_input_label.setStyleSheet("color: #718096; font-style: italic;")
            self.audio_output_combo.blockSignals(True)
            self.audio_output_combo.setCurrentIndex(0)
            self.audio_output_combo.blockSignals(False)
            self.audio_info_note.setText("ℹ️ No audio streams detected in source media.")
            self.audio_info_note.setStyleSheet("color: #718096; font-size: 11px; font-style: italic;")
            return

        has_lpcm = any(
            str(s.get("codec", "")).lower() in ("flac", "pcm_s16le", "pcm_s24le", "pcm_s32le", "wav", "alac", "pcm_bluray")
            or "pcm" in str(s.get("codec", "")).lower()
            for s in self.current_audio_streams
        )

        if n == 1:
            # 1) Single audio input: NO drop down menu, show clean text label
            self.audio_input_combo.setVisible(False)
            self.change_default_audio_btn.setVisible(False)
            self.audio_input_label.setVisible(True)
            s = self.current_audio_streams[0]
            c = str(s.get("codec", "unknown")).upper()
            ch = s.get("channels", 2)
            sr = s.get("sample_rate", 48000)
            lang = s.get("language", "und")
            ch_str = "5.1" if ch == 6 else ("7.1" if ch == 8 else f"{ch}.0")
            self.audio_input_label.setText(f"Track 1: {c} ({ch_str}ch, {sr}Hz, {lang})")
            self.audio_input_label.setStyleSheet("color: #2d3748; font-weight: bold;")
        else:
            # 1) Two or more audio inputs: show drop down menu & Change Default Audio button
            self.audio_input_label.setVisible(False)
            self.audio_input_combo.setVisible(True)
            self.change_default_audio_btn.setVisible(True)
            self.audio_input_combo.blockSignals(True)
            self.audio_input_combo.clear()

            top = self.current_audio_streams[0]
            top_c = str(top.get("codec", "unknown")).upper()
            top_ch = "5.1" if top.get("channels") == 6 else ("7.1" if top.get("channels") == 8 else f"{top.get('channels')}.0")
            self.audio_input_combo.addItem(f"All Tracks ({n} streams — Default: Track 1 {top_c} {top_ch}ch)", userData=None)

            for idx, s in enumerate(self.current_audio_streams):
                c = str(s.get("codec", "unknown")).upper()
                ch = s.get("channels", 2)
                lang = s.get("language", "und")
                ch_str = "5.1" if ch == 6 else ("7.1" if ch == 8 else f"{ch}.0")
                prefix = f"Track {idx+1} [Default]:" if idx == 0 else f"Track {idx+1}:"
                self.audio_input_combo.addItem(f"{prefix} {c} ({ch_str}ch, {lang})", userData=s.get("audio_index", idx))
            self.audio_input_combo.setCurrentIndex(0)
            self.audio_input_combo.blockSignals(False)

        # 2 & 3) Default output format & user notification
        self.audio_output_combo.blockSignals(True)
        if has_lpcm:
            # 3) LPCM audio detected: default to DTS-HD MA and inform the user
            self.audio_output_combo.setCurrentIndex(1)  # DTS-HD MA
            self.audio_info_note.setText("💡 LPCM audio detected: Audio will be encoded in DTS-HD MA unless changed using the menu above.")
            self.audio_info_note.setStyleSheet("color: #2b6cb0; font-size: 11px; font-weight: bold;")
        else:
            # 2) Default to Passthrough when all other audio formats except LPCM
            self.audio_output_combo.setCurrentIndex(0)  # Passthrough
            self.audio_info_note.setText("ℹ️ Passthrough: Encoded audio streams will pass through bit-perfect without re-encoding.")
            self.audio_info_note.setStyleSheet("color: #4a5568; font-size: 11px; font-style: italic;")
        self.audio_output_combo.blockSignals(False)

    def open_audio_track_manager(self):
        """Opens interactive Audio Track Manager allowing users to reorder streams, set default, or delete tracks."""
        if not self.current_audio_streams or len(self.current_audio_streams) < 2:
            return
        dlg = AudioTrackManagerDialog(self.current_audio_streams, parent=self)
        if dlg.exec():
            self.current_audio_streams = dlg.get_configured_tracks()
            self.update_audio_ui(self.current_profile, preserve_custom_audio=True)
            if self.current_audio_streams:
                top = self.current_audio_streams[0]
                top_c = str(top.get("codec", "")).upper()
                top_ch = "5.1" if top.get("channels") == 6 else ("7.1" if top.get("channels") == 8 else f"{top.get('channels')}.0")
                self.log(f"🎵 Audio configuration updated: Primary Default is now Track 1: {top_c} ({top_ch}ch)")

    def on_audio_output_changed(self):
        """Provides instant explanatory feedback when the user changes the Audio Output mode."""
        idx = self.audio_output_combo.currentIndex()
        has_lpcm = any(
            str(s.get("codec", "")).lower() in ("flac", "pcm_s16le", "pcm_s24le", "pcm_s32le", "wav", "alac", "pcm_bluray")
            or "pcm" in str(s.get("codec", "")).lower()
            for s in self.current_audio_streams
        )

        if idx == 0:  # Passthrough
            if has_lpcm:
                self.audio_info_note.setText("ℹ️ Passthrough selected: LPCM audio will be kept as uncompressed Blu-ray LPCM.")
            else:
                self.audio_info_note.setText("ℹ️ Passthrough selected: Encoded audio streams will pass through bit-perfect without re-encoding.")
            self.audio_info_note.setStyleSheet("color: #4a5568; font-size: 11px; font-style: italic;")
        elif idx == 1:  # DTS-HD MA
            self.audio_info_note.setText("🔊 DTS-HD MA selected: Audio will be encoded to DTS-HD Master Audio via Subwoofa.")
            self.audio_info_note.setStyleSheet("color: #2b6cb0; font-size: 11px;")
        elif idx == 2:  # Dolby TrueHD
            self.audio_info_note.setText("🔊 Dolby TrueHD selected: Audio will be encoded to Dolby TrueHD via Subwoofa.")
            self.audio_info_note.setStyleSheet("color: #2b6cb0; font-size: 11px;")

    def on_audio_input_changed(self):
        """Updates defaults and notifications if the user switches to a specific audio track."""
        track_idx = self.audio_input_combo.currentData()
        if track_idx is not None and self.current_audio_streams:
            st = next((s for s in self.current_audio_streams if s.get("audio_index") == track_idx), None)
            if st:
                c = str(st.get("codec", "")).lower()
                is_lpcm = c in ("flac", "pcm_s16le", "pcm_s24le", "pcm_s32le", "wav", "alac", "pcm_bluray") or "pcm" in c
                if is_lpcm and self.audio_output_combo.currentIndex() != 1:
                    self.audio_output_combo.setCurrentIndex(1)
                    return
                elif not is_lpcm and self.audio_output_combo.currentIndex() != 0:
                    self.audio_output_combo.setCurrentIndex(0)
                    return
        self.on_audio_output_changed()

    def populate_hardware_encoders(self):
        """Discovers verified hardware GPU encoders and populates the selector."""
        encoders = get_available_h264_encoders()
        self.hw_encoder_combo.blockSignals(True)
        self.hw_encoder_combo.clear()
        best_enc = detect_best_h264_encoder()
        for enc, label in encoders:
            is_best = (enc == best_enc)
            prefix = "⭐ " if is_best else ""
            self.hw_encoder_combo.addItem(f"{prefix}{label}", userData=enc)
            if is_best:
                self.hw_encoder_combo.setCurrentIndex(self.hw_encoder_combo.count() - 1)
        self.hw_encoder_combo.blockSignals(False)

    def on_hw_encoder_changed(self):
        """Updates top bar GPU status indicator when hardware encoder selection changes."""
        enc = self.hw_encoder_combo.currentData()
        if enc:
            badge = f"⚡ GPU: {enc.upper()} Active" if enc != "libx264" else "💻 CPU: libx264"
            self.gpu_status_lbl.setText(badge)
            color = "#16A34A" if enc != "libx264" else "#64748B"
            bg = "rgba(34, 197, 94, 0.15)" if enc != "libx264" else "rgba(100, 116, 139, 0.15)"
            border = "rgba(34, 197, 94, 0.3)" if enc != "libx264" else "rgba(100, 116, 139, 0.3)"
            self.gpu_status_lbl.setStyleSheet(f"background: {bg}; color: {color}; font-weight: bold; font-size: 11px; padding: 4px 10px; border-radius: 6px; border: 1px solid {border};")

    def browse_right_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Right Eye Video File",
            "",
            "Video Files (*.mp4 *.mkv *.mov *.avi *.mts *.m2ts)"
        )
        if path:
            self.right_file = Path(path)
            self.right_file_label.setText(f"Right: {self.right_file.name}")
            self.layout_combo.setCurrentIndex(3)
            self.log(f"Selected Right Eye video: {self.right_file}")

    def open_anaglyph_preview(self):
        if not self.input_file or not self.input_file.exists():
            self.log("⚠️ Please select an input 3D video file first.")
            return

        layout_idx = self.layout_combo.currentIndex()
        fmt = StereoFormat.HALF_SBS
        if layout_idx == 1:
            fmt = StereoFormat.HALF_SBS
        elif layout_idx == 2:
            fmt = StereoFormat.HALF_TAB
        elif layout_idx == 3:
            fmt = StereoFormat.DUAL_FILES
        else:
            try:
                profile = IngestionEngine().probe(self.input_file)
                fmt = profile.stereo_format
            except Exception:
                fmt = StereoFormat.HALF_SBS

        try:
            profile = IngestionEngine().probe(self.input_file)
            duration = profile.duration
        except Exception:
            duration = 60.0

        dialog = AnaglyphPreviewDialog(
            parent=self,
            input_file=self.input_file,
            right_file=self.right_file,
            format_type=fmt,
            swap_eyes=self.swap_eyes,
            duration=duration
        )

        if dialog.exec():
            # Sync swap eyes if user changed orientation in preview
            self.swap_eyes = dialog.swap_eyes
            if self.swap_eyes:
                self.log("🔄 Eye orientation set to: SWAPPED (Left/Right Inverted via Preview)")
            else:
                self.log("👁️ Eye orientation set to: STANDARD (Normal Left/Right)")

    def on_output_format_changed(self, index: int):
        if index == 0:
            self.format_note_lbl.setText("💡 Matroska (.mkv): Universal dual-track/MVC for Quest, Vision Pro, 4XVR, VLC. Supports arbitrary framerates (24, 30, 48, 60 fps).")
            self.format_note_lbl.setStyleSheet("font-size: 11px; color: #64748B; padding: 2px 4px;")
        else:
            self.format_note_lbl.setText("⚠️ Playable 3D Blu-ray Requirement: Burning a playable disc for standalone consumer players requires strictly 1080p @ 23.976/24 fps and max 40 Mbps. (Network & VLC4MVC file playback supports arbitrary framerates).")
            self.format_note_lbl.setStyleSheet("font-size: 11px; color: #D97706; font-weight: 500; padding: 2px 4px;")

        cur_text = self.output_path_edit.text().strip()
        if not cur_text:
            return
        p = Path(cur_text)
        parent = p.parent
        stem = p.stem.removesuffix("_3D")
        if index == 0:
            self.output_path_edit.setText(str(parent / f"{stem}_3D.mkv"))
        elif index == 1:
            self.output_path_edit.setText(str(parent / f"{stem}_3D.iso"))
        else:
            self.output_path_edit.setText(str(parent / f"{stem}_3D_BDMV"))

    def browse_output_file(self):
        cur_text = self.output_path_edit.text().strip()
        initial_dir = str(Path(cur_text).parent) if cur_text else ""
        fmt_idx = self.output_format_combo.currentIndex()
        if fmt_idx == 0:
            path, _ = QFileDialog.getSaveFileName(self, "Save 3D Matroska Video", cur_text or initial_dir, "3D Matroska (*.mkv)")
        elif fmt_idx == 1:
            path, _ = QFileDialog.getSaveFileName(self, "Save 3D Blu-ray ISO", cur_text or initial_dir, "3D Blu-ray ISO (*.iso)")
        else:
            path = QFileDialog.getExistingDirectory(self, "Select Output BDMV Directory", initial_dir)
        if path:
            self.output_path_edit.setText(path)

    def get_configured_temp_dir(self) -> Optional[Path]:
        """Returns the user-selected temp working folder, or None for Auto (beside output file)."""
        if not hasattr(self, "temp_dir_edit"):
            return None
        val = self.temp_dir_edit.text().strip()
        return Path(val) if val else None

    def browse_temp_dir(self):
        start_dir = self.temp_dir_edit.text().strip() or (
            str(Path(self.output_path_edit.text()).parent) if self.output_path_edit.text().strip() else ""
        )
        folder = QFileDialog.getExistingDirectory(self, "Select Temporary Working Folder", start_dir)
        if folder:
            self.temp_dir_edit.setText(folder)

    def on_temp_dir_changed(self, text: str):
        val = text.strip()
        self.settings.setValue("temp_dir", val)
        self.update_temp_dir_space_label()

    def update_temp_dir_space_label(self):
        if not hasattr(self, "temp_space_lbl"):
            return
        val = self.temp_dir_edit.text().strip()
        if not val:
            self.temp_space_lbl.setText("Auto (Output Drive)")
            self.temp_space_lbl.setStyleSheet("font-size: 11px; color: #64748B; padding: 2px 6px;")
            return
        import shutil
        probe_path = Path(val)
        while not probe_path.exists() and probe_path.parent != probe_path:
            probe_path = probe_path.parent
        try:
            free_gb = shutil.disk_usage(str(probe_path)).free / (1024 ** 3)
            if free_gb < 25.0:
                self.temp_space_lbl.setText(f"⚠️ {free_gb:.1f} GB free")
                self.temp_space_lbl.setStyleSheet("font-size: 11px; font-weight: bold; color: #DC2626; padding: 2px 6px;")
            else:
                self.temp_space_lbl.setText(f"✅ {free_gb:,.1f} GB free")
                self.temp_space_lbl.setStyleSheet("font-size: 11px; font-weight: bold; color: #16A34A; padding: 2px 6px;")
        except Exception:
            self.temp_space_lbl.setText("⚠️ Invalid path")
            self.temp_space_lbl.setStyleSheet("font-size: 11px; font-weight: bold; color: #D97706; padding: 2px 6px;")

    def on_preset_changed(self, index: int):
        if index == 0:  # VR
            self.bitrate_slider.setValue(20)
            self.bluray_cap_cb.setChecked(False)
        elif index == 1:  # BD-50
            self.bitrate_slider.setValue(40)
            self.bluray_cap_cb.setChecked(True)
        elif index == 2:  # BD-25
            self.bitrate_slider.setValue(23)
            self.bluray_cap_cb.setChecked(True)

    def on_bitrate_changed(self, val: int):
        left = val * 0.70
        right = val * 0.30
        self.bitrate_label.setText(f"Target Bitrate: {val} Mbps (Left: {left:.1f} Mbps | Right: {right:.1f} Mbps)")

    def log(self, text: str):
        self.console.append(text)

    def start_encode(self):
        if not self.input_file:
            self.log("⚠️ Please select an input 3D video file first.")
            return

        out_path_str = self.output_path_edit.text().strip()
        if not out_path_str:
            self.log("⚠️ Please specify an output save destination first.")
            return

        out_path = Path(out_path_str)

        layout_idx = self.layout_combo.currentIndex()
        layout_override = None
        right_input = None
        if layout_idx == 1:
            layout_override = StereoFormat.HALF_SBS
        elif layout_idx == 2:
            layout_override = StereoFormat.HALF_TAB
        elif layout_idx == 3:
            layout_override = StereoFormat.DUAL_FILES
            right_input = self.right_file

        custom_title = self.title_edit.text().strip() or None

        selected_engine = "native_mvc" if self.engine_mode_combo.currentIndex() == 0 else "gpu_turbo"

        chap_mode = self.chapter_mode_combo.currentIndex()
        if chap_mode == 0:
            chap_interval = 5
        elif chap_mode == 1:
            chap_interval = 5
        elif chap_mode == 2:
            chap_interval = 10
        else:
            chap_interval = None

        audio_opt_idx = self.audio_output_combo.currentIndex()
        if audio_opt_idx == 0:
            selected_lossless = "passthrough"
        elif audio_opt_idx == 1:
            selected_lossless = "dtshd-ma"
        else:
            selected_lossless = "truehd"

        selected_track = None
        if self.audio_input_combo.isVisible() and self.audio_input_combo.currentIndex() > 0:
            selected_track = self.audio_input_combo.currentData()

        job = EncodeJob(
            input_file=self.input_file,
            right_file=right_input,
            output_file=Path(out_path),
            target_bitrate_mbps=self.bitrate_slider.value(),
            strict_bluray=self.bluray_cap_cb.isChecked(),
            swap_eyes=self.swap_eyes,
            title=custom_title,
            layout_override=layout_override,
            auto_detect_inverted_eyes=self.auto_fix_inverted_cb.isChecked(),
            engine_mode=selected_engine,
            chapter_interval_minutes=chap_interval,
            lossless_audio_format=selected_lossless,
            selected_audio_track=selected_track,
            custom_audio_streams=self.current_audio_streams if self.current_audio_streams else None,
            hardware_encoder=self.hw_encoder_combo.currentData(),
            temp_dir=self.get_configured_temp_dir(),
        )

        self.start_btn.setEnabled(False)
        self.progress_bar.setValue(0)
        self.status_label.setText("Status: Starting pipeline...")
        self.log("Starting StereoForge pipeline execution...")

        self.worker = WorkerThread(job)
        self.worker.progress_signal.connect(self.on_worker_progress)
        self.worker.finished_signal.connect(self.on_worker_finished)
        self.worker.start()

    def on_worker_progress(self, msg: str, pct: float):
        self.progress_bar.setValue(int(pct * 100))
        self.status_label.setText(f"Status: {msg}")
        self.log(msg)

    def on_worker_finished(self, success: bool, out_file: str):
        self.start_btn.setEnabled(True)
        if success:
            self.progress_bar.setValue(100)
            self.status_label.setText("Status: 🎉 Encode Completed Successfully!")
            self.log(f"🎉 Encode completed successfully! File: {out_file}")
        else:
            self.status_label.setText("Status: ❌ Encode Failed")
            self.log("❌ Encode failed. Check logs above for details.")

    def on_burn_clicked(self):
        target_path = Path(self.output_path_edit.text().strip()) if self.output_path_edit.text().strip() else None
        if not target_path or not target_path.exists() or target_path.suffix.lower() != ".iso":
            iso_file, _ = QFileDialog.getOpenFileName(
                self, "Select 3D Blu-ray ISO to Burn", "", "Blu-ray Disc Images (*.iso);;All Files (*.*)"
            )
            if not iso_file:
                return
            target_path = Path(iso_file)

        dlg = BurnDiscDialog(target_path, self)
        dlg.exec()

    def on_batch_burn_clicked(self):
        sel = self.batch_table.selectedItems()
        target_iso = None
        if sel:
            row = sel[0].row()
            if row < len(self.batch_jobs):
                cand = self.batch_jobs[row].output_file
                if cand.suffix.lower() == ".iso" and cand.exists():
                    target_iso = cand

        if not target_iso:
            iso_file, _ = QFileDialog.getOpenFileName(
                self, "Select 3D Blu-ray ISO to Burn", "", "Blu-ray Disc Images (*.iso);;All Files (*.*)"
            )
            if not iso_file:
                return
            target_iso = Path(iso_file)

        dlg = BurnDiscDialog(target_iso, self)
        dlg.exec()


def main():
    if not HAS_PYSIDE6:
        print("[StereoForge] Error: PySide6 is not installed. Run 'pip install PySide6' to launch the GUI.")
        return 1

    app = QApplication(sys.argv)
    window = StereoForgeWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
