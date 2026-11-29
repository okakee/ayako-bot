"""Discord message length, measured the way Discord measures it."""

import re

DISCORD_MESSAGE_LIMIT = 2000
_FENCE_RE = re.compile(r"^```([A-Za-z0-9_+#.\-]*)[ \t]*$")


def discord_len(text: str) -> int:
    """UTF-16 code units. Discord's 2000 limit uses this, not Python's len."""
    return len(text.encode("utf-16-le")) // 2


def take_prefix(text: str, max_units: int) -> str:
    if max_units <= 0 or not text:
        return ""
    if discord_len(text) <= max_units:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if discord_len(text[:mid]) <= max_units:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo]


def clip_units(text: str, limit: int, suffix: str = "…") -> str:
    if discord_len(text) <= limit:
        return text
    room = limit - discord_len(suffix)
    if room < 1:
        return take_prefix(text, limit)
    return take_prefix(text, room).rstrip() + suffix


def safe_name(name: str | None) -> str:
    cleaned = re.sub(r"[\r\n\u200b]", " ", name or "")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:64] or "ユーザー"


def _soft_boundary(prefix: str) -> str:
    """Prefer a break after a sentence or space, once the chunk is fairly full."""
    if len(prefix) < 40:
        return prefix
    half = len(prefix) // 2
    best = -1
    for sep in ("\n", "。", "！", "？", "、", " ", ".", "!", "?"):
        idx = prefix.rfind(sep)
        if idx >= half and idx > best:
            best = idx
    if best < 0:
        return prefix
    return prefix[: best + 1]


def _split_plain(body: str, limit: int, *, soft: bool) -> list[str]:
    if body == "":
        return []
    if discord_len(body) <= limit:
        return [body]
    parts: list[str] = []
    current: list[str] = []
    current_len = 0
    for line in body.split("\n"):
        line_len = discord_len(line)
        if line_len > limit:
            if current:
                parts.append("\n".join(current))
                current = []
                current_len = 0
            rest = line
            while rest:
                prefix = take_prefix(rest, limit) or rest[:1]
                if soft:
                    prefix = _soft_boundary(prefix) or prefix
                parts.append(prefix)
                rest = rest[len(prefix) :]
            continue
        extra = line_len if not current else current_len + 1 + line_len
        if current and extra > limit:
            parts.append("\n".join(current))
            current = [line]
            current_len = line_len
        else:
            current.append(line)
            current_len = line_len if current_len == 0 else extra
    if current:
        parts.append("\n".join(current))
    return parts


def _split_code(lang: str, body: str, limit: int) -> list[str]:
    header = f"```{lang}\n" if lang else "```\n"
    footer = "\n```"
    overhead = discord_len(header) + discord_len(footer)
    if overhead >= limit:
        raw = f"```{lang}\n{body}\n```" if lang else f"```\n{body}\n```"
        return _split_plain(raw, limit, soft=False)
    room = limit - overhead
    segments = _split_plain(body, room, soft=False) or [""]
    return [f"{header}{segment}{footer}" for segment in segments]


def _tokenize(text: str) -> list[tuple[str, str, str]]:
    """Return (kind, body, lang) pieces. kind is 'text' or 'code'."""
    lines = text.split("\n")
    pieces: list[tuple[str, str, str]] = []
    text_buf: list[str] = []
    index = 0

    def flush_text() -> None:
        if text_buf:
            pieces.append(("text", "\n".join(text_buf), ""))
            text_buf.clear()

    while index < len(lines):
        match = _FENCE_RE.match(lines[index].strip())
        if match:
            flush_text()
            lang = match.group(1)
            index += 1
            code_lines: list[str] = []
            while index < len(lines) and lines[index].strip() != "```":
                code_lines.append(lines[index])
                index += 1
            if index < len(lines) and lines[index].strip() == "```":
                index += 1
            pieces.append(("code", "\n".join(code_lines), lang))
            continue
        text_buf.append(lines[index])
        index += 1
    flush_text()
    return pieces


def split_discord_message(text: str, limit: int = DISCORD_MESSAGE_LIMIT) -> list[str]:
    """Split text into chunks Discord will accept, keeping code fences valid."""
    if limit < 32:
        raise ValueError("limit must be at least 32")
    normalized = text.replace("\r\n", "\n").strip()
    if not normalized:
        return []
    if discord_len(normalized) <= limit:
        return [normalized]

    chunks: list[str] = []
    buf = ""

    def flush() -> None:
        nonlocal buf
        if buf:
            chunks.append(buf)
            buf = ""

    def add_block(block: str) -> None:
        nonlocal buf
        if not block:
            return
        if not buf:
            buf = block
            return
        sep = "" if buf.endswith("\n") or block.startswith("\n") else "\n"
        joined = discord_len(buf) + discord_len(sep) + discord_len(block)
        if joined <= limit:
            buf += sep + block
            return
        flush()
        buf = block

    for kind, body, lang in _tokenize(normalized):
        blocks = (
            _split_plain(body, limit, soft=True)
            if kind == "text"
            else _split_code(lang, body, limit)
        )
        for block in blocks:
            add_block(block)
    flush()
    return chunks


def cap_chunks(
    chunks: list[str],
    *,
    max_chunks: int = 8,
    limit: int = DISCORD_MESSAGE_LIMIT,
) -> list[str]:
    """Stop a runaway answer from flooding the channel."""
    if max_chunks < 1:
        raise ValueError("max_chunks must be at least 1")
    if len(chunks) <= max_chunks:
        return list(chunks)
    kept = list(chunks[:max_chunks])
    note = "\n（まだ続きがあります。必要なら「続き」と送ってください。）"
    last = kept[-1]
    if discord_len(last) + discord_len(note) <= limit:
        kept[-1] = last + note
        return kept
    room = limit - discord_len(note)
    kept[-1] = take_prefix(last, max(room, 0)).rstrip() + note
    if discord_len(kept[-1]) > limit:
        kept[-1] = take_prefix(kept[-1], limit)
    return kept
