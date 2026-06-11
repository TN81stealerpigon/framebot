"""framebot demo — Interactive step-by-step terminal visualization.

Two modes:
  1) python demo.py <message_id> [channel_id]   — fetch + render + analyze from Discord
  2) python demo.py <image.png>                  — analyze a local screenshot

Shows exactly how framebot detects and crops Discord messages,
with live annotations and descriptive output for each phase.
"""

import sys, time, os, asyncio
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

from dotenv import load_dotenv

from framebot import (
    ScreenshotAnalyzer, crop_region,
    BG, TEXT, MUTED, BLURPLE, CHANNEL_BG, EMBED_BG,
    _match_color, COLOR_TOLERANCE,
)
from renderer import DiscordRenderer, MessageData, ReactData, AttachmentData, EmbedData

# ── ANSI colors ────────────────────────────────────────────────────────

C = {
    'reset': '\033[0m', 'bold': '\033[1m', 'dim': '\033[2m',
    'red': '\033[91m', 'green': '\033[92m', 'yellow': '\033[93m',
    'blue': '\033[94m', 'magenta': '\033[95m', 'cyan': '\033[96m',
    'white': '\033[97m', 'bg_blue': '\033[104m',
}

def rgb_ansi(r, g, b):
    return f'\033[38;2;{r};{g};{b}m'
def hex_color(rgb):
    return f'#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}'
def fmt_color(rgb, label=''):
    return f'{rgb_ansi(*rgb)}{label}{C["reset"]} ({hex_color(rgb)})'

def section(title):
    print(f'\n  {C["bold"]}{C["cyan"]}{title}{C["reset"]}')
    print(f'  {"-" * 60}')
def step(msg):
    print(f'  {C["green"]}>>>{C["reset"]} {msg}')
def info(label, value):
    print(f'    {C["dim"]}{label}:{C["reset"]} {value}')
def ok(msg):
    print(f'  {C["green"]}[OK]{C["reset"]} {msg}')
def warn(msg):
    print(f'  {C["yellow"]}[!]{C["reset"]} {msg}')
def header(text):
    w = 62
    print(f'\n  {C["bg_blue"]}{C["bold"]}{C["white"]} {" " * (w - 2)}{C["reset"]}')
    print(f'  {C["bg_blue"]}{C["bold"]}{C["white"]}  {text:<{w - 4}}{C["reset"]}')
    print(f'  {C["bg_blue"]}{C["bold"]}{C["white"]} {" " * (w - 2)}{C["reset"]}\n')


# ── Drawing helpers ────────────────────────────────────────────────────

def draw_sampled_pixels(img, samples):
    vis = img.copy().convert('RGB')
    draw = ImageDraw.Draw(vis)
    for i, (y, x, color) in enumerate(samples):
        r = 8
        draw.ellipse([x - r, y - r, x + r, y + r], outline=(255, 255, 255), width=2)
        draw.ellipse([x - r + 2, y - r + 2, x + r - 2, y + r - 2], fill=tuple(color))
        draw.text((x + r + 4, y - 4), str(i + 1), fill=(255, 255, 255))
    return vis

def draw_row_scan(img, n_bg, threshold, bg_color):
    vis = img.copy().convert('RGB')
    h = vis.height
    bar_w = max(4, vis.width // 40)
    max_n = max(max(n_bg), 1)
    pix = vis.load()
    for y in range(min(h, len(n_bg))):
        ratio = min(n_bg[y] / max_n, 1.0)
        r = int(ratio * 255)
        g = int((1 - ratio) * 200)
        overlay = (r, g, 50, 120) if n_bg[y] >= threshold else (60, 60, 60, 40)
        for x in range(bar_w):
            pr = int(overlay[3] / 255 * overlay[0] + (1 - overlay[3] / 255) * pix[x, y][0])
            pg = int(overlay[3] / 255 * overlay[1] + (1 - overlay[3] / 255) * pix[x, y][1])
            pb = int(overlay[3] / 255 * overlay[2] + (1 - overlay[3] / 255) * pix[x, y][2])
            pix[x, y] = (pr, pg, pb)
    draw = ImageDraw.Draw(vis)
    draw.text((bar_w + 4, 4), f'Row scan — green = content, gray = bg  (>={threshold} non-bg px)', fill=(255, 255, 255))
    return vis

def draw_raw_blocks(img, blocks):
    vis = img.copy().convert('RGB')
    draw = ImageDraw.Draw(vis)
    colors = [(255, 100, 100), (100, 255, 100), (100, 100, 255),
              (255, 255, 100), (255, 100, 255), (100, 255, 255)]
    for i, (s, e) in enumerate(blocks):
        c = colors[i % len(colors)]
        draw.rectangle([0, s, vis.width - 1, e], outline=c, width=2)
        draw.text((4, s + 2), f'block {i}', fill=c)
    return vis

def draw_x_bounds(img, block_info):
    vis = img.copy().convert('RGB')
    draw = ImageDraw.Draw(vis)
    for b in block_info:
        draw.line([b['xl'], b['y0'], b['xl'], b['y1']], fill=(0, 255, 255), width=2)
        draw.line([b['xr'], b['y0'], b['xr'], b['y1']], fill=(0, 255, 255), width=2)
        draw.text((b['xl'] + 2, b['y0'] + 2), f'x={b["xl"]}', fill=(0, 255, 255))
        draw.text((b['xr'] - 40, b['y0'] + 2), f'x={b["xr"]}', fill=(0, 255, 255))
    return vis

def draw_merged_regions(img, regions):
    vis = img.copy().convert('RGB')
    draw = ImageDraw.Draw(vis)
    colors = [(255, 100, 100), (100, 255, 100), (100, 100, 255),
              (255, 255, 100), (255, 100, 255), (100, 255, 255)]
    for i, r in enumerate(regions):
        c = colors[i % len(colors)]
        draw.rectangle([r.x_left, r.y_top, r.x_right, r.y_bottom], outline=c, width=3)
        tags = []
        if r.has_reactions: tags.append('reactions')
        if r.has_image: tags.append('image')
        tag_str = f'  [{", ".join(tags)}]' if tags else ''
        draw.text((r.x_left + 4, r.y_top + 4), f'msg {i}{tag_str}', fill=c)
    return vis

def draw_row_density_ascii(n_bg, h, threshold=3, max_rows=40):
    bar_w, lines = 40, []
    step_sz = max(1, h // max_rows)
    max_n = max(max(n_bg), 1)
    for y in range(0, min(h, len(n_bg)), step_sz):
        ratio = n_bg[y] / max_n
        filled = int(ratio * bar_w)
        bar = '#' * filled + '.' * (bar_w - filled)
        marker = 'C' if n_bg[y] >= threshold else ' '
        lines.append(f'  {y:>5} |{bar}| {marker} {n_bg[y]:>4} px')
    return '\n'.join(lines[-max_rows:])


# ── Discord fetch ──────────────────────────────────────────────────────

async def fetch_and_render(message_id: int, channel_id: int = None) -> str:
    load_dotenv()
    TOKEN = os.getenv('DISCORD_BOT_TOKEN')
    if not TOKEN:
        print(f'  {C["red"]}[X]{C["reset"]} No DISCORD_BOT_TOKEN found in .env')
        sys.exit(1)

    import httpx
    headers = {'Authorization': f'Bot {TOKEN}', 'Content-Type': 'application/json'}
    base = 'https://discord.com/api/v10'

    async with httpx.AsyncClient(headers=headers) as client:
        # if no channel_id, search guilds for the message
        if not channel_id:
            step('Searching for message across accessible channels...')
            resp = await client.get(f'{base}/users/@me/guilds')
            resp.raise_for_status()
            found = None
            for guild in resp.json():
                gid = guild['id']
                channels_resp = await client.get(f'{base}/guilds/{gid}/channels')
                if channels_resp.status_code != 200:
                    continue
                for ch in channels_resp.json():
                    if ch['type'] != 0:  # text channel
                        continue
                    try:
                        mr = await client.get(f'{base}/channels/{ch["id"]}/messages/{message_id}')
                        if mr.status_code == 200:
                            found = (ch['id'], ch['name'], guild.get('name', ''))
                            break
                    except:
                        continue
                if found:
                    break
            if not found:
                fail(f'Message {message_id} not found in any accessible channel')
                return None
            channel_id = int(found[0])
            info('Found in', f'#{found[1]} ({found[2]})')

        # fetch message
        resp = await client.get(f'{base}/channels/{channel_id}/messages/{message_id}')
        if resp.status_code == 404:
            fail(f'Message {message_id} not found in channel {channel_id}')
            return None
        resp.raise_for_status()
        data = resp.json()

        # fetch channel info
        ch_resp = await client.get(f'{base}/channels/{channel_id}')
        ch_name = ch_resp.json().get('name', str(channel_id)) if ch_resp.status_code == 200 else str(channel_id)

        ok(f'Fetched message from #{ch_name}')
        info('Author', f'{data["author"]["username"]} ({data["author"]["id"]})')
        info('Content', (data.get('content', '') or '(no text)')[:80])

        reactions_list = data.get('reactions', [])
        info('Reactions', str(len(reactions_list)))
        info('Attachments', str(len(data.get('attachments', []))))
        info('Embeds', str(len(data.get('embeds', []))))

        reactions = [ReactData(emoji=r['emoji']['name'], count=r['count'], me=r.get('me', False)) for r in reactions_list]
        attachments = [AttachmentData(filename=a['filename'], url=a['url'], width=a.get('width', 0), height=a.get('height', 0)) for a in data.get('attachments', [])]
        embeds = []
        for e in data.get('embeds', []):
            embeds.append(EmbedData(
                title=e.get('title', ''),
                description=e.get('description', ''),
                url=e.get('url', ''),
                color=f'#{e["color"]:06x}' if e.get('color') else '#5865f2',
                image_url=e.get('image', {}).get('url', '') if e.get('image') else '',
                thumbnail_url=e.get('thumbnail', {}).get('url', '') if e.get('thumbnail') else '',
            ))

        # avatar URL
        author = data['author']
        avatar_hash = author.get('avatar')
        aid = author['id']
        if avatar_hash:
            ext = 'gif' if avatar_hash.startswith('a_') else 'png'
            avatar_url = f'https://cdn.discordapp.com/avatars/{aid}/{avatar_hash}.{ext}'
        else:
            discrim = int(author.get('discriminator', '0')) % 5
            avatar_url = f'https://cdn.discordapp.com/embed/avatars/{discrim}.png'

        md = MessageData(
            id=str(data['id']),
            author=author['username'],
            author_id=aid,
            avatar_url=avatar_url,
            content=data.get('content', '') or '',
            timestamp=data.get('timestamp', ''),
            bot=author.get('bot', False),
            edited=data.get('edited_timestamp') is not None,
            reactions=reactions,
            attachments=attachments,
            embeds=embeds,
        )

        step('Rendering with Playwright...')
        renderer = DiscordRenderer()
        out_path = f'_demo_render_{message_id}.png'
        await renderer.render_messages([md], out_path)
        ok(f'Render saved: {out_path}')
        return out_path


# ── Analysis Pipeline ──────────────────────────────────────────────────

def run_analysis(image_path: str, output_dir: str = 'demo_output'):
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)

    img = Image.open(image_path).convert('RGB')
    arr = np.array(img, dtype=np.uint8)
    h, w, _ = arr.shape

    header('FRAMEBOT — Discord Message Analyzer Demo')
    info('Input', f'{image_path}')
    info('Size', f'{w} x {h} pixels')
    info('Output', str(out))
    step('Initializing analyzer...')
    time.sleep(0.3)

    analyzer = ScreenshotAnalyzer(tolerance=12)

    # ── PHASE 1: Background Detection ──
    section('PHASE 1: Background Detection')
    step('Sampling pixels from corners and edges...')
    time.sleep(0.2)

    samples = []
    for label, y, x in [('Top-left', 5, 5), ('Top-right', 5, w - 5),
                         ('Bottom-left', h - 5, 5), ('Bottom-right', h - 5, w - 5)]:
        color = tuple(arr[y, x, :3])
        samples.append((y, x, color))
        is_bg = '*' if _match_color(color, BG, 20) else 'o'
        info(f'{label:20}', f'{fmt_color(color, is_bg)}')

    for y in range(h // 4, 3 * h // 4, h // 8):
        color = tuple(arr[y, 5, :3])
        samples.append((y, 5, color))
        is_bg = '*' if _match_color(color, BG, 20) else 'o'
        info(f'Left edge (y={y:>4})', f'{fmt_color(color, is_bg)}')

    time.sleep(0.3)
    detected_bg = analyzer._detect_background(arr)
    ok(f'Detected background: {fmt_color(detected_bg)}')
    time.sleep(0.2)

    for name, col in [('Dark Theme BG', BG), ('Channel BG', CHANNEL_BG), ('Embed BG', EMBED_BG)]:
        if _match_color(detected_bg, col, 15):
            info('  -> Match', f'{name} ({hex_color(col)})')

    bg_vis = draw_sampled_pixels(img, samples)
    bg_vis.save(out / '01_background_detection.png', 'PNG')
    info('Saved', f'01_background_detection.png')

    brightness = 0.299 * detected_bg[0] + 0.587 * detected_bg[1] + 0.114 * detected_bg[2]
    theme = 'Dark' if brightness < 128 else 'Light'
    ok(f'Theme: {C["bold"]}{theme}{C["reset"]}  (brightness={brightness:.0f}/255)')
    step('Using Discord Dark Mode color palette' if theme == 'Dark' else 'Using Light Mode palette')
    time.sleep(0.3)

    # ── PHASE 2: Row Content Analysis ──
    section('PHASE 2: Per-Row Content Analysis')
    step('Counting non-background pixels in each row...')
    step(f'Content = rows with >= {C["bold"]}3{C["reset"]} non-bg pixels')
    time.sleep(0.2)

    diff = np.abs(arr.astype(np.int16) - np.array(detected_bg, dtype=np.int16))
    n_bg = np.sum(diff.max(axis=2) > 12, axis=1)

    info('Rows scanned', str(h))
    info('Content rows', f'{np.sum(n_bg >= 3)} / {h} ({100 * np.sum(n_bg >= 3) / max(h, 1):.1f}%)')
    info('Max non-bg/row', f'{max(n_bg)} px')
    time.sleep(0.2)

    print()
    step('Row density map:')
    print(f'  {"Row":>5}  Content Density Map {"":>30}  n_bg')
    print(f'  {"-" * 5}--+{"-" * 40}--+-------')
    print(draw_row_density_ascii(n_bg, h))
    print()
    time.sleep(0.3)

    row_vis = draw_row_scan(img, n_bg, 3, detected_bg)
    row_vis.save(out / '02_row_scan.png', 'PNG')
    info('Saved', '02_row_scan.png')
    time.sleep(0.2)

    # ── PHASE 3: Raw Block Detection ──
    section('PHASE 3: Raw Block Detection')
    step('Bridging gaps with 5px uniform filter...')
    time.sleep(0.2)

    from scipy.ndimage import uniform_filter1d
    raw_content = (n_bg >= 3).astype(float)
    is_content = uniform_filter1d(raw_content, size=5, mode='constant') > 0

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

    raw_blocks = [(s, e) for s, e in raw_blocks if e - s >= 8]

    if raw_blocks:
        ok(f'Detected {C["bold"]}{len(raw_blocks)}{C["reset"]} raw blocks')
        for i, (s, e) in enumerate(raw_blocks[:10]):
            info(f'  Block {i}', f'y={s:>4} -> {e:>4}  ({e - s:>4}px tall)')
        if len(raw_blocks) > 10:
            info('  ...', f'({len(raw_blocks) - 10} more)')
    else:
        warn('No content blocks found')
    time.sleep(0.3)

    raw_vis = draw_raw_blocks(img, raw_blocks)
    raw_vis.save(out / '03_raw_blocks.png', 'PNG')
    info('Saved', '03_raw_blocks.png')
    time.sleep(0.2)

    # ── PHASE 4: X-Bounds Detection ──
    section('PHASE 4: Horizontal Boundary Detection')
    step('Finding leftmost/rightmost content columns in each block...')
    time.sleep(0.2)

    block_info = []
    for s, e in raw_blocks:
        xl, xr = analyzer._find_x_bounds(arr[s:e, :, :], detected_bg)
        if xr - xl > 20:
            block_info.append({'y0': s, 'y1': e, 'xl': xl, 'xr': xr})

    if block_info:
        ok(f'H-bounds for {len(block_info)} blocks')
        for i, b in enumerate(block_info[:8]):
            info(f'  Block {i}', f'x={b["xl"]:>3}->{b["xr"]:>3}  ({b["xr"] - b["xl"]}w x {b["y1"] - b["y0"]}h)')
    time.sleep(0.3)

    xb_vis = draw_x_bounds(img, block_info)
    xb_vis.save(out / '04_x_bounds.png', 'PNG')
    info('Saved', '04_x_bounds.png')
    time.sleep(0.2)

    # ── PHASE 5: Block Merging ──
    section('PHASE 5: Block Merging')
    step('Merging blocks that overlap in x-range and are close vertically...')
    time.sleep(0.2)

    info('Merge rule', 'gap < 55px AND x-overlap > 20px => merge')
    info('Blocks before', str(len(block_info)))

    merged = [block_info[0]] if block_info else []
    for b in block_info[1:]:
        prev = merged[-1]
        x_overlap = min(prev['xr'], b['xr']) - max(prev['xl'], b['xl'])
        gap = b['y0'] - prev['y1']
        m = gap < 55 and x_overlap > 20
        print(f'  {C["dim"]}  y={prev["y1"]:>4}->{b["y0"]:>4}  gap={gap:>2}px  x_overlap={x_overlap:>3}px  {"-> MERGED" if m else "-> SEPARATE"}{C["reset"]}')
        if m:
            merged[-1] = {'y0': prev['y0'], 'y1': max(prev['y1'], b['y1']),
                          'xl': min(prev['xl'], b['xl']), 'xr': max(prev['xr'], b['xr'])}
        else:
            merged.append(b)

    info('Blocks after', f'{len(merged)} ({len(block_info) - len(merged)} merged)')
    time.sleep(0.3)

    # ── PHASE 6: Feature Detection ──
    section('PHASE 6: Reaction & Image Detection')
    step('Scanning for reaction borders (blurple) and images (high color variance)...')
    time.sleep(0.2)

    regions = []
    for b in merged:
        r = analyzer._analyze_block(arr, b['y0'], b['y1'], detected_bg)
        if r:
            regions.append(r)

    for i, r in enumerate(regions):
        feats = []
        feats.append(f'{C["green"]}reactions{C["reset"]}' if r.has_reactions else f'{C["dim"]}no reactions{C["reset"]}')
        feats.append(f'{C["cyan"]}image{C["reset"]}' if r.has_image else f'{C["dim"]}no image{C["reset"]}')
        info(f'  Region {i}', f'y={r.y_top}->{r.y_bottom}  x={r.x_left}->{r.x_right}  |  {", ".join(feats)}')
    time.sleep(0.3)

    # ── PHASE 7: Vertical Refinement ──
    section('PHASE 7: Vertical Refinement')
    step('Trimming pure-background rows from top and bottom...')
    time.sleep(0.2)

    for r in regions:
        yt, yb = analyzer._refine_vertical(arr, r.y_top, r.y_bottom, r.x_left, r.x_right, detected_bg)
        info('  Trimmed', f'top={yt - r.y_top}px  bottom={r.y_bottom - yb}px')
        r.y_top, r.y_bottom = yt, yb
    time.sleep(0.3)

    # ── PHASE 8: Final Crops ──
    section('PHASE 8: Final Crops')
    step(f'Padding: {C["bold"]}24px{C["reset"]} around each region')
    time.sleep(0.2)

    ok(f'{C["bold"]}{len(regions)}{C["reset"]} message{"s" if len(regions) != 1 else ""} detected')
    for i, r in enumerate(regions):
        cropped = crop_region(img, r, padding=24, bg_color=detected_bg)
        label = 'react_img' if r.has_reactions and r.has_image else 'react' if r.has_reactions else 'img' if r.has_image else 'msg'
        p = out / f'crop_{i:03d}_{label}.png'
        cropped.save(p, 'PNG')
        ok(f'  {p.name}  ({cropped.width} x {cropped.height})')
    time.sleep(0.3)

    final_vis = draw_merged_regions(img, regions)
    final_vis.save(out / '05_final_regions.png', 'PNG')
    info('Saved', '05_final_regions.png')

    # ── SUMMARY ──
    print(f'\n  {"=" * 60}')
    print(f'  {C["bold"]}{C["green"]}  ANALYSIS COMPLETE{C["reset"]}')
    print(f'  {"=" * 60}')
    info('Image', f'{w}x{h}')
    info('Theme', theme)
    info('Background', hex_color(detected_bg))
    info('Messages', str(len(regions)))
    info('Output', str(out))
    print(f'\n  {C["dim"]}Generated files:{C["reset"]}')
    for f in sorted(out.glob('*.png')):
        print(f'    {C["dim"]}--{C["reset"]} {f.name}  ({f.stat().st_size / 1024:.1f} KB)')
    print()


# ── Entry Point ────────────────────────────────────────────────────────

if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(
        description='framebot Demo – Discord message screenshot analyzer',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('input', nargs='?', default=None, help='Message ID (number) or image file path')
    parser.add_argument('channel', nargs='?', default=None, help='Channel ID (optional, for message mode)')
    parser.add_argument('--output-dir', '-o', default='demo_output')
    args = parser.parse_args()

    inp = args.input
    if not inp:
        print(f'\n  {C["bold"]}FRAMEBOT DEMO{C["reset"]}')
        print(f'  {"-" * 40}')
        inp = input(f'  {C["green"]}>>>{C["reset"]} Enter message ID (or drag an image here): ').strip().strip('"').strip("'")

    if not inp:
        print(f'  {C["red"]}[X]{C["reset"]} Nothing entered.')
        input(f'\n  Press Enter to exit...')
        sys.exit(1)

    # determine mode: message ID (all digits) or file path
    if inp.isdigit():
        # ── Discord message mode ──
        msg_id = int(inp)
        chan_id = int(args.channel) if args.channel and args.channel.isdigit() else None

        print(f'\n  {C["bold"]}Connecting to Discord...{C["reset"]}')
        image_path = asyncio.run(fetch_and_render(msg_id, chan_id))
        if not image_path or not Path(image_path).exists():
            fail('Render failed – aborting')
            input(f'\n  Press Enter to exit...')
            sys.exit(1)
        print(f'\n  {C["bold"]}Render complete. Running analysis...{C["reset"]}\n')
        time.sleep(0.5)
        run_analysis(image_path, args.output_dir)
        try:
            os.remove(image_path)
        except:
            pass

    else:
        # ── Local image mode ──
        if not Path(inp).exists():
            print(f'{C["red"]}[X]{C["reset"]} File not found: {inp}')
            input(f'\n  Press Enter to exit...')
            sys.exit(1)
        run_analysis(inp, args.output_dir)

    input(f'\n  Press Enter to exit...')
