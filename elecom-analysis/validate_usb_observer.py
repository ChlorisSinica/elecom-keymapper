"""Bounded GUI/driver smoke test; run elevated via normal Windows UAC."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import traceback

root = Path(__file__).resolve().parent
result = dict(started_utc=datetime.now(timezone.utc).isoformat(), passed=False)
try:
    process = subprocess.run([str(Path(sys.executable).with_name('python.exe')),
                              str(root / 'observer_gui.py'), '--smoke-test-usb'],
                             capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
                             cwd=root, encoding='utf-8', errors='replace', env=__import__('os').environ | {'PYTHONUTF8': '1'})
    result.update(passed=process.returncode == 0, returncode=process.returncode,
                  stdout=process.stdout, stderr=process.stderr)
except Exception:
    result['error'] = traceback.format_exc()
finally:
    result['finished_utc'] = datetime.now(timezone.utc).isoformat()
    path = root / 'validation-sessions/usb-validation-run.json'
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
