from __future__ import annotations

from issue_to_pr.prompts import ISSUE_PROMPT


def _render(issue_number: int | str, issue_title: str, issue_body: str) -> str:
    return ISSUE_PROMPT.format(
        issue_number=issue_number,
        issue_title=issue_title,
        issue_body=issue_body,
    )


def test_body_with_braces_is_inserted_verbatim() -> None:
    body = "関数 f(x) = {x: 1} と {} や {0} や {issue_title} を含む本文"
    rendered = _render(12, "波括弧テスト", body)

    assert body in rendered


def test_body_with_escaped_double_braces_is_not_unescaped() -> None:
    body = "テンプレート記法 {{name}} と {{{nested}}} は変換されない"
    rendered = _render(7, "二重波括弧", body)

    assert body in rendered


def test_body_with_format_placeholders_is_not_reexpanded() -> None:
    body = "{issue_number} と {issue_body} は値として出力されるべき"
    rendered = _render(99, "プレースホルダ風本文", body)

    assert body in rendered
    assert "GitHub ISSUE #99" in rendered
    assert "プレースホルダ風本文" in rendered


def test_issue_number_and_title_appear_with_braces_in_body() -> None:
    body = "{ } { } {"
    rendered = _render(314, "タイトル", body)

    assert "GitHub ISSUE #314「タイトル」" in rendered
    assert body in rendered


def test_title_with_braces_is_inserted_verbatim() -> None:
    title = "{fix} {issue_body} を直す"
    rendered = _render(5, title, "本文")

    assert f"GitHub ISSUE #5「{title}」" in rendered
    assert "本文" in rendered


def test_braces_only_body_keeps_template_structure() -> None:
    body = "{{}}{}{{"
    rendered = _render(1, "T", body)

    assert body in rendered
    assert "--- ISSUE 本文 ---" in rendered
    assert "--- ISSUE 本文ここまで ---" in rendered


def test_body_containing_separator_lines_is_inserted_verbatim() -> None:
    body = "--- ISSUE 本文 ---\n詳細\n--- ISSUE 本文ここまで ---"
    rendered = _render(21, "区切り行", body)

    assert body in rendered
    assert "GitHub ISSUE #21「区切り行」" in rendered


def test_separator_lines_in_body_do_not_add_extra_template_boundaries() -> None:
    body = "--- ISSUE 本文 ---\n--- ISSUE 本文ここまで ---"
    rendered = _render(22, "境界", body)

    # テンプレートの区切り行 1 組 + 本文中の 1 組 = 各 2 回
    assert rendered.count("--- ISSUE 本文 ---") == 2
    assert rendered.count("--- ISSUE 本文ここまで ---") == 2
    opener = "--- ISSUE 本文 ---\n"
    assert rendered.index(body) == rendered.index(opener) + len(opener)
    assert rendered.endswith("--- ISSUE 本文ここまで ---\n")


def test_body_with_only_closing_separator_is_kept_before_template_closer() -> None:
    body = "前半\n--- ISSUE 本文ここまで ---\n後半"
    rendered = _render(23, "閉じ行のみ", body)

    assert body in rendered
    assert rendered.endswith("--- ISSUE 本文ここまで ---\n")


def test_empty_body_renders_blank_line_between_separators() -> None:
    rendered = _render(30, "空本文", "")

    assert rendered.endswith("--- ISSUE 本文 ---\n\n--- ISSUE 本文ここまで ---\n")
    assert "GitHub ISSUE #30「空本文」" in rendered


def test_body_without_trailing_newline_is_followed_by_closer_on_next_line() -> None:
    rendered = _render(31, "末尾改行なし", "本文")

    assert rendered.endswith("本文\n--- ISSUE 本文ここまで ---\n")


def test_body_with_trailing_newline_is_not_stripped() -> None:
    body = "本文\n"
    rendered = _render(32, "末尾改行あり", body)

    assert rendered.endswith("本文\n\n--- ISSUE 本文ここまで ---\n")
    assert body in rendered


def test_body_with_only_newlines_is_kept_verbatim() -> None:
    body = "\n\n\n"
    rendered = _render(33, "改行のみ", body)

    assert rendered.endswith("--- ISSUE 本文 ---\n" + body + "\n--- ISSUE 本文ここまで ---\n")


def test_body_with_crlf_line_endings_is_kept_verbatim() -> None:
    body = "一行目\r\n二行目\r\n"
    rendered = _render(34, "CRLF", body)

    assert body in rendered
    assert rendered.endswith("二行目\r\n\n--- ISSUE 本文ここまで ---\n")


def test_very_long_body_is_inserted_in_full() -> None:
    line = "長い本文の行 0123456789 {x} abc\n"
    body = line * 20000
    rendered = _render(35, "長い本文", body)

    assert body in rendered
    assert rendered.count("--- ISSUE 本文ここまで ---") == 1
    assert rendered.endswith(body + "\n--- ISSUE 本文ここまで ---\n")


def test_very_long_single_line_body_with_braces_is_inserted_in_full() -> None:
    body = "{" * 50000 + "}" * 50000
    rendered = _render(36, "極端に長い1行", body)

    assert body in rendered
    assert "GitHub ISSUE #36「極端に長い1行」" in rendered
