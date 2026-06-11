# framebot

**Pixel-perfect Discord message screenshot tool** — renders messages through Playwright with Discord's exact CSS, then uses a computer-vision analyzer to detect message boundaries and crop with perfect even padding.

## Features

- **`fb!crop <message_id>`** — Fetches a message by ID, renders it in Discord's UI, and auto-crops each message perfectly
- **`fb!frame <channel_id> [count]`** — Batch-processes recent channel messages into individual cropped images
- **`fb!analyze <attachment>`** — Analyzes a Discord screenshot and reports detected message boundaries
- **`demo.py`** — Standalone terminal visualizer that steps through the entire pixel-analysis pipeline

## How It Works

### Two-Stage Pipeline

**Stage 1 — Renderer** (`renderer.py`)
Uses Playwright to build a pixel-perfect Discord UI in headless Chromium. Every CSS value (fonts, colors, spacing, reactions, embeds, attachments, buttons) is hand-tuned to match Discord's actual client. Output is a 2x Retina-quality screenshot.

**Stage 2 — Analyzer** (`framebot.py`)
A computer vision engine that processes the render pixel-by-pixel:

| Phase | Description |
|-------|-------------|
| Background Detection | Samples corners/edges to identify the dominant background color |
| Row Content Scan | Counts non-background pixels per row to find content regions |
| Block Detection | Groups adjacent content rows into raw blocks |
| Horizontal Bounds | Finds leftmost/rightmost content columns in each block |
| Block Merging | Merges adjacent blocks sharing x-overlap (gap < 55px, overlap > 20px) |
| Feature Detection | Detects reactions via blurple `#5865f2` borders and images via color variance |
| Vertical Refinement | Trims pure-background rows from top/bottom of each region |
| Final Crop | Applies even padding and saves each message |

## Commands

### Discord Bot

| Command | Usage |
|---------|-------|
| `fb!crop <message_id> [channel_id]` | Screenshot and crop a specific message |
| `fb!frame [channel_id] [count]` | Render recent channel messages with cropping |
| `fb!analyze` | Analyze an attached screenshot and show detected regions |

### Terminal Demo

```
python demo.py <message_id> [channel_id]
python demo.py screenshot.png
```

The demo mode walks through every analysis phase with live terminal output and saves overlay visualizations to `demo_output/`.

## Setup

```bash
git clone https://github.com/TN81stealerpigon/framebot
cd framebot
pip install -r requirements.txt
playwright install chromium
```

Create `.env`:
```
DISCORD_BOT_TOKEN=your_token_here
```

Run the bot:
```bash
python bot.py
```

Run the terminal demo:
```bash
python demo.py
```

## Requirements

- Python 3.10+
- Chromium (installed via `playwright install chromium`)
- Discord Bot Token with `message_content` intent enabled
