"""Optional OS integration. Tk popup is separate from nexa's UI thread."""
from __future__ import annotations

import os
import subprocess
import sys


def capture(project=None):
    try:
        import tkinter as tk
        from tkinter import messagebox
    except ImportError:
        print('Quick capture needs system Tk (Debian/Ubuntu: sudo apt install python3-tk).',file=sys.stderr)
        return 1
    from .db import Database
    from .workspace import Workspace
    from .cli import _project

    root = tk.Tk()
    root.title('Hibi · Quick capture')
    root.geometry('540x170')
    root.attributes('-topmost',True)
    tk.Label(root,text='Capture a task · tomorrow !high #tag').pack(pady=(16,4))
    text = tk.Entry(root,width=60)
    text.pack(padx=18,pady=6)
    text.focus_force()

    def save(*_):
        db = Database()
        try:
            Workspace(db).quick_add(_project(db,project),text.get())
        except (ValueError, OSError) as exc:
            messagebox.showerror('Could not capture',str(exc),parent=root)
        else:
            root.destroy()
        finally:
            db.conn.close()
    tk.Button(root,text='Save task (Enter)',command=save).pack(pady=8)
    root.bind('<Return>',save)
    root.bind('<Escape>',lambda *_: root.destroy())
    root.mainloop()
    return 0


def tray():
    try:
        import pystray
        from PIL import Image, ImageDraw
    except ImportError:
        print('Install optional tray dependencies: pip install pystray Pillow pynput', file=sys.stderr)
        return 1

    children = []
    def launch(command):
        # Keep at most one live capture popup or main window per tray process.
        children[:] = [(cmd,p) for cmd,p in children if p.poll() is None]
        if not any(cmd == command for cmd,p in children):
            children.append((command,subprocess.Popen([sys.executable,'-m','hibi.cli',*command])))
    image = Image.new('RGB',(64,64),'#101014')
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((12,12,52,52),radius=12,fill='#67a4ff')
    draw.line((23,23,23,42,23,33,41,33,41,23,41,42),fill='white',width=4)
    listener = None

    def quit_tray(icon,*_):
        if listener:
            listener.stop()
        icon.stop()
    icon = pystray.Icon('hibi',image,'Hibi · 日々',menu=pystray.Menu(
        pystray.MenuItem('Quick capture · Ctrl+Alt+H',lambda *_: launch(('capture',)),default=True),
        pystray.MenuItem('Open Hibi',lambda *_: launch(())),
        pystray.MenuItem('Quit tray',quit_tray)))
    # Wayland blocks global key listeners by design: users bind `hibi capture`
    # using their compositor/desktop shortcut settings instead.
    if not os.environ.get('WAYLAND_DISPLAY'):
        try:
            from pynput.keyboard import GlobalHotKeys
            listener = GlobalHotKeys({'<ctrl>+<alt>+h':lambda: launch(('capture',))})
            listener.start()
        except (ImportError, OSError, RuntimeError) as exc:
            print(f'Global hotkey unavailable ({exc}); use the tray menu or bind hibi capture.',file=sys.stderr)
    try:
        icon.run()
    finally:
        if listener:
            listener.stop()
    return 0
