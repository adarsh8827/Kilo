"""CLI chat line parsing: fuzzy built-ins, slash verbs, mode names."""

from main import (
    _chat_handle_line,
    _fuzzy_builtin_word,
    _fuzzy_menu_choice,
    _fuzzy_on_off,
    _resolve_cli_mode,
    _slash_verb_and_rest,
)


def test_fuzzy_builtin_typo_help() -> None:
    canon, _hint = _fuzzy_builtin_word("hlp")
    assert canon == "help"


def test_fuzzy_builtin_typo_exit() -> None:
    canon, _hint = _fuzzy_builtin_word("exsit")
    assert canon == "exit"


def test_fuzzy_builtin_skips_slash() -> None:
    assert _fuzzy_builtin_word("/hlp") == (None, None)


def test_fuzzy_builtin_skips_long_sentence() -> None:
    assert _fuzzy_builtin_word("help me find foo") == (None, None)


def test_slash_typo_modem() -> None:
    verb, rest, _h = _slash_verb_and_rest("/modem vector_rag")
    assert verb == "/mode"
    assert rest == "vector_rag"


def test_resolve_mode_typo() -> None:
    m, _hint = _resolve_cli_mode("vectro_rag")
    assert m == "vector_rag"


def test_fuzzy_on_off() -> None:
    v, _h = _fuzzy_on_off("oen")
    assert v == "on"


def test_fuzzy_menu_back_typo() -> None:
    k, _h = _fuzzy_menu_choice("bac")
    assert k == "0"


def test_chat_handle_line_mode_typo_sets_mode() -> None:
    mode, use_llm, stream, q = _chat_handle_line(
        "/mode vectro_rag", "cpu_first", False, False, "repo", "HEAD"
    )
    assert mode == "vector_rag"
    assert use_llm is False
    assert stream is False
    assert q is None


def test_chat_handle_line_exit_typo() -> None:
    _mode, _ul, _sl, q = _chat_handle_line("exsit", "cpu_first", False, False, "repo", "HEAD")
    assert q == "__exit__"


def test_chat_handle_line_natural_language_unchanged() -> None:
    mode, use_llm, stream, q = _chat_handle_line(
        "who calls ingest_file?", "cpu_first", True, False, "repo", "HEAD"
    )
    assert q == "who calls ingest_file?"
    assert mode == "cpu_first"
