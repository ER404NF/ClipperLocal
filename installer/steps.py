"""ClipperLocal installer steps. Run by ClipperLocal-Setup.exe after it has set up Python with uv.
The steps themselves live in app/setup_steps.py so the app's Setup page can run the same ones.

  python installer/steps.py            (everything)
  python installer/steps.py models     (one step)
  python installer/steps.py admin      (firewall + Tailscale, needs admin)"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import setup_steps  # noqa: E402

if __name__ == "__main__":
    sys.exit(setup_steps.main(sys.argv[1:]))
