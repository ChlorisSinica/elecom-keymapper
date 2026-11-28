"""Double-click to open EX-G Launcher without a console window.

Same as running mapper_web.py: reopens the browser if the app is already running.
"""
from pathlib import Path
import runpy

runpy.run_path(str(Path(__file__).resolve().with_name('mapper_web.py')), run_name='__main__')
