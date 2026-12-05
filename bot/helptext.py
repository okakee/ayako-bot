"""User-facing help, in Japanese."""


def help_text(*, enable_recruit: bool, enable_schedule: bool, enable_image_gen: bool = False) -> str:
    lines = [
        "**できること**",
        "・このボットをメンションするか、ボットのメッセージに返信すると会話できます",
        "・`!ask` または `!chat` のあとに質問を書けます。画像を一緒に付けると、その画像も見ます",
        "・`!reset` で、このチャンネルでの自分の会話を消せます。`!reset channel` は、メッセージを管理できる人だけです",
        "・「何を覚えてる？」で長く覚えていることを見られます。「〇〇は忘れて」「全部忘れて」で消せます",
        "・短いお礼や「いいね」「笑」には、文章の代わりにリアクションだけ返すことがあります",
        "・`!update` で最近の更新を見られます。件数は `!update 5` のように指定できます",
        "・`!help` でこの説明を再表示します",
    ]
    if enable_image_gen:
        lines.append("・`!image` のあとに描きたいものを書くと、絵を1枚描きます。メンションで「絵を描いて」と頼んでも同じです")
        lines.append("・画像を付けて話しかけると、その画像を見て答えます")
    if enable_recruit:
        lines.append("・`/募集` で参加者を募れます。ボタンで参加・取り消し・締め切りができます")
    if enable_schedule:
        lines.append("・`/日程調整` で候補日時の投票ができます")
        lines.append("・`/日程集計` で最新の投票の集計を見て、`/日程確定` か「確定」ボタンで決められます")
    lines.append("会話の記憶は、チャンネルごとに、話しかけた人だけのものです。")
    return "\n".join(lines)
