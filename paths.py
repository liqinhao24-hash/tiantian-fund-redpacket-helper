"""Per-user paths shared by both platforms. Importing this module has no side effects."""
import os
from pathlib import Path
import sys

WINDOWS = sys.platform == "win32"
HOME = Path.home()
if WINDOWS:
    LOCAL = Path(os.environ.get("LOCALAPPDATA", HOME / "AppData/Local"))
    ROOT = LOCAL / "FundDayOpen"
    DATA = LOCAL / "TTFund/ttfund-skills"
    BUNDLE = DATA.parent / "ttskill-base/ttskill-base-win32-x64-0.1.2"
    ENTRY = BUNDLE.parent / "bin/ttskill.cmd"
    NODE = BUNDLE / "runtime/node.exe"
    STATE = ROOT / "state"
else:
    ROOT = HOME / "Library/Application Support/FundDayOpen"
    DATA = HOME / "Library/Application Support/TTFund/ttfund-skills"
    BUNDLE = DATA.parent / "ttskill-base/ttskill-base-darwin-arm64-0.1.2"
    ENTRY = HOME / ".local/bin/ttskill"
    NODE = BUNDLE / "runtime/node"
    STATE = ROOT
