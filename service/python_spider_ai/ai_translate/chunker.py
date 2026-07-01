"""
Text chunker with paragraph-aware splitting for LibreTranslate.
Splits text exceeding max_chars_per_request into overlapping chunks
while respecting paragraph boundaries where possible.
"""

import re
from typing import List


class TextChunker:
    """Paragraph-aware text chunker with configurable overlap."""

    def __init__(self, max_chars: int = 4000, overlap: int = 100):
        """
        Args:
            max_chars: Maximum characters per chunk.
            overlap: Number of overlapping characters between chunks.
        """
        if max_chars < 1:
            raise ValueError("max_chars must be >= 1")
        if overlap < 0:
            raise ValueError("overlap must be >= 0")
        if overlap >= max_chars:
            raise ValueError("overlap must be less than max_chars")
        self.max_chars = max_chars
        self.overlap = overlap
        self._para_splitter = re.compile(r'\n\s*\n')

    def chunk(self, text: str) -> List[str]:
        """
        Split text into chunks respecting paragraph boundaries.

        Strategy:
        1. Split text into paragraphs by double-newline.
        2. Accumulate paragraphs until adding the next would exceed max_chars.
        3. If a single paragraph exceeds max_chars, fall back to
           sentence-boundary splitting within that paragraph.
        4. Apply overlap between consecutive chunks.
        """
        if not text or not text.strip():
            return []

        text = text.strip()
        if len(text) <= self.max_chars:
            return [text]

        paragraphs = self._para_splitter.split(text)
        paragraphs = [p.strip() for p in paragraphs if p.strip()]

        chunks: List[str] = []
        current_chunk: List[str] = []
        current_len = 0

        for para in paragraphs:
            para_len = len(para)

            # If adding this paragraph stays within the limit
            if current_len + para_len + (2 if current_chunk else 0) <= self.max_chars:
                current_chunk.append(para)
                current_len += para_len + (2 if len(current_chunk) > 1 else 0)
            else:
                # Finalize current chunk if it has content
                if current_chunk:
                    chunks.append('\n\n'.join(current_chunk))

                # If the paragraph itself is too long, split it further
                if para_len > self.max_chars:
                    sub_chunks = self._split_long_paragraph(para)
                    chunks.extend(sub_chunks)
                    current_chunk = []
                    current_len = 0
                else:
                    current_chunk = [para]
                    current_len = para_len

        if current_chunk:
            chunks.append('\n\n'.join(current_chunk))

        # Apply overlap between consecutive chunks
        if self.overlap > 0 and len(chunks) > 1:
            chunks = self._apply_overlap(chunks)

        return chunks

    def _split_long_paragraph(self, paragraph: str) -> List[str]:
        """Split a single long paragraph using sentence boundaries."""
        # Try sentence boundaries first
        sentences = re.split(r'(?<=[。！？.!?])\s*', paragraph)
        sentences = [s.strip() for s in sentences if s.strip()]

        chunks: List[str] = []
        current: List[str] = []
        current_len = 0

        for sentence in sentences:
            s_len = len(sentence)

            if s_len > self.max_chars:
                # Force-split very long sentence by character count
                if current:
                    chunks.append(' '.join(current))
                    current = []
                    current_len = 0
                forced = self._force_split(sentence)
                chunks.extend(forced)
                continue

            if current_len + s_len + (1 if current else 0) <= self.max_chars:
                current.append(sentence)
                current_len += s_len + (1 if len(current) > 1 else 0)
            else:
                if current:
                    chunks.append(' '.join(current))
                current = [sentence]
                current_len = s_len

        if current:
            chunks.append(' '.join(current))

        return chunks

    def _force_split(self, text: str) -> List[str]:
        """Force-split text into max_chars-sized chunks with paragraph-aware breaks."""
        chunks = []
        start = 0
        while start < len(text):
            end = min(start + self.max_chars, len(text))
            # Try paragraph break
            if end < len(text):
                para = text.rfind('\n\n', start, end)
                if para > start + self.max_chars // 2:
                    end = para + 2
                else:
                    for sep in ('。', '！', '？', '\n', '」'):
                        last = text.rfind(sep, start, end)
                        if last > start + int(self.max_chars * 0.6):
                            end = last + 1
                            break
            chunk = text[start:end].strip()
            if chunk:
                chunks.append(chunk)
            start = end  # No overlap here — _apply_overlap handles it uniformly
            if start >= len(text): break  # safety guard against max_chars=0 edge case
            if end >= len(text):
                break
        return chunks

    def _apply_overlap(self, chunks: List[str]) -> List[str]:
        """Apply overlap between consecutive chunks."""
        result = [chunks[0]]
        for i in range(1, len(chunks)):
            prev = result[-1]
            curr = chunks[i]

            if len(prev) <= self.overlap:
                result.append(curr)
                continue

            overlap_text = prev[-self.overlap:]
            # Prepend overlap to the current chunk, but ensure we don't
            # exceed max_chars (trim the start of curr if necessary)
            combined = overlap_text + '\n\n' + curr
            if len(combined) <= self.max_chars:
                result[i - 1] = prev  # keep previous as-is
                result.append(combined)
            else:
                # Too long with overlap, just keep separate
                result.append(curr)

        return result


def create_chunker(max_chars: int = 4000, overlap: int = 100) -> TextChunker:
    """Factory function to create a TextChunker instance."""
    return TextChunker(max_chars=max_chars, overlap=overlap)
