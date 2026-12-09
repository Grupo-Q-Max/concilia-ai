#!/bin/bash
python -c "import cv2" 2>/dev/null || (python -m pip uninstall -y opencv-python 2>/dev/null || true; python -m pip install --no-cache-dir --no-deps --force-reinstall opencv-python-headless)
exec python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000
