"""简化缠论模块：段识别（兼容入口）与全景结构分析。"""

from qd.chan.analysis import analyze_chan
from qd.chan.segments import (
    build_segments,
    build_strokes,
    compute_segments,
    detect_fractals,
    merge_bars,
    prepare_bars,
)

__all__ = [
    "analyze_chan",
    "build_segments",
    "build_strokes",
    "compute_segments",
    "detect_fractals",
    "merge_bars",
    "prepare_bars",
]
