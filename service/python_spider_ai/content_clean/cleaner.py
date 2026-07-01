"""
ContentCleaner: Ad removal, whitespace normalization, encoding fix,
and chapter title cleaning for crawled novel content.
"""

import html as html_mod
import logging
import re
import unicodedata
from typing import List, Optional

logger = logging.getLogger(__name__)


class ContentCleaner:
    """
    Cleans crawled web novel content by:
    - Removing ad blocks and common ad patterns
    - Normalizing whitespace
    - Fixing encoding issues (fullwidth/halfwidth forms)
    - Cleaning chapter titles
    - Stripping HTML tags from text content
    """

    # Common ad container patterns (CSS classes, IDs, tag patterns)
    AD_PATTERNS: List[str] = [
        # Common ad container IDs/classes
        r'<div[^>]*\b(?:ads?|advertisement|banner|sponsor|promo)[^>]*>.*?</div>',
        r'<div[^>]*\b(?:google[_\-]?ads?|adsense|doubleclick)[^>]*>.*?</div>',
        r'<a[^>]*\b(?:ads?|sponsor)[^>]*>.*?</a>',
        r'<iframe[^>]*>.*?</iframe>',
        r'<script[^>]*>.*?</script>',
        r'<style[^>]*>.*?</style>',
        r'<ins[^>]*>.*?</ins>',

        # Common ad text patterns
        r'(?:推荐|广告|推广|赞助).*?(?:阅读|下载|链接)',
        r'(?:热门推荐|猜你喜欢|相关推荐|你可能会喜欢).*?</a>',
        r'<div[^>]*class="[^"]*?(?:footer|header|sidebar|nav|menu)[^"]*?"[^>]*>.*?</div>',

        # Site-specific ad patterns
        r'<div[^>]*id="[^"]*?(?:ad|banner|float|popup|layer)[^"]*?"[^>]*>.*?</div>',
        r'<!--.*?广告.*?-->',
        r'本章未完.*?请点击下一页.*?',
        r'手机用户请浏览.*?阅读',

        # Navigation clutter
        r'<div[^>]*class="[^"]*?(?:navigation|breadcrumb|pagination)[^"]*?"[^>]*>.*?</div>',
    ]

    # Patterns for content indicators (keep these)
    CONTENT_PATTERNS: List[str] = [
        r'<div[^>]*\b(?:content|chapter|article|text|body|main|post)[^>]*>',
        r'<p[^>]*>',
        r'<br\s*/?>',
    ]

    def __init__(self):
        # Compile each pattern individually to avoid catastrophic backtracking
        # from a single giant alternation regex
        self._ad_patterns_compiled = [
            re.compile(pattern, re.IGNORECASE | re.DOTALL)
            for pattern in self.AD_PATTERNS
        ]

    # ------------------------------------------------------------------
    # HTML cleaning
    # ------------------------------------------------------------------

    def clean_html(self, html_content: str) -> str:
        """
        Clean raw HTML by removing ads, scripts, and navigation elements.

        Args:
            html_content: Raw HTML string.

        Returns:
            Cleaned HTML string.
        """
        if not html_content:
            return ""

        # Remove ad blocks — iterate individual patterns to avoid ReDoS
        cleaned = html_content
        for pattern in self._ad_patterns_compiled:
            if pattern.search(cleaned):
                cleaned = pattern.sub('', cleaned)

        # Remove HTML comments
        cleaned = re.sub(r'<!--.*?-->', '', cleaned, flags=re.DOTALL)

        # Remove empty divs/spans that might be leftover after ad removal
        cleaned = re.sub(r'<(div|span)[^>]*>\s*</\1>', '', cleaned, flags=re.IGNORECASE)

        return cleaned

    # ------------------------------------------------------------------
    # Text cleaning
    # ------------------------------------------------------------------

    def clean_chapter_text(self, text: str) -> str:
        """
        Clean chapter body text.

        Steps:
        1. Decode HTML entities
        2. Remove HTML tags (if any remain)
        3. Normalize whitespace
        4. Fix encoding issues
        5. Remove ad/navigation text
        6. Remove leading/trailing clutter

        Args:
            text: Raw chapter text (may contain HTML).

        Returns:
            Cleaned plain text.
        """
        if not text:
            return ""

        # Step 1: Decode HTML entities
        text = html_mod.unescape(text)

        # Step 2: Strip remaining HTML tags
        text = re.sub(r'<[^>]+>', '', text)

        # Step 3: Fix encoding issues
        text = self._fix_encoding(text)

        # Step 4: Remove ad text patterns
        text = self._remove_ad_text(text)

        # Step 5: Normalize whitespace
        text = self._normalize_whitespace(text)

        # Step 6: Clean chapter title from body text
        text = self._remove_title_from_body(text)

        # Step 7: Remove leading/trailing clutter lines
        text = self._trim_clutter(text)

        return text.strip()

    def _fix_encoding(self, text: str) -> str:
        """Fix common encoding problems in Chinese text."""
        if not text:
            return text

        # Normalize Unicode
        text = unicodedata.normalize('NFKC', text)

        # Fix common mojibake patterns (UTF-8 bytes displayed as Latin-1)
        # This handles cases where UTF-8 Chinese was decoded as Latin-1
        mojibake_patterns = [
            (r'Ã©', 'é'), (r'Ã¨', 'è'), (r'Ã¼', 'ü'),
            (r'â\x80\x99', "'"), (r'â\x80\x9c', '"'), (r'â\x80\x9d', '"'),
            (r'â\x80\x94', '—'), (r'â\x80\x93', '–'),
        ]
        for pattern, replacement in mojibake_patterns:
            text = re.sub(pattern, replacement, text)

        # Convert fullwidth ASCII to halfwidth (common in Chinese pages)
        result = []
        for char in text:
            code = ord(char)
            # Fullwidth ASCII range: FF01-FF5E -> halfwidth 21-7E
            if 0xFF01 <= code <= 0xFF5E:
                result.append(chr(code - 0xFEE0))
            # Fullwidth space
            elif code == 0x3000:
                result.append(' ')
            else:
                result.append(char)

        return ''.join(result)

    def _normalize_whitespace(self, text: str) -> str:
        """Normalize whitespace while preserving paragraph structure."""
        # Replace \r\n and \r with \n
        text = text.replace('\r\n', '\n').replace('\r', '\n')

        # Collapse multiple blank lines to at most 2
        text = re.sub(r'\n{3,}', '\n\n', text)

        # Collapse multiple spaces/tabs (but not newlines) to single space
        text = re.sub(r'[ \t]+', ' ', text)

        # Remove trailing spaces on each line
        text = re.sub(r' +\n', '\n', text)

        # Remove spaces at start of lines
        text = re.sub(r'\n +', '\n', text)

        return text

    def _remove_ad_text(self, text: str) -> str:
        """Remove common ad/navigation text patterns from body."""
        patterns = [
            # Chinese ad patterns
            r'推荐阅读：.*?(?:\n|$)',
            r'温馨提示：.*?(?:\n|$)',
            r'温馨提示.*?方向键.*?(?:\n|$)',
            r'手机用户请浏览.*?阅读.*?(?:\n|$)',
            r'本书首发来自.*?(?:\n|$)',
            r'最快更新.*?请收藏.*?(?:\n|$)',
            r'\[.*?小说网.*?\]',
            r'\(.*?小说网.*?\)',
            r'（.*?小说网.*?）',
            r'请记住本书首发域名.*?(?:\n|$)',
            r'本书由.*?提供.*?(?:\n|$)',
            r'如果您喜欢.*?请把.*?推荐给.*?(?:\n|$)',
            r'先给自己定个小目标.*?(?:\n|$)',

            # Reading navigation hints
            r'←.*?上一页.*?(?:\n|$)',
            r'→.*?下一页.*?(?:\n|$)',
            r'上一章.*?返回.*?下一章.*?(?:\n|$)',
            r'第[一二三四五六七八九十百千]+章.*?\(第\d+页\).*?(?:\n|$)',

            # English ad patterns
            r'(?:Read\s+more|Click\s+here|Sponsored|Advertisement).*?(?:\n|$)',
        ]

        for pattern in patterns:
            text = re.sub(pattern, '', text, flags=re.IGNORECASE | re.MULTILINE)

        return text

    def _remove_title_from_body(self, text: str) -> str:
        """Remove chapter title if it appears at the start of body text."""
        lines = text.split('\n')
        if not lines:
            return text

        first_line = lines[0].strip()
        # Check if first line looks like a chapter title
        title_patterns = [
            r'^第[一二三四五六七八九十百千万\d]+章\s*.*',
            r'^Chapter\s+\d+.*',
            r'^第[一二三四五六七八九十百千万\d]+[章节回卷篇].*',
            r'^[一二三四五六七八九十百千万]+、.*',
        ]

        is_title = any(re.match(p, first_line) for p in title_patterns)
        if is_title:
            # Check if the title appears elsewhere (it's part of body if so)
            rest = '\n'.join(lines[1:])
            if first_line not in rest:
                return rest.strip()

        return text

    def _trim_clutter(self, text: str) -> str:
        """Remove leading and trailing clutter lines."""
        lines = text.split('\n')
        if not lines:
            return text

        # Patterns for clutter lines to remove from start
        clutter_start_patterns = [
            r'^[\(（\[【].*?[\)）\]】]$',  # Parenthetical notes
            r'^[-=*_~]{3,}$',              # Separator lines
            r'^[\s]*$',                     # Empty lines (handled by strip)
            r'^\.{2,}$',                    # Dot leaders
            r'^[#＃]\s*\d+\s*$',            # Number markers
        ]
        clutter_start_re = re.compile('|'.join(clutter_start_patterns))

        # Remove from start
        while lines and (clutter_start_re.match(lines[0].strip())):
            lines.pop(0)

        # Remove from end
        while lines and (clutter_start_re.match(lines[-1].strip())):
            lines.pop()

        return '\n'.join(lines)

    # ------------------------------------------------------------------
    # Title cleaning
    # ------------------------------------------------------------------

    def clean_chapter_title(self, title: str) -> str:
        """
        Clean a chapter title string.

        Args:
            title: Raw chapter title.

        Returns:
            Cleaned title string.
        """
        if not title:
            return ""

        # Strip HTML tags
        title = re.sub(r'<[^>]+>', '', title)

        # Decode HTML entities
        title = html_mod.unescape(title)

        # Remove common prefixes
        title = re.sub(r'^.*?(?:正文|正文卷)?\s*第', '第', title)

        # Remove common suffixes
        title = re.sub(r'\s*\(第[一二三四五六七八九十\d]+页\)', '', title)
        title = re.sub(r'\s*\[.*?\]$', '', title)
        title = re.sub(r'\s*（.*?）$', '', title)

        # Normalize whitespace
        title = re.sub(r'\s+', ' ', title).strip()

        return title

    # ------------------------------------------------------------------
    # Batch cleaning
    # ------------------------------------------------------------------

    def clean_chapter_batch(self, chapters: List[dict]) -> List[dict]:
        """
        Clean a batch of chapter dicts (with 'title' and 'content' keys).

        Args:
            chapters: List of dicts with 'title' and 'content' keys.

        Returns:
            List of cleaned chapter dicts.
        """
        cleaned = []
        for ch in chapters:
            cleaned.append({
                'title': self.clean_chapter_title(ch.get('title', '')),
                'content': self.clean_chapter_text(ch.get('content', '')),
                **{k: v for k, v in ch.items() if k not in ('title', 'content')},
            })
        return cleaned
