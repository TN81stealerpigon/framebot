"""renderer — Pixel-perfect Discord message screenshot renderer.

Uses Playwright to render messages in Discord's exact UI style,
then optionally runs the framebot analyzer for perfect cropping.
"""

import json
import asyncio
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional
from datetime import datetime

from playwright.async_api import async_playwright

from framebot import (
    ScreenshotAnalyzer, crop_region, AnalysisResult, MessageRegion,
    BG, TEXT, MUTED, BLURPLE,
    AVATAR_WIDTH, AVATAR_PADDING, CONTENT_GAP,
    MSG_PAD_TOP, MSG_PAD_BOTTOM, LEFT_MARGIN, RIGHT_MARGIN,
)


@dataclass
class ReactData:
    emoji: str
    count: int
    burst: bool = False
    me: bool = False


@dataclass
class AttachmentData:
    filename: str
    url: str
    width: int = 0
    height: int = 0


@dataclass
class EmbedData:
    title: str = ''
    description: str = ''
    url: str = ''
    color: str = '#5865f2'
    image_url: str = ''
    thumbnail_url: str = ''


@dataclass
class MessageData:
    id: str
    author: str
    author_id: str
    content: str
    timestamp: str  # ISO format
    avatar_url: str = ''
    bot: bool = False
    edited: bool = False
    pinned: bool = False
    reactions: list[ReactData] = field(default_factory=list)
    attachments: list[AttachmentData] = field(default_factory=list)
    embeds: list[EmbedData] = field(default_factory=list)
    reply_to: Optional[str] = None
    reply_author: str = ''
    components: list[dict] = field(default_factory=list)


DISCORD_CSS = """
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');

* { margin: 0; padding: 0; box-sizing: border-box; }

body {
    background: #313338;
    font-family: 'Inter', 'Whitney', 'Helvetica Neue', 'Helvetica', 'Arial', sans-serif;
    font-size: 16px;
    line-height: 1.4;
    color: #dbdee1;
    padding: 8px 0;
    -webkit-font-smoothing: antialiased;
}

.scroll-container {
    padding-left: 16px;
    padding-right: 8px;
}

.message {
    display: flex;
    gap: 16px;
    padding: 2px 0;
    margin-bottom: 48px;
    position: relative;
}

.message.has-reply {
    margin-top: 0px;
}

.avatar-column {
    width: 40px;
    flex-shrink: 0;
    display: flex;
    justify-content: center;
    padding-top: 2px;
}

.avatar {
    width: 36px;
    height: 36px;
    border-radius: 50%;
    background: #5865f2;
    display: flex;
    align-items: center;
    justify-content: center;
    color: white;
    font-weight: 600;
    font-size: 16px;
    overflow: hidden;
    flex-shrink: 0;
}

.avatar img {
    width: 100%;
    height: 100%;
    object-fit: cover;
}

.avatar.avatar-reply {
    width: 18px;
    height: 18px;
    font-size: 9px;
}

.avatar-placeholder {
    width: 40px;
    flex-shrink: 0;
}

.content-column {
    flex: 1;
    min-width: 0;
    padding-top: 2px;
}

.header {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 2px;
}

.username {
    font-size: 16px;
    font-weight: 500;
    color: #dbdee1;
    cursor: pointer;
}

.username:hover {
    text-decoration: underline;
}

.bot-tag {
    background: #5865f2;
    color: white;
    font-size: 10px;
    font-weight: 600;
    padding: 1px 4px;
    border-radius: 3px;
    text-transform: uppercase;
    letter-spacing: 0.5px;
    line-height: 14px;
}

.timestamp {
    font-size: 12px;
    color: #949ba4;
    font-weight: 400;
}

.message-content {
    font-size: 16px;
    line-height: 1.45;
    word-wrap: break-word;
    white-space: pre-wrap;
    color: #dbdee1;
    unicode-bidi: plaintext;
}

.message-content a {
    color: #00a8fc;
    text-decoration: none;
}

.message-content a:hover {
    text-decoration: underline;
}

.message-content code {
    background: #2b2d31;
    border-radius: 4px;
    padding: 1px 4px;
    font-family: 'Consolas', 'Courier New', monospace;
    font-size: 14px;
}

.message-content pre code {
    display: block;
    padding: 8px 12px;
    border: 1px solid #404249;
    border-radius: 8px;
}

.message-content blockquote {
    border-left: 4px solid #5865f2;
    padding-left: 8px;
    margin: 4px 0;
}

.mention {
    background: #5865f2;
    color: white;
    border-radius: 3px;
    padding: 0 2px;
    font-weight: 500;
}

/* Reply */
.reply-context {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 2px;
    padding-left: 0;
    height: 18px;
}

.reply-connector {
    width: 40px;
    height: 18px;
    border-left: 2px solid #3f4147;
    border-bottom: 2px solid #3f4147;
    border-radius: 0 0 0 8px;
    flex-shrink: 0;
    margin-left: 0px;
    margin-top: -2px;
}

.reply-text {
    font-size: 14px;
    color: #949ba4;
    font-weight: 400;
}

.reply-text strong {
    color: #dbdee1;
    font-weight: 500;
}

/* Reactions */
.reactions {
    display: flex;
    gap: 4px;
    margin-top: 4px;
    flex-wrap: wrap;
}

.reaction {
    display: flex;
    align-items: center;
    gap: 4px;
    background: #2b2d31;
    border: 1px solid #3f4147;
    border-radius: 8px;
    padding: 1px 6px;
    font-size: 16px;
    line-height: 22px;
    cursor: pointer;
}

.reaction:hover {
    border-color: #5865f2;
}

.reaction.active {
    background: #2b2d31;
    border-color: #5865f2;
}

.reaction .count {
    font-size: 14px;
    font-weight: 500;
    color: #949ba4;
}

.reaction.active .count {
    color: #5865f2;
}

.reaction.burst .emoji {
    animation: none;
}

.reaction.burst {
    border-color: #f0b232;
}

/* Embeds */
.embed {
    display: flex;
    margin-top: 4px;
    max-width: 600px;
    border-radius: 8px;
    overflow: hidden;
    background: #2f3136;
}

.embed-color {
    width: 4px;
    flex-shrink: 0;
}

.embed-content {
    padding: 8px 12px;
    flex: 1;
    min-width: 0;
}

.embed-author {
    font-size: 12px;
    font-weight: 500;
    color: #dbdee1;
    margin-bottom: 4px;
}

.embed-title {
    font-size: 16px;
    font-weight: 600;
    color: #00a8fc;
    margin-bottom: 4px;
}

.embed-description {
    font-size: 14px;
    color: #dbdee1;
    line-height: 1.3;
    white-space: pre-wrap;
}

.embed-image img {
    max-width: 100%;
    border-radius: 8px;
    margin-top: 4px;
}

.embed-thumbnail {
    width: 80px;
    flex-shrink: 0;
    border-radius: 4px;
    overflow: hidden;
}

.embed-thumbnail img {
    width: 100%;
    height: 100%;
    object-fit: cover;
}

/* Attachments */
.attachment {
    margin-top: 4px;
}

.attachment img {
    max-width: 400px;
    max-height: 300px;
    border-radius: 8px;
    object-fit: contain;
}

.attachment-file {
    display: flex;
    align-items: center;
    gap: 8px;
    background: #2f3136;
    border-radius: 8px;
    padding: 8px 12px;
    max-width: 400px;
    border: 1px solid #404249;
}

.attachment-file .file-icon {
    font-size: 24px;
}

.attachment-file .file-info {
    flex: 1;
    min-width: 0;
}

.attachment-file .file-name {
    font-size: 14px;
    font-weight: 500;
    color: #dbdee1;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.attachment-file .file-size {
    font-size: 12px;
    color: #949ba4;
}

/* Buttons / Components */
.components {
    display: flex;
    gap: 8px;
    margin-top: 4px;
    flex-wrap: wrap;
}

.button {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    background: #2b2d31;
    border: 1px solid #404249;
    border-radius: 4px;
    padding: 4px 12px;
    font-size: 14px;
    font-weight: 500;
    color: #dbdee1;
    cursor: pointer;
    line-height: 20px;
}

.button:hover {
    border-color: #5865f2;
}

.button.primary {
    background: #5865f2;
    border-color: #5865f2;
    color: white;
}

.button.success {
    background: #23a55a;
    border-color: #23a55a;
    color: white;
}

.button.danger {
    background: #da373c;
    border-color: #da373c;
    color: white;
}

.button.link {
    background: transparent;
    border-color: transparent;
    color: #00a8fc;
}

.button:disabled {
    opacity: 0.5;
    cursor: not-allowed;
}

/* Edited */
.edited {
    font-size: 10px;
    color: #949ba4;
    margin-left: 4px;
}
"""


class DiscordRenderer:
    """Render Discord messages as pixel-perfect screenshots using Playwright."""

    async def render_messages(
        self,
        messages: list[MessageData],
        output_path: str | Path,
        width: int = 800,
    ) -> Path:
        """Render a list of messages to a single screenshot."""
        html = self._build_html(messages)
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)

        async with async_playwright() as p:
            browser = await p.chromium.launch()
            context = await browser.new_context(
                viewport={'width': width, 'height': 10},
                device_scale_factor=2,
                extra_http_headers={
                    'Accept': 'image/avif,image/webp,image/apng,image/*,*/*;q=0.9',
                    'Accept-Language': 'en-US,en;q=0.9',
                },
            )
            page = await context.new_page()
            await page.set_content(html, wait_until='networkidle')

            # wait for fonts and images to fully load
            await asyncio.sleep(1)
            await page.evaluate('document.fonts.ready')
            await page.wait_for_load_state('networkidle')

            # measure actual content height
            body = await page.query_selector('body')
            box = await body.bounding_box()
            if box:
                height = int(box['height']) + 4
                await page.set_viewport_size({'width': width, 'height': height})
                await asyncio.sleep(0.3)

            await page.screenshot(path=str(out), full_page=True)
            await browser.close()

        return out

    async def render_and_crop(
        self,
        messages: list[MessageData],
        output_dir: str | Path = 'rendered',
        padding: int = 24,
    ) -> list[Path]:
        """Render messages and apply framebot perfect cropping on output."""
        out_dir = Path(output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        raw_path = out_dir / '_raw_render.png'
        await self.render_messages(messages, raw_path)

        # run through framebot analyzer for perfect crops
        analyzer = ScreenshotAnalyzer()

        from PIL import Image
        img = Image.open(raw_path).convert('RGB')

        result = analyzer.analyze(raw_path)
        output_paths = []

        for i, region in enumerate(result.regions):
            cropped = crop_region(img, region, padding, BG)
            label = 'msg'
            if region.has_image:
                label = 'img'
            if region.has_reactions:
                label = 'react'
            if region.has_image and region.has_reactions:
                label = 'react_img'
            out_path = out_dir / f'{label}_{i:03d}.png'
            cropped.save(out_path, 'PNG')
            output_paths.append(out_path)

        return output_paths

    def _build_html(self, messages: list[MessageData]) -> str:
        """Build full HTML page from message data."""
        msg_htmls = []
        for msg in messages:
            msg_htmls.append(self._render_message(msg))

        return f"""<!DOCTYPE html>
<html><head>
<meta charset="UTF-8">
<style>{DISCORD_CSS}</style>
</head><body>
<div class="scroll-container">
{''.join(msg_htmls)}
</div>
</body></html>"""

    def _render_message(self, msg: MessageData) -> str:
        parts = []

        # reply context
        reply_html = ''
        if msg.reply_to:
            reply_initial = msg.reply_author[0].upper() if msg.reply_author else '?'
            reply_html = f'''
            <div class="reply-context">
                <div class="reply-connector"></div>
                <div class="avatar avatar-reply">{reply_initial}</div>
                <div class="reply-text">
                    <strong>{self._escape(msg.reply_author)}</strong> replied
                </div>
            </div>
            '''

        # avatar
        if msg.avatar_url:
            avatar_html = f'<div class="avatar"><img src="{self._escape(msg.avatar_url)}" alt=""></div>'
        else:
            initial = msg.author[0].upper() if msg.author else '?'
            avatar_html = f'<div class="avatar">{initial}</div>'

        # bot tag
        bot_tag = '<span class="bot-tag">Bot</span>' if msg.bot else ''

        # timestamp
        try:
            dt = datetime.fromisoformat(msg.timestamp.replace('Z', '+00:00'))
            ts = dt.strftime('%I:%M %p').lstrip('0')
        except (ValueError, TypeError):
            ts = '12:00 AM'

        # content with escaping
        content = self._escape_with_markup(msg.content)

        # edited
        edited = '<span class="edited">(edited)</span>' if msg.edited else ''

        # reactions
        reactions_html = ''
        if msg.reactions:
            rcts = []
            for r in msg.reactions:
                active = 'active' if r.me else ''
                burst = 'burst' if r.burst else ''
                rcts.append(
                    f'<div class="reaction {active} {burst}">'
                    f'<span class="emoji">{r.emoji}</span>'
                    f'<span class="count">{r.count}</span>'
                    f'</div>'
                )
            reactions_html = f'<div class="reactions">{"".join(rcts)}</div>'

        # attachments
        attachments_html = ''
        for att in msg.attachments:
            if att.url:
                attachments_html += f'''
                <div class="attachment">
                    <img src="{self._escape(att.url)}" alt="{self._escape(att.filename)}"
                         onerror="this.style.display='none'">
                </div>'''

        # embeds
        embeds_html = ''
        for emb in msg.embeds:
            embed_parts = []
            if emb.title:
                embed_parts.append(
                    f'<div class="embed-title">{self._escape(emb.title)}</div>'
                )
            if emb.description:
                embed_parts.append(
                    f'<div class="embed-description">{self._escape(emb.description)}</div>'
                )
            if emb.image_url:
                embed_parts.append(
                    f'<div class="embed-image"><img src="{self._escape(emb.image_url)}"></div>'
                )

            embeds_html += f'''
            <div class="embed">
                <div class="embed-color" style="background:{emb.color}"></div>
                <div class="embed-content">{"".join(embed_parts)}</div>
            </div>'''

        # components (buttons)
        components_html = ''
        if msg.components:
            rows = []
            for comp in msg.components:
                if comp.get('type') == 1:  # Action Row
                    buttons = comp.get('components', [])
                    btns = []
                    for btn in buttons:
                        style_map = {1: 'primary', 2: 'secondary', 3: 'success', 4: 'danger', 5: 'link'}
                        style = style_map.get(btn.get('style', 2), '')
                        btns.append(
                            f'<button class="button {style}" '
                            f'{"disabled" if btn.get("disabled") else ""}>'
                            f'{self._escape(btn.get("label", ""))}'
                            f'</button>'
                        )
                    rows.append(f'<div class="components">{"".join(btns)}</div>')
            components_html = ''.join(rows)

        msg_class = 'message'
        if msg.reply_to:
            msg_class += ' has-reply'

        parts.append(f'''
        <div class="{msg_class}" data-message-id="{msg.id}">
            <div class="avatar-column">
                {avatar_html}
            </div>
            <div class="content-column">
                {reply_html}
                <div class="header">
                    <span class="username">{self._escape(msg.author)}</span>
                    {bot_tag}
                    <span class="timestamp">{ts}</span>
                    {edited}
                </div>
                <div class="message-content">{content}</div>
                {attachments_html}
                {embeds_html}
                {reactions_html}
                {components_html}
            </div>
        </div>''')

        return ''.join(parts)

    def _escape(self, text: str) -> str:
        if not text:
            return ''
        return (
            text.replace('&', '&amp;')
                .replace('<', '&lt;')
                .replace('>', '&gt;')
                .replace('"', '&quot;')
        )

    def _escape_with_markup(self, text: str) -> str:
        """Escape HTML but handle Discord markdown-like formatting."""
        if not text:
            return ''

        # simple escape then handle basic markdown
        escaped = self._escape(text)

        # code blocks (must be first)
        import re
        escaped = re.sub(
            r'```(\w*)\n(.*?)```',
            r'<pre><code>\2</code></pre>',
            escaped, flags=re.DOTALL
        )
        escaped = re.sub(r'`([^`]+)`', r'<code>\1</code>', escaped)

        # bold and italic
        escaped = re.sub(r'\*\*\*(.+?)\*\*\*', r'<strong><em>\1</em></strong>', escaped)
        escaped = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', escaped)
        escaped = re.sub(r'\*(.+?)\*', r'<em>\1</em>', escaped)

        # underline
        escaped = re.sub(r'__(.+?)__', r'<u>\1</u>', escaped)

        # strikethrough
        escaped = re.sub(r'~~(.+?)~~', r'<s>\1</s>', escaped)

        # links
        escaped = re.sub(
            r'(https?://[^\s<]+)',
            r'<a href="\1" target="_blank">\1</a>',
            escaped
        )

        # mentions
        escaped = re.sub(r'@(everyone|here)', r'<span class="mention">@\1</span>', escaped)

        # newlines
        escaped = escaped.replace('\n', '<br>')

        return escaped


async def render_message_set(
    messages: list[MessageData],
    output_path: str | Path = 'rendered/messages.png',
    width: int = 800,
) -> Path:
    """Convenience async function."""
    renderer = DiscordRenderer()
    return await renderer.render_messages(messages, output_path, width)


def render_sync(
    messages: list[MessageData],
    output_path: str | Path = 'rendered/messages.png',
    width: int = 800,
) -> Path:
    """Synchronous convenience wrapper."""
    renderer = DiscordRenderer()
    return asyncio.run(renderer.render_messages(messages, output_path, width))


def render_and_crop_sync(
    messages: list[MessageData],
    output_dir: str | Path = 'rendered',
    padding: int = 24,
) -> list[Path]:
    """Synchronous convenience wrapper for render + crop."""
    renderer = DiscordRenderer()
    return asyncio.run(renderer.render_and_crop(messages, output_dir, padding))
