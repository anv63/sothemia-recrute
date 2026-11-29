#!/usr/bin/env python3
"""Start the SothemIA Streamlit application with the current interpreter."""
import os
import subprocess
import sys


def main():
    app_script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
    sys.exit(subprocess.call([sys.executable, "-m", "streamlit", "run", app_script]))


if __name__ == "__main__":
    main()
