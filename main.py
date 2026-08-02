import sys
import sqlite3
import pyperclip  # Built into/compatible with standard clipboard ops
from PySide6.QtCore import Qt, Signal, QObject
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QTextEdit, 
    QPushButton, QLabel, QSystemTrayIcon, QMenu
)
from PySide6.QtGui import QKeySequence, QShortcut, QIcon
from pynput import keyboard


# --- DATABASE SETUP ---
def init_db():
    conn = sqlite3.connect("braindump.db")
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS dumps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            content TEXT NOT NULL,
            type TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    # Full-Text Search Table for fast retrieval later
    cursor.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS dumps_fts USING fts5(
            title, content, content='dumps', content_rowid='id'
        )
    """)
    conn.commit()
    conn.close()


def save_dump(content: str):
    if not content.strip():
        return
    
    # Simple Content Auto-Detection
    content_type = "text"
    if content.startswith(("http://", "https://")):
        content_type = "url"
    elif any(k in content for k in ["def ", "class ", "function", "import ", "const ", "let "]):
        content_type = "code"

    # Extract first line as tentative title
    lines = content.strip().split("\n")
    title = lines[0][:50] if lines else "Untitled Dump"

    conn = sqlite3.connect("braindump.db")
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO dumps (title, content, type) VALUES (?, ?, ?)",
        (title, content, content_type)
    )
    dump_id = cursor.lastrowid
    cursor.execute(
        "INSERT INTO dumps_fts (rowid, title, content) VALUES (?, ?, ?)",
        (dump_id, title, content)
    )
    conn.commit()
    conn.close()
    print(f"✅ Saved [{content_type}]: {title}")


# --- GLOBAL HOTKEY SIGNAL HELPER ---
class HotkeySignals(QObject):
    triggered = Signal()

signals = HotkeySignals()


# --- QUICK DUMP WINDOW ---
class QuickDumpWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.init_ui()

    def init_ui(self):
        # Window Flags: Always on top, Frameless floating window
        self.setWindowFlags(Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setFixedSize(500, 220)

        layout = QVBoxLayout()
        layout.setContentsMargins(16, 16, 16, 16)

        header = QLabel("⚡ BrainDump — Quick Capture")
        header.setStyleSheet("font-weight: bold; color: #888888; font-size: 12px;")
        layout.addWidget(header)

        self.text_edit = QTextEdit()
        self.text_edit.setPlaceholderText("Dump anything here... (Ctrl+Enter to save)")
        self.text_edit.setStyleSheet("""
            QTextEdit {
                background-color: #1E1E1E;
                color: #FFFFFF;
                border: 1px solid #333333;
                border-radius: 6px;
                padding: 8px;
                font-family: 'Consolas', 'Courier New', monospace;
                font-size: 13px;
            }
        """)
        layout.addWidget(self.text_edit)

        save_btn = QPushButton("Save & Close (Ctrl+Enter)")
        save_btn.setStyleSheet("""
            QPushButton {
                background-color: #007ACC;
                color: white;
                border: none;
                border-radius: 4px;
                padding: 6px;
                font-weight: bold;
            }
            QPushButton:hover { background-color: #0098FF; }
        """)
        save_btn.clicked.connect(self.handle_save)
        layout.addWidget(save_btn)

        self.setLayout(layout)

        # Shortcut for quick submit: Ctrl+Enter inside the window
        shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        shortcut.activated.connect(self.handle_save)

    def show_and_focus(self):
        # Auto-fill from system clipboard on show
        clipboard = QApplication.clipboard()
        clip_text = clipboard.text()
        
        self.text_edit.setPlainText(clip_text)
        self.text_edit.selectAll()  # Select all text so user can easily overwrite if not using clipboard
        
        # Center on screen
        screen = QApplication.primaryScreen().geometry()
        self.move((screen.width() - self.width()) // 2, (screen.height() - self.height()) // 3)
        
        self.show()
        self.raise_()
        self.activateWindow()
        self.text_edit.setFocus()

    def handle_save(self):
        text = self.text_edit.toPlainText()
        save_dump(text)
        self.text_edit.clear()
        self.hide()

    # Hide window if it loses focus (Clicking away)
    def changeEvent(self, event):
        if event.type() == event.Type.ActivationChange and not self.isActiveWindow():
            self.hide()
        super().changeEvent(event)


# --- MAIN APP & HOTKEY LISTENER ---
def start_global_hotkey():
    # Global listener using pynput
    # Shortcut: <ctrl>+<shift>+<space>
    def on_activate():
        signals.triggered.emit()

    hotkey = keyboard.GlobalHotKeys({
        '<ctrl>+<shift>+<space>': on_activate
    })
    hotkey.start()


if __name__ == "__main__":
    init_db()

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)  # Keep app running in background

    dump_win = QuickDumpWindow()
    signals.triggered.connect(dump_win.show_and_focus)

    # Start low-level global key listener
    start_global_hotkey()

    print("🚀 BrainDump is running in background!")
    print("Press Ctrl + Shift + Space anywhere to trigger Quick Dump.")

    sys.exit(app.exec())