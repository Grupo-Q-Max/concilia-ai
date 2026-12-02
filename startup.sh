#!/bin/bash
python -c "import cv2" 2>/dev/null || (pip uninstall -y opencv-python 2>/dev/null; pip install --no-cache-dir --force-reinstall opencv-python-headless)
python -m uvicorn app.main:app --app-dir backend --host 0.0.0.0 --port 8000
