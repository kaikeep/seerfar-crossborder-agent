# -*- coding: utf-8 -*-
"""pytest 配置：确保 backend/ 在 sys.path 中。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
