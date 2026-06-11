"""framebot — Discord Message Screenshot Analyzer & Perfect Cropper

Detects Discord UI elements by pixel color analysis, finds message
boundaries, identifies reactions/images, and crops with perfect framing.
"""

import numpy as np
from PIL import Image
from pathlib import Path
from dataclasses import dataclass
from typing import Optional

# ── Discord Dark Theme Color Constants (RGB) ──────────────────────────
# These are the actual hex values from Discord's dark theme UI
BG          = (49, 51, 56)      # #313338  — main chat background
TEXT        = (219, 222, 225)   # #dbdee1  — default text color
MUTED       = (148, 155, 164)   # #949ba4  — timestamps, non-essential text
BLURPLE     = (88, 101, 242)    # #5865f2  — reactions border, accent
STATUS_ON   = (35, 165, 90)     # #23a55a  — online status
STATUS_DND  = (240, 71, 71)     # roles
STATUS_IDLE = (240, 178, 50)    # #f0b232  — idle
CHANNEL_BG  = (43, 45, 49)      # #2b2d31  — channel sidebar
HOVER_BG    = (46, 48, 53)      # #2e3035  — message hover
INPUT_BG    = (56, 58, 64)      # #383a40  — message input area
EMBED_BG    = (47, 49, 54)      # #2f3136  — embed background
DIVIDER     = (30, 31, 34)      # #1e1f22  — new day divider

# Discord spacing measurements (pixels at 1x UI scale)
AVATAR_WIDTH    = 36    # avatar circle diameter
AVATAR_PADDING  = 16    # space from left edge to avatar
CONTENT_GAP     = 16    # gap between avatar column and text content
MSG_PAD_TOP     = 4     # padding above message text
MSG_PAD_BOTTOM  = 4     # padding below message text
MSG_GAP         = 16    # vertical gap between messages
LEFT_MARGIN     = 16    # left margin of chat area
RIGHT_MARGIN    = 48    # right margin (includes scrollbar area)
COMPACT_GAP     = 4     # gap between messages in compact mode

COLOR_TOLERANCE = 12    # ± tolerance for color matching


# ── Helper ────────────────────────────────────────────────────────────

def _color_dist(c1: tuple, c2: tuple) -> int:
    return max(abs(int(c1[i]) - int(c2[i])) for i in range(3))


def _match_color(pixel: tuple, target: tuple, tol: int = COLOR_TOLERANCE) -> bool:
    return _color_dist(pixel[:3], target) <= tol


@dataclass
class MessageRegion:
    """Bounding box of a detected message in the screenshot."""
    y_top: int
    y_bottom: int
    x_left: int
    x_right: int
    has_reactions: bool = False
    has_image: bool = False
    is_compact: bool = False  # adjacent message without avatar


@dataclass
class AnalysisResult:
    """Full analysis result for a screenshot."""
    regions: list[MessageRegion]
    detected_bg: tuple
    image_size: tuple
    theme: str  # 'dark' or 'light'


# ── Analyzer Engine ────────────────────────────────────────────────────

class ScreenshotAnalyzer:
    """Analyze a Discord screenshot and find perfectly croppable regions."""

    def __init__(self, tolerance: int = COLOR_TOLERANCE):
        self.tol = tolerance

    def analyze(self, image_path: str | Path) -> AnalysisResult:
        img = Image.open(image_path).convert('RGB')
        arr = np.array(img, dtype=np.uint8)
        h, w, _ = arr.shape
        self._img_w = w  # store for reaction detection etc.

        detected_bg = self._detect_background(arr)
        theme = self._detect_theme(arr, detected_bg)

        regions = self._find_messages(arr, detected_bg)

        return AnalysisResult(
            regions=regions,
            detected_bg=detected_bg,
            image_size=(w, h),
            theme=theme,
        )

    def _detect_background(self, arr: np.ndarray) -> tuple:
        """Sample corners and edges to find the dominant background color."""
        h, w, _ = arr.shape
        samples = []

        # corners
        for y, x in [(5, 5), (5, w - 5), (h - 5, 5), (h - 5, w - 5)]:
            samples.append(tuple(arr[y, x, :3]))

        # left edge (middle)
        for y in range(h // 4, 3 * h // 4, 20):
            samples.append(tuple(arr[y, 5, :3]))

        # find the most common color cluster
        best_color = max(samples, key=lambda c: samples.count(c))

        # also try to match known Discord backgrounds
        for known in [BG, CHANNEL_BG, (255, 255, 255), (54, 57, 63)]:
            if _match_color(best_color, known, tol=20):
                return known

        # average the sample cluster that's closest to known Discord BG
        close_samples = [s for s in samples if _match_color(s, BG, tol=30)]
        if close_samples:
            avg = tuple(int(np.mean([s[i] for s in close_samples])) for i in range(3))
            return avg

        return best_color

    def _detect_theme(self, arr: np.ndarray, bg: tuple) -> str:
        """Determine dark or light theme."""
        brightness = 0.299 * bg[0] + 0.587 * bg[1] + 0.114 * bg[2]
        return 'dark' if brightness < 128 else 'light'

    def _find_messages(self, arr: np.ndarray, bg: tuple) -> list[MessageRegion]:
        h, w, _ = arr.shape

        # per-row count of non-background pixels
        diff = np.abs(arr.astype(np.int16) - np.array(bg, dtype=np.int16))
        max_diff = diff.max(axis=2)
        n_bg = np.sum(max_diff > self.tol, axis=1)

        # pass 1: find raw content blocks (runs of rows with ≥3 non-bg pixels)
        # small bridging (5px) handles single-pixel noise gaps
        from scipy.ndimage import uniform_filter1d
        raw_content = (n_bg >= 3).astype(float)
        bridged = uniform_filter1d(raw_content, size=5, mode='constant')
        is_content = bridged > 0

        raw_blocks = []
        in_msg = False
        start = 0
        for y in range(h):
            if is_content[y] and not in_msg:
                in_msg = True
                start = y
            elif not is_content[y] and in_msg:
                in_msg = False
                raw_blocks.append((start, y))
        if in_msg:
            raw_blocks.append((start, h - 1))

        MIN_BLOCK = 8
        raw_blocks = [(s, e) for s, e in raw_blocks if e - s >= MIN_BLOCK]

        # pass 2: compute x-bounds for each block, merge siblings
        # (text + image from same message have overlapping x-ranges)
        if not raw_blocks:
            return []

        block_info = []
        for s, e in raw_blocks:
            xl, xr = self._find_x_bounds(arr[s:e, :, :], bg)
            if xr - xl > 20:
                block_info.append({'y0': s, 'y1': e, 'xl': xl, 'xr': xr})

        if not block_info:
            return []

        # merge adjacent blocks with overlapping x ranges and gaps < 55px
        merged = [block_info[0]]
        for b in block_info[1:]:
            prev = merged[-1]
            x_overlap = min(prev['xr'], b['xr']) - max(prev['xl'], b['xl'])
            gap = b['y0'] - prev['y1']
            # merge if: x-overlap > 20px AND gap < 55px (at 2x, ~27.5 CSS px)
            if gap < 55 and x_overlap > 20:
                merged[-1] = {
                    'y0': prev['y0'], 'y1': max(prev['y1'], b['y1']),
                    'xl': min(prev['xl'], b['xl']),
                    'xr': max(prev['xr'], b['xr']),
                }
            else:
                merged.append(b)

        regions = []
        for info in merged:
            region = self._analyze_block(arr, info['y0'], info['y1'], bg)
            if region:
                regions.append(region)

        return regions

    def _find_x_bounds(self, sub: np.ndarray, bg: tuple) -> tuple[int, int]:
        """Find horizontal bounds of non-background content in a sub-image."""
        h_s, w_s, _ = sub.shape
        col_scores = np.array([
            np.sum(
                np.max(np.abs(sub[::2, x, :3].astype(np.int16) - np.array(bg[:3], dtype=np.int16)), axis=1)
                > self.tol + 8
            )
            for x in range(w_s)
        ])
        # columns where >10% of sampled pixels are non-bg
        active = col_scores > max(1, h_s * 0.03)
        if not active.any():
            return 0, w_s - 1
        xl = int(np.argmax(active))
        xr = int(w_s - 1 - np.argmax(active[::-1]))
        # pad slightly
        xl = max(0, xl - 3)
        xr = min(w_s - 1, xr + 3)
        return xl, xr

    def _analyze_block(
        self, arr: np.ndarray, y_top: int, y_bottom: int, bg: tuple
    ) -> Optional[MessageRegion]:
        h, w, _ = arr.shape
        sub = arr[y_top:y_bottom, :, :]

        x_left, x_right = self._find_x_bounds(sub, bg)

        # minimum width check
        if x_right - x_left < 20:
            return None

        # detect reactions (blurple border)
        has_reactions = self._detect_reactions(sub, x_left, x_right)

        # detect images (high color variance)
        has_image = self._detect_image(sub, x_left, x_right)

        # refine vertical bounds to trim partial edges
        y_top_refined, y_bottom_refined = self._refine_vertical(
            arr, y_top, y_bottom, x_left, x_right, bg
        )

        return MessageRegion(
            y_top=y_top_refined,
            y_bottom=y_bottom_refined,
            x_left=x_left,
            x_right=x_right,
            has_reactions=has_reactions,
            has_image=has_image,
        )

    def _detect_reactions(
        self, sub: np.ndarray, x_left: int, x_right: int
    ) -> bool:
        """Detect blurple (#5865f2) pixels that indicate reaction borders.
        Checks for horizontal runs of blurple in the bottom portion."""
        if not hasattr(self, '_img_w'):
            return False

        # avatar column area ≈ 8% of image width
        # (40px CSS avatar column + 16px gap ≈ 7% + margin)
        avatar_end = int(self._img_w * 0.08)

        bottom = sub[max(0, sub.shape[0] - 50):, :, :]
        if bottom.size == 0:
            return False

        # scan for horizontal runs of blurple (reaction borders)
        for y in range(0, bottom.shape[0], 2):
            row = bottom[y, avatar_end:min(x_right, bottom.shape[1]), :]
            run = 0
            for x in range(0, row.shape[0], 3):
                if _match_color(row[x], BLURPLE, tol=18):
                    run += 1
                    if run >= 4:  # 4+ blurple pixels in a row ≈ reaction border
                        return True
                else:
                    run = 0
        return False

    def _detect_image(self, sub: np.ndarray, x_left: int, x_right: int) -> bool:
        """Detect images by checking for anomalously high color variance.
        Checks sub-regions (bottom portion) to handle text+image merged regions."""
        content = sub[:, x_left:x_right, :]
        if content.size == 0:
            return False

        h_c, w_c, _ = content.shape
        if h_c < 10 or w_c < 10:
            return False

        # check multiple vertical strips for high variance
        # images typically occupy a large bottom portion of the region
        strips = [
            content[max(0, h_c // 2):, :, :],          # bottom half
            content[max(0, h_c * 3 // 4):, :, :],      # bottom quarter
            content,                                     # full
        ]

        for strip in strips:
            if strip.shape[0] < 10:
                continue
            std_r = float(np.std(strip[::2, ::2, 0]))
            std_g = float(np.std(strip[::2, ::2, 1]))
            std_b = float(np.std(strip[::2, ::2, 2]))
            mean_std = (std_r + std_g + std_b) / 3

            if mean_std > 30:
                # confirm with color diversity
                flat = strip.reshape(-1, 3)
                if len(flat) > 200:
                    sampled = flat[np.random.choice(
                        len(flat), min(1000, len(flat)), replace=False
                    )]
                    unique = len(set(tuple(p) for p in sampled))
                    if unique / len(sampled) > 0.15:
                        return True
                else:
                    return True

        return False

    def _refine_vertical(
        self, arr: np.ndarray, y_top: int, y_bottom: int,
        x_left: int, x_right: int, bg: tuple
    ) -> tuple[int, int]:
        """Trim partial background rows at top and bottom of region.
        Checks the full content width (past avatar column) for actual content."""
        h, w, _ = arr.shape

        # skip the avatar column area — content starts after it
        # (~8% of image width at 1x rendering)
        avatar_end = int(w * 0.08)
        check_x1 = max(x_left, avatar_end)
        check_x2 = min(x_right, w)

        if check_x2 <= check_x1:
            return y_top, y_bottom

        content_slice = arr[y_top:y_bottom, check_x1:check_x2, :]

        # trim from top: remove leading bg-only rows
        trim_top = 0
        for y in range(content_slice.shape[0]):
            row = content_slice[y]
            non_bg = sum(
                1 for p in row[::3]
                if not _match_color(p, bg, self.tol + 8)
            )
            if non_bg == 0:
                trim_top = y + 1
            else:
                break

        # trim from bottom: remove trailing bg-only rows
        trim_bot = 0
        for y in range(content_slice.shape[0] - 1, -1, -1):
            row = content_slice[y]
            non_bg = sum(
                1 for p in row[::3]
                if not _match_color(p, bg, self.tol + 8)
            )
            if non_bg == 0:
                trim_bot = content_slice.shape[0] - y
            else:
                break

        new_top = min(y_top + trim_top, y_bottom - 2)
        new_bot = max(y_bottom - trim_bot, new_top + 2)
        return new_top, new_bot


def crop_region(
    img: Image.Image,
    region: MessageRegion,
    padding: int = 24,
    bg_color: tuple = BG,
) -> Image.Image:
    """Crop a message region with perfect even padding."""
    x1 = max(0, region.x_left - padding)
    y1 = max(0, region.y_top - padding)
    x2 = min(img.width, region.x_right + padding)
    y2 = min(img.height, region.y_bottom + padding)

    cropped = img.crop((x1, y1, x2, y2))
    return cropped


def crop_all_regions(
    image_path: str | Path,
    output_dir: str | Path = 'cropped',
    padding: int = 24,
) -> AnalysisResult:
    """Analyze and crop all message regions from a Discord screenshot."""
    analyzer = ScreenshotAnalyzer()
    result = analyzer.analyze(image_path)

    img = Image.open(image_path).convert('RGB')
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    for i, region in enumerate(result.regions):
        cropped = crop_region(img, region, padding, result.detected_bg)
        label = 'msg'
        if region.has_image:
            label = 'img'
        if region.has_reactions:
            label = 'react'
        if region.has_image and region.has_reactions:
            label = 'react_img'

        out_path = out_dir / f'{label}_{i:03d}.png'
        cropped.save(out_path, 'PNG')

    return result


def analyze_screenshot(image_path: str | Path) -> AnalysisResult:
    """Quick analysis entry point."""
    analyzer = ScreenshotAnalyzer()
    return analyzer.analyze(image_path)
