#!/usr/bin/env python3
"""framebot CLI — Discord Message Screenshot Analyzer & Renderer

Usage:
  python run.py analyze <image>                  # Analyze and crop a screenshot
  python run.py render [--channel <id>] [--count N]  # Render messages via bot
  python run.py bot                               # Start the Discord bot
"""

import sys
import asyncio
import json
from pathlib import Path

try:
    from framebot import analyze_screenshot, crop_all_regions
    from renderer import DiscordRenderer, MessageData, ReactData, AttachmentData, EmbedData, render_sync
except ImportError:
    from discord_frame_bot.framebot import analyze_screenshot, crop_all_regions
    from discord_frame_bot.renderer import DiscordRenderer, MessageData, ReactData, AttachmentData, EmbedData, render_sync


def cmd_analyze(args):
    if len(args) < 1:
        print('Usage: python run.py analyze <image_path>')
        return 1
    img_path = args[0]
    if not Path(img_path).exists():
        print(f'File not found: {img_path}')
        return 1
    out_dir = Path('cropped') / Path(img_path).stem
    result = crop_all_regions(img_path, output_dir=out_dir, padding=16)
    print(f'Analyzed: {img_path}')
    print(f'  Theme: {result.theme}')
    print(f'  Background: #{result.detected_bg[0]:02x}{result.detected_bg[1]:02x}{result.detected_bg[2]:02x}')
    print(f'  Messages found: {len(result.regions)}')
    print(f'  Crops saved to: {out_dir}')
    for i, r in enumerate(result.regions):
        flags = []
        if r.has_image: flags.append('IMG')
        if r.has_reactions: flags.append('REACT')
        fstr = f' [{", ".join(flags)}]' if flags else ''
        print(f'    [{i}] {r.y_bottom-r.y_top}x{r.x_right-r.x_left}px @ ({r.x_left},{r.y_top}){fstr}')
    return 0


def cmd_render(args):
    print('Render command requires the Discord bot to fetch messages.')
    print('Use: python bot.py')
    print('Then: !frame [channel_id] [count]')
    return 0


def cmd_bot(args):
    from bot import bot, TOKEN
    if not TOKEN:
        print('❌ No DISCORD_BOT_TOKEN in .env')
        return 1
    print('Starting framebot Discord bot...')
    bot.run(TOKEN)
    return 0


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1

    cmd = sys.argv[1]
    args = sys.argv[2:]

    cmds = {
        'analyze': cmd_analyze,
        'render': cmd_render,
        'bot': cmd_bot,
    }

    if cmd not in cmds:
        print(f'Unknown command: {cmd}')
        print(__doc__)
        return 1

    return cmds[cmd](args)


if __name__ == '__main__':
    sys.exit(main())
