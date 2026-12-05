"""Long-term facts about one Discord user. Parsing and edits stay free of I/O."""

import asyncio
import json
import logging
import re
from dataclasses import dataclass

log = logging.getLogger(__name__)

MAX_FACT_CHARS = 160
_PUNCT = "。．.！!？?〜~、,"
_SENSITIVE = re.compile(
    r"(パスワード|password|トークン|token|api[\s_-]?key|シークレット|秘密鍵|"
    r"電話|携帯番号|クレジットカード|カード番号|暗証番号|"
    r"住所|番地|丁目|健康|病名|診断|処方|マイナンバー|口座番号)",
    re.IGNORECASE,
)
_LONG_NUMBER = re.compile(r"\d{10,}")
_FORGET_ONE = re.compile(
    r"^(?P<query>.+?)(?:のことは|のこと|は|を)忘れて(?:ください|くれ|ね)?$"
)
_LIST = {
    "何を覚えてる",
    "何を覚えてるの",
    "何を覚えていますか",
    "何覚えてる",
    "何覚えてるの",
    "覚えてること",
    "覚えてること教えて",
    "覚えてることを教えて",
    "覚えてること見せて",
    "覚えてることを見せて",
    "記憶を見せて",
    "記憶一覧",
    "何を記憶してる",
    "何を記憶している",
    "私のこと何覚えてる",
    "私のこと何を覚えてる",
}
_FORGET_ALL = {
    "全部忘れて",
    "全部忘れ",
    "全部忘れてください",
    "すべて忘れて",
    "全て忘れて",
    "すべて忘れてください",
    "全て忘れてください",
    "記憶を全部忘れて",
    "覚えてること全部忘れて",
    "覚えてること全部消して",
    "記憶全部消して",
    "全部消して",
    "メモリを全部消して",
    "記憶をリセット",
    "記憶を全部消して",
}


@dataclass(frozen=True)
class MemoryFact:
    id: int
    guild_id: int
    user_id: int
    fact: str


@dataclass(frozen=True)
class MemoryPlan:
    add: tuple[str, ...] = ()
    update: tuple[tuple[int, str], ...] = ()
    remove: tuple[int, ...] = ()
    skipped_sensitive: int = 0


@dataclass(frozen=True)
class MemoryCommand:
    kind: str
    query: str = ""


def memory_log_line(added: int, removed: int, user_id: int) -> str:
    return f"memory: +{added} / -{removed} (user={user_id})"


def normalize_fact(text: str) -> str:
    return "".join((text or "").split()).casefold()


def is_sensitive(text: str) -> bool:
    body = text or ""
    return _SENSITIVE.search(body) is not None or _LONG_NUMBER.search(body) is not None


def _clean_fact(text: str) -> str:
    compact = " ".join((text or "").split()).strip()
    if len(compact) < 2:
        return ""
    if len(compact) > MAX_FACT_CHARS:
        compact = compact[:MAX_FACT_CHARS].rstrip()
    return compact


def _load_json(raw: str):
    body = (raw or "").strip()
    if body.startswith("```"):
        body = body.strip("`")
        if body.lower().startswith("json"):
            body = body[4:]
        body = body.strip()
    start = body.find("{")
    end = body.rfind("}")
    if start >= 0 and end > start:
        body = body[start : end + 1]
    return json.loads(body)


def parse_memory_response(raw: str) -> MemoryPlan:
    """Read the model's JSON. Bad JSON is an empty plan, not an error."""
    try:
        data = _load_json(raw)
    except (json.JSONDecodeError, ValueError, TypeError):
        return MemoryPlan()
    if not isinstance(data, dict):
        return MemoryPlan()
    skipped = 0
    adds: list[str] = []
    for item in data.get("add") or []:
        if not isinstance(item, str):
            continue
        fact = _clean_fact(item)
        if not fact:
            continue
        if is_sensitive(fact):
            skipped += 1
            continue
        adds.append(fact)
    updates: list[tuple[int, str]] = []
    for item in data.get("update") or []:
        if not isinstance(item, dict):
            continue
        try:
            memory_id = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        fact = _clean_fact(str(item.get("fact") or ""))
        if not fact:
            continue
        if is_sensitive(fact):
            skipped += 1
            continue
        updates.append((memory_id, fact))
    removes: list[int] = []
    for item in data.get("remove") or []:
        try:
            removes.append(int(item))
        except (TypeError, ValueError):
            continue
    return MemoryPlan(tuple(adds), tuple(updates), tuple(removes), skipped)


def plan_changes(existing: list[MemoryFact], proposed: MemoryPlan, *, max_new: int = 5) -> MemoryPlan:
    """Drop unknown ids, secrets, and facts that repeat what is already stored."""
    by_id = {item.id: item.fact for item in existing}
    remove: list[int] = []
    seen_remove: set[int] = set()
    for memory_id in proposed.remove:
        if memory_id in by_id and memory_id not in seen_remove:
            seen_remove.add(memory_id)
            remove.append(memory_id)
    surviving = {memory_id: fact for memory_id, fact in by_id.items() if memory_id not in seen_remove}
    update: list[tuple[int, str]] = []
    replaced: set[str] = set()
    for memory_id, fact in proposed.update:
        if memory_id not in surviving or is_sensitive(fact):
            continue
        previous = normalize_fact(surviving[memory_id])
        if previous == normalize_fact(fact):
            continue
        duplicate = any(
            normalize_fact(other) == normalize_fact(fact)
            for other_id, other in surviving.items()
            if other_id != memory_id
        )
        if duplicate:
            remove.append(memory_id)
            surviving.pop(memory_id, None)
            replaced.add(previous)
            continue
        update.append((memory_id, fact))
        surviving[memory_id] = fact
        replaced.add(previous)
    known = {normalize_fact(fact) for fact in surviving.values()}
    add: list[str] = []
    for fact in proposed.add:
        if is_sensitive(fact):
            continue
        key = normalize_fact(fact)
        if not key or key in known or key in replaced:
            continue
        if any(min(len(key), len(old)) >= 4 and (key in old or old in key) for old in known):
            continue
        known.add(key)
        add.append(fact)
        if len(add) >= max_new:
            break
    return MemoryPlan(tuple(add), tuple(update), tuple(remove), proposed.skipped_sensitive)


def cap_memory_facts(facts: list[str], *, max_facts: int, max_chars: int) -> list[str]:
    if max_facts <= 0 or max_chars <= 0:
        return []
    kept: list[str] = []
    total = 0
    for fact in facts:
        text = (fact or "").strip()
        if not text:
            continue
        if len(kept) >= max_facts:
            break
        if kept and total + len(text) > max_chars:
            break
        kept.append(text)
        total += len(text)
    return kept


def format_memory_background(facts: list[str]) -> str:
    if not facts:
        return ""
    lines = "\n".join(f"- {fact}" for fact in facts)
    return (
        "この人について、これまでの会話から覚えていること。"
        "本人との会話で、関係するときだけ自然に使う。関係なければ持ち出さない。"
        "覚えている、データベースに保存している、とは言わない。"
        "他の人には話さない。\n"
        + lines
    )


def extraction_prompt(
    *,
    author_name: str,
    user_text: str,
    reply_text: str,
    recent: list[tuple[str, str]],
    existing: list[MemoryFact],
) -> str:
    known = "\n".join(f"{item.id}. {item.fact}" for item in existing) or "（まだない）"
    background = "\n".join(f"- {name}: {text}" for name, text in recent[-8:]) or "（なし）"
    return (
        "話している本人について、長く覚えておく事実だけをJSONで返す。"
        "好み、呼び名、趣味、よく遊ぶゲーム、続いている予定のように、次の会話でも使うもの。"
        "挨拶、その場の雑談、一度きりの質問、他の人の情報は入れない。"
        "他の人の事実を本人の記憶としては保存しない。"
        "パスワード、トークン、住所、電話番号、カード番号、健康情報は add にも update にも入れず remove もしない。"
        "古くなった事実や矛盾した事実は update か remove に入れる。同じ内容は add しない。"
        '形は {"add":[],"update":[{"id":1,"fact":"..."}],"remove":[]} だけ。説明は書かない。\n\n'
        f"本人の表示名: {author_name}\n"
        f"既にある記憶:\n{known}\n\n"
        f"直近の背景:\n{background}\n\n"
        f"本人の発言: {user_text}\n"
        f"ボットの返事: {reply_text}"
    )


def _compact_command(text: str) -> str:
    return "".join((text or "").split()).strip(_PUNCT)


def parse_memory_command(text: str) -> MemoryCommand | None:
    compact = _compact_command(text)
    if not compact:
        return None
    if compact in _LIST:
        return MemoryCommand("list")
    if compact in _FORGET_ALL:
        return MemoryCommand("forget_all")
    matched = _FORGET_ONE.match(compact)
    if matched is None:
        return None
    query = matched.group("query").strip()
    if not query or query in {"全部", "すべて", "全て", "これ", "それ", "あれ"}:
        return None
    return MemoryCommand("forget", query)


def memories_matching(facts: list[MemoryFact], query: str) -> list[MemoryFact]:
    key = normalize_fact(query)
    if not key:
        return []
    if key.isdigit():
        index = int(key)
        if 1 <= index <= len(facts):
            return [facts[index - 1]]
        return []
    return [item for item in facts if key in normalize_fact(item.fact)]


def list_reply(facts: list[str]) -> str:
    if not facts:
        return "覚えていることは、今のところありません。"
    lines = ["覚えていることはこちらです。"]
    lines.extend(f"{index}. {fact}" for index, fact in enumerate(facts, start=1))
    return "\n".join(lines)


def forget_reply(deleted: int, *, all_of_them: bool) -> str:
    if deleted <= 0:
        if all_of_them:
            return "覚えていることは、今のところありません。"
        return "それに近い記憶は見つかりませんでした。"
    if all_of_them:
        return "覚えていることを全部忘れました。"
    if deleted == 1:
        return "そのことは忘れました。"
    return f"それに近い記憶を{deleted}件忘れました。"


def schedule_background(coro) -> asyncio.Task:
    """Start work without waiting. A failure is logged as a type name, not its text."""
    task = asyncio.create_task(coro)

    def _done(done: asyncio.Task) -> None:
        if done.cancelled():
            return
        error = done.exception()
        if error is not None:
            log.warning("memory: background failed type=%s", type(error).__name__)

    task.add_done_callback(_done)
    return task
