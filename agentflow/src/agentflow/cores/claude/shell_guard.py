"""access="full" のシェルで、頼まれていない外への書き込みなどをうっかり実行しないための判定。

コマンドを区切り（`;`・`&&`・`|`・改行など）と語に分け、語の並びで判定する。文字列で探すと、引用符の中の
`echo 'git push'` や、ヒアドキュメントのコミットメッセージまで止まるため。

安全の境界ではない。スクリプトに書いて実行する、変数で組み立てるなどすれば通る。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence

# 後ろに本来のコマンドが続くもの。間のオプションの形はまちまちなので、続きのどこかにあるコマンドを探す。
WRAPPERS = frozenset(
    "env sudo command exec nohup time timeout gtimeout nice xargs caffeinate uv uvx mise rtk "
    "if then elif else while until do ! {".split()
)
SHELLS = frozenset({"bash", "sh", "zsh", "dash"})
# --no-verify（フックを飛ばす）を受け取る git のサブコマンド
HOOKED_GIT = frozenset({"commit", "merge", "rebase", "am", "pull", "push", "cherry-pick", "revert"})
GIT_VALUE_OPTIONS = frozenset({"-C", "-c", "--git-dir", "--work-tree", "--namespace"})
COMMIT_VALUE_FLAGS = "mFcCt"  # git commit の短いオプションのうち、値を取るもの
GH_VALUE_OPTIONS = frozenset({"-R", "--repo", "--hostname"})
GH_READ_VERBS = frozenset(
    "list view status diff checks watch download clone checkout get search verify".split()
)
GH_READ_GROUPS = frozenset({"search", "status", "help", "version", "browse", "completion"})
GH_BODY_OPTIONS = ("-f", "-F", "--field", "--raw-field", "--input")

_HEREDOC = re.compile(r"(?<!<)<<(-?)[ \t]*(['\"]?)([A-Za-z_][\w.-]*)\2")
_ASSIGNMENT = re.compile(r"[A-Za-z_]\w*\+?=")


def denied_command(command: str, extra: Iterable[Sequence[str]] = ()) -> str | None:
    """拒否するコマンドが含まれていれば、その理由。extra は追加で拒否する語の並び。"""
    extra = tuple(tuple(words) for words in extra if words)
    for words in split_commands(command):
        reason = _check(words, extra)
        if reason is not None:
            return reason
    return None


# ---------------------------------------------------------------------------
# コマンドの分解
# ---------------------------------------------------------------------------


def _drop_heredocs(text: str) -> str:
    """ヒアドキュメントの本文を除く（始まりの行は残す）。"""
    out: list[str] = []
    waiting: list[tuple[bool, str]] = []
    for line in text.split("\n"):
        if waiting:
            dash, end = waiting[0]
            if (line.lstrip("\t") if dash else line) == end:
                waiting.pop(0)
            continue
        out.append(line)
        waiting += [(bool(m[1]), m[3]) for m in _HEREDOC.finditer(line)]
    return "\n".join(out)


def _substitution_end(text: str, start: int) -> int:
    """`$(` の中身の始まりから、対応する `)` の位置（無ければ末尾）。"""
    depth, i, quote = 1, start, ""
    while i < len(text):
        c = text[i]
        if c == "\\" and quote != "'":
            i += 1
        elif quote:
            quote = "" if c == quote else quote
        elif c in "'\"":
            quote = c
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(text)


def split_commands(text: str) -> list[list[str]]:
    """コマンドごとの語の並びにする。`$(...)` と `` `...` `` の中身も別のコマンドとして返す。"""
    text = _drop_heredocs(text.replace("\\\n", ""))
    commands: list[list[str]] = []
    words: list[str] = []
    word: str | None = None  # None は語の外。空の引用符は空の語になる
    quote = ""
    i = 0
    while i < len(text):
        c = text[i]
        if quote == "'":
            if c == "'":
                quote = ""
            else:
                word = (word or "") + c
        elif c == "\\":
            i += 1
            word = (word or "") + text[i : i + 1]
        elif text.startswith("$(", i) or c == "`":
            begin = i + (1 if c == "`" else 2)
            found = text.find("`", begin) if c == "`" else _substitution_end(text, begin)
            end = len(text) if found < 0 else found
            commands += split_commands(text[begin:end])
            word = (word or "") + text[i : end + 1]
            i = end
        elif quote:
            if c == quote:
                quote = ""
            else:
                word = (word or "") + c
        elif c in "'\"":
            quote = c
            word = word or ""
        elif c == "#" and word is None:
            newline = text.find("\n", i)
            i = len(text) if newline < 0 else newline - 1
        elif c in " \t\r;|&\n()":
            if word is not None:
                words.append(word)
                word = None
            if c not in " \t\r" and words:
                commands.append(words)
                words = []
        else:
            word = (word or "") + c
        i += 1
    if word is not None:
        words.append(word)
    if words:
        commands.append(words)
    return commands


# ---------------------------------------------------------------------------
# 判定
# ---------------------------------------------------------------------------


def _name(word: str) -> str:
    return word.rsplit("/", 1)[-1]


def _check(words: list[str], extra: tuple[tuple[str, ...], ...]) -> str | None:
    while words and _ASSIGNMENT.match(words[0]):
        words = words[1:]
    if not words:
        return None
    name, args = _name(words[0]), words[1:]
    for denied in extra:
        rest = denied[1:]
        if name == denied[0] and any(
            tuple(args[i : i + len(rest)]) == rest for i in range(len(args) - len(rest) + 1)
        ):
            return f"`{' '.join(denied)}` は実行できません。"
    if name == "git":
        return _check_git(args)
    if name == "gh":
        return _check_gh(args)
    if name == "eval":
        return denied_command(" ".join(args), extra)
    if name in SHELLS:
        for i, arg in enumerate(args[:-1]):
            if re.fullmatch(r"-[a-z]*c[a-z]*", arg):
                return denied_command(args[i + 1], extra)
        return None
    if name in WRAPPERS:
        known = {"git", "gh", "eval", *SHELLS, *(denied[0] for denied in extra)}
        for i, arg in enumerate(args):
            if _name(arg) in known:
                return _check(args[i:], extra)
    return None


def _skip_options(args: list[str], with_value: frozenset[str]) -> list[str]:
    """先頭に並ぶオプション（と、その値）を飛ばす。"""
    while args and args[0].startswith("-"):
        args = args[2:] if args[0] in with_value else args[1:]
    return args


def _check_git(args: list[str]) -> str | None:
    args = _skip_options(args, GIT_VALUE_OPTIONS)
    if not args:
        return None
    sub, rest = args[0], args[1:]
    if sub == "push":
        return "git push は、利用者に頼まれたときに利用者自身が行います。コミットまでで止めてください。"
    if sub in HOOKED_GIT and _skips_hooks(sub, rest):
        return "フックを飛ばすコミット（--no-verify）はできません。フックの指摘を直してください。"
    return None


def _skips_hooks(sub: str, args: list[str]) -> bool:
    skip = False
    for arg in args:
        if skip:
            skip = False
        elif arg == "--":
            return False
        elif arg.startswith("--"):
            # git は長いオプションの省略形も受け取る
            if len(arg) > len("--no-v") - 1 and "--no-verify".startswith(arg):
                return True
            skip = arg in ("--message", "--file")
        elif arg.startswith("-") and sub == "commit":
            for i, flag in enumerate(arg[1:], 1):
                if flag == "n":
                    return True
                if flag in COMMIT_VALUE_FLAGS:
                    skip = i == len(arg) - 1  # 値が次の語にある
                    break
    return False


def _check_gh(args: list[str]) -> str | None:
    if "--help" in args or "-h" in args:
        return None
    args = _skip_options(args, GH_VALUE_OPTIONS)
    if not args:
        return None
    group, rest = args[0], args[1:]
    if group in GH_READ_GROUPS:
        return None
    if group == "api":
        writes = _api_writes(rest)
    else:
        verb = _skip_options(rest, GH_VALUE_OPTIONS)[:1]
        writes = bool(verb) and verb[0] not in GH_READ_VERBS
    if not writes:
        return None
    return "gh で GitHub に書き込む操作はできません（一覧・表示などの読み取りはできます）。"


def _api_writes(args: list[str]) -> bool:
    method = None
    for i, arg in enumerate(args):
        if arg in ("-X", "--method"):
            method = args[i + 1] if i + 1 < len(args) else None
        elif arg.startswith("--method="):
            method = arg.partition("=")[2]
        elif arg.startswith("-X"):
            method = arg[2:].removeprefix("=")
    if "graphql" in args:  # 読み取りも POST なので、中身で見分ける
        return any("mutation" in arg for arg in args)
    if method is not None:
        return method.upper() not in ("GET", "HEAD")
    return any(
        arg == option
        or arg.startswith(f"{option}=")
        or (len(option) == 2 and arg.startswith(option))
        for arg in args
        for option in GH_BODY_OPTIONS
    )
