"""プログラムが測った事実を、AI に見せる文にする。画像だけでは決められないことを、推測させないため。"""

from __future__ import annotations

from site_review.material import SIZES, Material

VIEWS = {"desktop": "PC 幅", "mobile": "スマホ幅"}
LONG = 10  # 画面の高さの何倍から「長い」と伝えるか


def _where(mat: Material, id_: str, view: str, y: int, shown: int) -> str:
    for number, (top, bottom) in enumerate(mat.parts(id_, view), 1):
        if top <= y < bottom and number <= shown:
            return f"`{id_}-{view}-{number}.jpg` の上から {100 * (y - top) // (bottom - top)}%"
    return "見せていない下のほう"


def _folded(item: dict) -> str:
    inside = [
        f"{name} {item[key]} 個"
        for key, name in (("fields", "入力欄"), ("buttons", "ボタン"), ("links", "リンク"))
        if item[key]
    ]
    text = f"「{item['text']}」"
    if inside:
        text += f"。中に{'、'.join(inside)}"
    if item["mark"] is False:
        text += "。ブラウザ標準の開く印（三角）は消してある"
    return text


def lines(mat: Material, id_: str, view: str, shown: int) -> list[str]:
    """画面 1 つ、幅 1 つ分。``shown`` は、見せる画像の数。"""
    facts = mat.page(id_)["views"][view]
    name, result = VIEWS[view], []

    def at(item: dict) -> str:
        return _where(mat, id_, view, item["y"], shown)

    screens = facts["height"] / SIZES[view]["height"]
    if screens >= LONG:
        result.append(f"{name}: 縦に長い。1 画面の高さの {screens:.0f} 倍")
    if facts["overflow_x"]:
        what = "、".join(facts["overflowing"])
        result.append(f"{name}: 横に {facts['overflow_x']}px はみ出す。{what}")
    if "folded" not in facts:
        return [*result, f"{name}: 折りたたみ、文字の濃さと大きさ、押す所の大きさは測っていない"]
    if facts["folded"]:
        result.append(f"{name}: 閉じている折りたたみ {facts['folded_count']} 個")
        result += [f"  {_folded(item)}（{at(item)}）" for item in facts["folded"]]
    for item in facts["faint"]:
        result.append(
            f"{name}: 背景との濃さの比が {item['ratio']}（目安は {item['need']} 以上）の文字が"
            f" {item['count']} か所。例「{item['text']}」（{at(item)}）"
        )
    # 書かないと、「測ったが無かった」のか「測っていない」のかが分からず、直ったと判断できない
    if not facts["faint"]:
        result.append(f"{name}: 測れた文字に、背景との濃さの比が目安を下回るものは無い")
    for item in facts["small"]:
        result.append(
            f"{name}: {item['size']}px の小さい文字が {item['count']} か所。"
            f"例「{item['text']}」（{at(item)}）"
        )
    for item in facts.get("clipped", []):  # 前の版の巡回の記録には無い
        how = "横に動かせば見える" if item["scroll"] else "横に動かしても見えない"
        result.append(
            f"{name}: 枠の右端で切れて、見えていない文字が {item['count']} か所。{how}。"
            f"例「{item['text']}」（枠は{at(item)}）"
        )
    for item in facts.get("dead", []):
        result.append(
            f"{name}: 下線があるのに、リンクでもボタンでもない文字が {item['count']} か所。"
            f"「{item['text']}」（{at(item)}）"
        )
    if facts["tiny"]:
        result.append(f"{name}: 幅か高さが 24px に満たない、押す所が {facts['tiny_count']} 個")
        result += [
            f"  「{item['text']}」{item['width']}×{item['height']}px（{at(item)}）"
            for item in facts["tiny"]
        ]
    return result


def errors(mat: Material, id_: str) -> list[str]:
    found = mat.page(id_)["errors"]
    return [f"読み込み中のエラー: {e['text']} {e['url']}".rstrip() for e in found[:5]]


def bullets(texts: list[str]) -> list[str]:
    return [f"  - {text.strip()}" if text.startswith("  ") else f"- {text}" for text in texts]
