import sys
import os
import sqlite3
import json
import numpy as np
from pypdf import PdfReader
from sentence_transformers import SentenceTransformer
from PySide6.QtCore import Qt, Signal, QObject
from PySide6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout, 
    QTextEdit, QLineEdit, QListWidget, QListWidgetItem, 
    QPushButton, QLabel
)
from PySide6.QtGui import QKeySequence, QShortcut, QDragEnterEvent, QDropEvent
from pynput import keyboard

# Load the local embedding model once on startup
print("⏳ Loading local embedding model...")
model = SentenceTransformer("all-MiniLM-L6-v2")
print("✅ Model loaded!")


# --- DATABASE SETUP & MIGRATION ---
def init_db():
    conn = sqlite3.connect("braindump.db")
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS dumps (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            content TEXT NOT NULL,
            type TEXT,
            embedding TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    
    cursor.execute("PRAGMA table_info(dumps)")
    columns = [column[1] for column in cursor.fetchall()]
    if "embedding" not in columns:
        cursor.execute("ALTER TABLE dumps ADD COLUMN embedding TEXT")
        print("⚡ Migrated database: Added 'embedding' column!")

    cursor.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS dumps_fts USING fts5(
            title, content, content='dumps', content_rowid='id'
        )
    """)
    conn.commit()
    conn.close()


def save_dump(content: str, title_override: str = None, type_override: str = None):
    if not content.strip():
        return
    
    # Auto-detect type if not provided
    content_type = type_override or "text"
    if not type_override:
        if content.startswith(("http://", "https://")):
            content_type = "url"
        elif any(k in content for k in ["def ", "class ", "function", "import ", "const ", "let "]):
            content_type = "code"

    lines = content.strip().split("\n")
    title = title_override or (lines[0][:50] if lines else "Untitled Dump")

    # Generate Vector Embedding
    embedding_vector = model.encode(content).tolist()
    embedding_json = json.dumps(embedding_vector)

    conn = sqlite3.connect("braindump.db")
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO dumps (title, content, type, embedding) VALUES (?, ?, ?, ?)",
        (title, content, content_type, embedding_json)
    )
    dump_id = cursor.lastrowid
    cursor.execute(
        "INSERT INTO dumps_fts (rowid, title, content) VALUES (?, ?, ?)",
        (dump_id, title, content)
    )
    conn.commit()
    conn.close()
    print(f"✅ Saved & Embedded [{content_type}]: {title}")


# --- COSINE SIMILARITY SEARCH ---
def cosine_similarity(a, b):
    return np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b))


def semantic_search(query: str, limit=5):
    if not query.strip():
        return []

    query_vec = model.encode(query)

    conn = sqlite3.connect("braindump.db")
    cursor = conn.cursor()
    cursor.execute("SELECT id, title, content, type, embedding FROM dumps WHERE embedding IS NOT NULL")
    rows = cursor.fetchall()
    conn.close()

    results = []
    for row_id, title, content, c_type, emb_str in rows:
        doc_vec = np.array(json.loads(emb_str))
        score = cosine_similarity(query_vec, doc_vec)
        results.append({
            "id": row_id,
            "title": title,
            "content": content,
            "type": c_type,
            "score": float(score)
        })

    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:limit]


# --- HELPER FOR FILE EXTRACTION ---
def extract_text_from_file(file_path: str) -> tuple[str, str, str]:
    filename = os.path.basename(file_path)
    ext = os.path.splitext(filename)[1].lower()

    if ext == ".pdf":
        reader = PdfReader(file_path)
        extracted = []
        for page in reader.pages:
            text = page.extract_text()
            if text:
                extracted.append(text)
        content = "\n".join(extracted)
        return filename, content, "pdf"

    # Fallback to plain text reading for .txt, .py, .md, .js, .json, etc.
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            content = f.read()
        return filename, content, "file"
    except Exception as e:
        return filename, f"Failed to read file: {e}", "error"


# --- GLOBAL HOTKEY SIGNALS ---
class HotkeySignals(QObject):
    show_dump = Signal()
    show_search = Signal()

signals = HotkeySignals()


# --- V3 QUICK DUMP WINDOW (WITH DRAG & DROP) ---
class QuickDumpWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.init_ui()

    def init_ui(self):
        self.setWindowFlags(Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint | Qt.Tool)
        self.setFixedSize(520, 240)
        self.setAcceptDrops(True)  # Enable Drag & Drop for the window

        layout = QVBoxLayout()
        layout.setContentsMargins(16, 16, 16, 16)

        header = QLabel("⚡ BrainDump — Quick Capture (Drop files here!)")
        header.setStyleSheet("font-weight: bold; color: #888888; font-size: 12px;")
        layout.addWidget(header)

        self.text_edit = QTextEdit()
        self.text_edit.setPlaceholderText("Paste text or drag and drop files (.pdf, .txt, .py, .md)...")
        self.text_edit.setStyleSheet("""
            QTextEdit {
                background-color: #1E1E1E;
                color: #FFFFFF;
                border: 2px dashed #333333;
                border-radius: 6px;
                padding: 8px;
                font-family: 'Consolas', 'Courier New', monospace;
                font-size: 13px;
            }
        """)
        layout.addWidget(self.text_edit)

        save_btn = QPushButton("Save & Embed (Ctrl+Enter)")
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

        shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        shortcut.activated.connect(self.handle_save)

        self.custom_title = None
        self.custom_type = None

    def dragEnterEvent(self, event: QDragEnterEvent):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self.text_edit.setStyleSheet("""
                QTextEdit {
                    background-color: #252526;
                    color: #FFFFFF;
                    border: 2px dashed #007ACC;
                    border-radius: 6px;
                    padding: 8px;
                }
            """)

    def dragLeaveEvent(self, event):
        self.text_edit.setStyleSheet("""
            QTextEdit {
                background-color: #1E1E1E;
                color: #FFFFFF;
                border: 2px dashed #333333;
                border-radius: 6px;
                padding: 8px;
            }
        """)

    def dropEvent(self, event: QDropEvent):
        self.dragLeaveEvent(None)
        urls = event.mimeData().urls()
        if urls:
            file_path = urls[0].toLocalFile()
            title, content, file_type = extract_text_from_file(file_path)
            
            self.custom_title = title
            self.custom_type = file_type
            
            self.text_edit.setPlainText(content[:2000])  # Preview first 2000 chars in UI
            print(f"📁 Loaded file: {title} ({file_type})")

    def show_and_focus(self):
        self.custom_title = None
        self.custom_type = None
        clipboard = QApplication.clipboard()
        self.text_edit.setPlainText(clipboard.text())
        self.text_edit.selectAll()
        
        screen = QApplication.primaryScreen().geometry()
        self.move((screen.width() - self.width()) // 2, (screen.height() - self.height()) // 3)
        
        self.show()
        self.raise_()
        self.activateWindow()
        self.text_edit.setFocus()

    def handle_save(self):
        text = self.text_edit.toPlainText()
        save_dump(text, title_override=self.custom_title, type_override=self.custom_type)
        self.text_edit.clear()
        self.hide()

    def changeEvent(self, event):
        if event.type() == event.Type.ActivationChange and not self.isActiveWindow():
            self.hide()
        super().changeEvent(event)


# --- SEMANTIC SEARCH WINDOW ---
class SearchWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.init_ui()

    def init_ui(self):
        self.setWindowFlags(Qt.WindowStaysOnTopHint | Qt.FramelessWindowHint | Qt.Tool)
        self.setFixedSize(600, 400)

        layout = QVBoxLayout()
        layout.setContentsMargins(16, 16, 16, 16)

        header = QLabel("🔍 BrainDump — Semantic Search")
        header.setStyleSheet("font-weight: bold; color: #888888; font-size: 12px;")
        layout.addWidget(header)

        self.search_bar = QLineEdit()
        self.search_bar.setPlaceholderText("Search notes & dropped files...")
        self.search_bar.setStyleSheet("""
            QLineEdit {
                background-color: #1E1E1E;
                color: #FFFFFF;
                border: 1px solid #007ACC;
                border-radius: 6px;
                padding: 8px;
                font-size: 14px;
            }
        """)
        self.search_bar.textChanged.connect(self.on_search)
        layout.addWidget(self.search_bar)

        self.results_list = QListWidget()
        self.results_list.setStyleSheet("""
            QListWidget {
                background-color: #1E1E1E;
                color: #FFFFFF;
                border: 1px solid #333333;
                border-radius: 6px;
            }
            QListWidget::item {
                padding: 10px;
                border-bottom: 1px solid #2A2A2A;
            }
            QListWidget::item:selected {
                background-color: #007ACC;
            }
        """)
        layout.addWidget(self.results_list)

        self.setLayout(layout)

    def show_and_focus(self):
        screen = QApplication.primaryScreen().geometry()
        self.move((screen.width() - self.width()) // 2, (screen.height() - self.height()) // 3)
        self.show()
        self.raise_()
        self.activateWindow()
        self.search_bar.setFocus()

    def on_search(self, query):
        self.results_list.clear()
        if not query.strip():
            return

        results = semantic_search(query)
        for res in results:
            match_pct = int(res["score"] * 100)
            item_text = f"[{match_pct}% match]  [{res['type'].upper()}] {res['title']}\n{res['content'][:80]}..."
            item = QListWidgetItem(item_text)
            self.results_list.addItem(item)

    def changeEvent(self, event):
        if event.type() == event.Type.ActivationChange and not self.isActiveWindow():
            self.hide()
        super().changeEvent(event)


# --- GLOBAL HOTKEYS ---
def start_global_hotkeys():
    hotkey = keyboard.GlobalHotKeys({
        '<ctrl>+<shift>+<space>': lambda: signals.show_dump.emit(),
        '<ctrl>+<alt>+f': lambda: signals.show_search.emit()
    })
    hotkey.start()


if __name__ == "__main__":
    init_db()

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    dump_win = QuickDumpWindow()
    search_win = SearchWindow()

    signals.show_dump.connect(dump_win.show_and_focus)
    signals.show_search.connect(search_win.show_and_focus)

    start_global_hotkeys()

    print("🚀 BrainDump V3 (Drag & Drop + PDF Support) is live!")
    print("👉 Hotkey Dump:   Ctrl + Shift + Space")
    print("👉 Hotkey Search: Ctrl + Alt + F")

    sys.exit(app.exec())