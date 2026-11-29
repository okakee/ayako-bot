"""User-facing help, in Japanese."""


def help_text(*, enable_recruit: bool, enable_schedule: bool) -> str:
    lines = [
        "**できること**",
        "・このボットをメンションするか、ボットのメッセージに返信すると会話できます",
        "・`/ask` または `/chat` で質問できます",
        "・`/reset` で、このチャンネルでの自分の会話メモリを消せます",
        "・`/ヘルプ` でこの説明を再表示します",
    ]
    if enable_recruit:
        lines.append("・`/募集` で参加者を募れます。ボタンで参加・取り消し・締め切りができます")
    if enable_schedule:
        lines.append("・`/日程調整` で候補日時の投票ができます")
        lines.append("・`/日程集計` で最新の投票の集計を見て、`/日程確定` か「確定」ボタンで決められます")
    lines.append("会話の記憶は、チャンネルごとに、話しかけた人だけのものです。")
    return "\n".join(lines)
