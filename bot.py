"""discord-frame-bot — Discord Message Screenshot Bot

Commands:
  fb!frame [channel_id] [count=5] — Fetch messages and render perfect screenshot
  fb!crop <attachment> — Analyze an uploaded screenshot and crop messages
  fb!analyze <attachment> — Analyze screenshot and report message regions
"""

import os
import io
import json
import asyncio
from pathlib import Path

import discord
from discord.ext import commands
from dotenv import load_dotenv

from framebot import (
    ScreenshotAnalyzer, crop_region, crop_all_regions,
    BG, TEXT, MUTED, BLURPLE,
)
from renderer import (
    DiscordRenderer, MessageData, ReactData, AttachmentData, EmbedData,
)

load_dotenv()
TOKEN = os.getenv('DISCORD_BOT_TOKEN')

intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix='fb!', intents=intents)

renderer = DiscordRenderer()
analyzer = ScreenshotAnalyzer()


# ── Events ─────────────────────────────────────────────────────────────

@bot.event
async def on_ready():
    print(f'framebot ready — logged in as {bot.user}')
    print(f'framebot analyzer loaded — tolerance={analyzer.tol}')


# ── Commands ───────────────────────────────────────────────────────────

@bot.command(name='frame')
async def frame_messages(ctx, channel_id: str = None, count: int = 5):
    """Render Discord messages as a perfectly cropped screenshot.
    
    Usage: fb!frame [channel_id] [count]
    If no channel_id given, uses current channel.
    """
    async with ctx.typing():
        # resolve channel
        channel = ctx.channel
        if channel_id:
            try:
                cid = int(channel_id)
                chan = bot.get_channel(cid) or await bot.fetch_channel(cid)
                if chan:
                    channel = chan
                else:
                    return await ctx.send(f'❌ Could not find channel `{channel_id}`')
            except ValueError:
                return await ctx.send(f'❌ Invalid channel ID: `{channel_id}`')

        if not isinstance(channel, discord.TextChannel):
            return await ctx.send('❌ Must be a text channel')

        # clamp count
        count = max(1, min(count, 50))

        # fetch messages
        try:
            msgs = []
            async for m in channel.history(limit=count):
                msgs.append(m)
            msgs.reverse()  # oldest first
        except discord.Forbidden:
            return await ctx.send('❌ No permission to read message history')
        except Exception as e:
            return await ctx.send(f'❌ Error fetching messages: {e}')

        if not msgs:
            return await ctx.send('❌ No messages found')

        # convert to MessageData
        message_data = []
        for m in msgs:
            reactions = []
            for r in m.reactions:
                reactions.append(ReactData(
                    emoji=str(r.emoji),
                    count=r.count,
                    me=r.me,
                ))

            attachments = []
            for a in m.attachments:
                attachments.append(AttachmentData(
                    filename=a.filename,
                    url=a.url,
                    width=a.width or 0,
                    height=a.height or 0,
                ))

            embeds = []
            for e in m.embeds:
                embeds.append(EmbedData(
                    title=e.title or '',
                    description=e.description or '',
                    url=e.url or '',
                    color=f'#{e.color:06x}' if e.color else '#5865f2',
                    image_url=e.image.url if e.image and e.image.url else '',
                    thumbnail_url=e.thumbnail.url if e.thumbnail and e.thumbnail.url else '',
                ))

            message_data.append(MessageData(
                id=str(m.id),
                author=m.author.display_name,
                author_id=str(m.author.id),
                avatar_url=m.author.display_avatar.url,
                content=m.content or '',
                timestamp=m.created_at.isoformat(),
                bot=m.author.bot,
                edited=m.edited_at is not None,
                reactions=reactions,
                attachments=attachments,
                embeds=embeds,
            ))

        # render
        out_dir = Path('rendered') / str(ctx.message.id)
        out_dir.mkdir(parents=True, exist_ok=True)

        try:
            raw_path = out_dir / 'raw.png'
            await renderer.render_messages(message_data, raw_path)

            # run through framebot for perfect cropping
            from PIL import Image
            img = Image.open(raw_path).convert('RGB')
            result = analyzer.analyze(raw_path)

            cropped_paths = []
            for i, region in enumerate(result.regions):
                crop = crop_region(img, region, bg_color=result.detected_bg)
                label = 'msg'
                if region.has_image:
                    label = 'img'
                if region.has_reactions:
                    label = 'react'
                if region.has_image and region.has_reactions:
                    label = 'react_img'
                out_path = out_dir / f'{label}_{i:03d}.png'
                crop.save(out_path, 'PNG')
                cropped_paths.append(out_path)

            if not cropped_paths:
                return await ctx.send('❌ No message regions detected in render')

            files = []
            if raw_path.exists():
                files.append(discord.File(raw_path, filename='render.png'))

            for cp in cropped_paths[:5]:
                files.append(discord.File(cp, filename=cp.name))

            await ctx.send(
                f'✅ Rendered **{len(message_data)}** messages, '
                f'detected **{len(result.regions)}** regions '
                f'(theme: {result.theme})',
                files=files,
            )

        except Exception as e:
            await ctx.send(f'❌ Render error: {e}')
            import traceback
            traceback.print_exc()


@bot.command(name='crop')
async def crop_screenshot(ctx, message_id: str = None, channel_id: str = None):
    """Screenshot a specific Discord message by ID, then perfectly crop it.
    
    Usage: fb!crop <message_id> [channel_id]
    If no channel_id given, searches the current channel.
    """
    if not message_id:
        return await ctx.send('❌ Usage: `fb!crop <message_id>` — provide a Discord message ID to screenshot and crop')

    async with ctx.typing():
        # resolve channel
        channel = ctx.channel
        if channel_id:
            try:
                cid = int(channel_id)
                chan = bot.get_channel(cid) or await bot.fetch_channel(cid)
                if chan:
                    channel = chan
                else:
                    return await ctx.send(f'❌ Could not find channel `{channel_id}`')
            except ValueError:
                return await ctx.send(f'❌ Invalid channel ID: `{channel_id}`')

        # fetch the message
        try:
            mid = int(message_id)
            msg = await channel.fetch_message(mid)
        except ValueError:
            return await ctx.send(f'❌ Invalid message ID: `{message_id}`')
        except discord.NotFound:
            return await ctx.send(f'❌ Message `{message_id}` not found in <#{channel.id}>')
        except discord.Forbidden:
            return await ctx.send('❌ No permission to read that channel')
        except Exception as e:
            return await ctx.send(f'❌ Error fetching message: {e}')

        # convert to MessageData (single message)
        reactions = [
            ReactData(emoji=str(r.emoji), count=r.count, me=r.me)
            for r in msg.reactions
        ]
        attachments = [
            AttachmentData(filename=a.filename, url=a.url, width=a.width or 0, height=a.height or 0)
            for a in msg.attachments
        ]
        embeds = [
            EmbedData(
                title=e.title or '',
                description=e.description or '',
                url=e.url or '',
                color=f'#{e.color:06x}' if e.color else '#5865f2',
                image_url=e.image.url if e.image and e.image.url else '',
                thumbnail_url=e.thumbnail.url if e.thumbnail and e.thumbnail.url else '',
            )
            for e in msg.embeds
        ]

        message_data = MessageData(
            id=str(msg.id),
            author=msg.author.display_name,
            author_id=str(msg.author.id),
            avatar_url=msg.author.display_avatar.url,
            content=msg.content or '',
            timestamp=msg.created_at.isoformat(),
            bot=msg.author.bot,
            edited=msg.edited_at is not None,
            reactions=reactions,
            attachments=attachments,
            embeds=embeds,
        )

        # render and crop
        out_dir = Path('cropped') / str(ctx.message.id)
        out_dir.mkdir(parents=True, exist_ok=True)

        try:
            raw_path = out_dir / 'raw.png'
            await renderer.render_messages([message_data], raw_path)

            from PIL import Image
            img = Image.open(raw_path).convert('RGB')
            result = analyzer.analyze(raw_path)

            if not result.regions:
                files = [discord.File(raw_path, filename=f'{message_id}.png')]
                return await ctx.send('⚠️ Render succeeded but no message regions detected — sending raw render', files=files)

            cropped_paths = []
            for i, region in enumerate(result.regions):
                crop = crop_region(img, region, bg_color=result.detected_bg)
                out_path = out_dir / f'cropped_{i:03d}.png'
                crop.save(out_path, 'PNG')
                cropped_paths.append(out_path)

            files = [discord.File(cropped_paths[0], filename=f'{message_id}_cropped.png')]
            await ctx.send(
                f'✅ Cropped message `{message_id}` from <#{channel.id}>',
                files=files,
            )

        except Exception as e:
            await ctx.send(f'❌ Render/crop error: {e}')
            import traceback
            traceback.print_exc()


@bot.command(name='analyze')
async def analyze_screenshot(ctx):
    """Analyze a Discord screenshot and report detected message regions.
    
    Usage: fb!analyze (with a screenshot attached)
    """
    async with ctx.typing():
        if not ctx.message.attachments:
            return await ctx.send('❌ Attach a screenshot to analyze!')

        att = ctx.message.attachments[0]
        if not att.filename.lower().endswith(('.png', '.jpg', '.jpeg', '.webp')):
            return await ctx.send('❌ Attach a PNG/JPG/WebP screenshot')

        img_bytes = await att.read()
        img = io.BytesIO(img_bytes)

        try:
            result = analyzer.analyze(img)

            lines = [
                f'**📐 Analysis Report**',
                f'Size: {result.image_size[0]}×{result.image_size[1]}',
                f'Theme: `{result.theme}`',
                f'Detected BG: `#{result.detected_bg[0]:02x}{result.detected_bg[1]:02x}{result.detected_bg[2]:02x}`',
                f'Messages found: **{len(result.regions)}**',
                '',
            ]

            for i, r in enumerate(result.regions):
                tags = []
                if r.has_image:
                    tags.append('🖼️ image')
                if r.has_reactions:
                    tags.append('💬 reactions')
                tags_str = f' ({", ".join(tags)})' if tags else ''
                lines.append(
                    f'`[{i:03d}]` y={r.y_top}-{r.y_bottom} '
                    f'x={r.x_left}-{r.x_right} '
                    f'({r.x_right - r.x_left}×{r.y_bottom - r.y_top}){tags_str}'
                )

            await ctx.send('\n'.join(lines))

        except Exception as e:
            await ctx.send(f'❌ Analysis error: {e}')
            import traceback
            traceback.print_exc()


# ── Run ────────────────────────────────────────────────────────────────

if __name__ == '__main__':
    if not TOKEN or TOKEN == '':
        print('❌ No DISCORD_BOT_TOKEN found in .env')
    else:
        bot.run(TOKEN)
