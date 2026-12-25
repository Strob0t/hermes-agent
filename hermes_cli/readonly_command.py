"""Read-only check for a shell command text: the terminal guard of a read-only child (goal verifier).

Permit, do not forbid: the text is split as bash splits it, and each command must be in ``_COMMANDS`` (or have its
own rule) with options that are in its table. An unknown command, option or shell form is refused, an abbreviated
long option too, because ``--outp=x`` is ``--output=x`` for GNU programs and git.

A text check has limits. It cannot see what the names stand for (an alias, a shell function, another ``PATH``), nor
a program that a config file starts (``diff.external``, ``textconv`` and ``core.fsmonitor`` of git, ``.sqliterc``,
``RIPGREP_CONFIG_PATH``), nor side effects of a read (git refreshes its index, sqlite creates a missing database
file or recovers a journal). A sandbox is the only full protection.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Optional


# --- shell words -----------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class _Word:
    text: str
    plain: bool = True  # no quote and no backslash
    glob: bool = False  # has an unquoted glob character
    glob_first: bool = False  # ... as its first character: it can expand to an option
    status: bool = False  # has ``$?``, which only ``echo`` may get


_REDIRECT_RE = re.compile(r"(?:(?:[12]?>>?|&>>?)[ \t]*/dev/null|[12]?>&[12])(?=[ \t\n;&|]|$)")
_SEPARATOR_RE = re.compile(r"&&|\|\||\||;|\n")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class _Refused(Exception):
    """The text has a form that this module does not read as bash does."""


def _dollar(text: str, i: int, quoted: bool) -> bool:
    """Read the ``$`` at ``i``: True for ``$?``, False for a literal ``$``. Each other expansion is refused."""
    after = text[i + 1:i + 2]
    if after == "?":
        return True
    if quoted and after in ('"', " ", "|", ")"):
        return False
    raise _Refused


def _double_quoted(text: str, start: int) -> tuple[str, int, bool]:
    """The value of the double-quoted part after ``start``, the index after its closing quote, and if it has
    ``$?``. Bash keeps a ``$`` before ``"``, a space, ``|`` or ``)`` as it is."""
    out, i, status = [], start, False
    while i < len(text):
        char = text[i]
        if char == '"':
            return "".join(out), i + 1, status
        if char == "`":
            raise _Refused
        if char == "$" and _dollar(text, i, quoted=True):
            out.append("$?")
            status, i = True, i + 2
            continue
        if char == "\\" and text[i + 1:i + 2] in ("$", "`", '"', "\\", "\n"):
            if text[i + 1] == "\n":
                raise _Refused
            i += 1
            char = text[i]
        out.append(char)
        i += 1
    raise _Refused


def _word(text: str, start: int) -> tuple[_Word, int]:
    """Read the word at ``start``. Each character that starts an expansion or a compound command is refused."""
    out: list[str] = []
    plain, glob, glob_first, status, i = True, False, False, False, start
    while i < len(text) and text[i] not in " \t\n;&|<>":
        char = text[i]
        if char == "$" and _dollar(text, i, quoted=False):
            out.append("$?")
            plain, status, i = False, True, i + 2
            continue
        if char in "`(){}" or (i == start and char == "#"):
            raise _Refused
        if char == "~" and i == start and text[i + 1:i + 2] not in ("", "/", " ", "\t", "\n"):
            raise _Refused
        if char == "'":
            end = text.find("'", i + 1)
            if end < 0:
                raise _Refused
            out.append(text[i + 1:end])
            plain, i = False, end + 1
        elif char == '"':
            value, i, has_status = _double_quoted(text, i + 1)
            out.append(value)
            plain, status = False, status or has_status
        elif char == "\\":
            if text[i + 1:i + 2] in ("", "\n"):
                raise _Refused
            out.append(text[i + 1])
            plain, i = False, i + 2
        else:
            if char in "*?[":
                # ``""*`` starts with the glob too: compare the value, not the position.
                glob, glob_first = True, glob_first or not "".join(out)
            out.append(char)
            i += 1
    return _Word("".join(out), plain, glob, glob_first, status), i


def _input_redirect(command: str, i: int) -> int:
    """The index after ``< word`` at ``i``. ``<`` must be at the start or after a blank, and the word is a plain
    file: not empty, no glob, no ``$?``, and no ``/dev/`` path other than ``/dev/null`` (``/dev/tcp/...`` opens a
    network connection)."""
    if (i and command[i - 1] not in " \t") or command[i + 1:i + 2] in ("<", ">", "&", "("):
        raise _Refused
    i += 1
    while command[i:i + 1] in (" ", "\t"):
        i += 1
    word, end = _word(command, i)
    if end == i or not word.text or word.glob or word.status:
        raise _Refused
    if "/dev/" in f"/{word.text}" and word.text != "/dev/null":
        raise _Refused
    return end


@dataclass(frozen=True)
class _Command:
    words: list[_Word]
    stdin: bool  # has ``< file``


def _split(command: str) -> list[_Command]:
    """The simple commands of the text. Only ``&& || | ;`` and a new line join commands; the only redirections
    are the ones to ``/dev/null``, between stdout and stderr, and ``< file``."""
    commands: list[_Command] = []
    words: list[_Word] = []
    before, stdin, i = "\n", False, 0
    while i <= len(command):
        rest = command[i:i + 1]
        if rest and rest in " \t":
            i += 1
            continue
        if redirect := _REDIRECT_RE.match(command, i):
            i = redirect.end()
            continue
        separator = _SEPARATOR_RE.match(command, i)
        if rest == "<":
            i, stdin = _input_redirect(command, i), True
            continue
        if rest and not separator:
            if rest in "&>":
                raise _Refused
            word, i = _word(command, i)
            words.append(word)
            continue
        after = separator.group() if separator else "\n"
        if words:
            commands.append(_Command(words, stdin))
        elif before not in ("\n", ";") or after != "\n" or stdin:
            raise _Refused
        words, before, stdin = [], after, False
        i = separator.end() if separator else i + 1
    return commands


# --- options ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class _Options:
    """The permitted options of a command.

    ``flags`` and ``values`` are short options; a value is the rest of the word or the next word. ``attached`` are
    short options with an optional value in the same word. ``long`` has no value, ``long_opt`` only ``=value``,
    ``long_val`` ``=value`` or the next word, ``long_pair`` the next 2 words. ``harmless``: no option of the program
    (also none outside this table) writes or starts a program, so a glob that expands to an option is no risk.
    """
    flags: str = ""
    values: str = ""
    attached: str = ""
    long: frozenset[str] = frozenset()
    long_opt: frozenset[str] = frozenset()
    long_val: frozenset[str] = frozenset()
    long_pair: frozenset[str] = frozenset()
    max_operands: Optional[int] = None
    harmless: bool = False
    options_first: bool = False  # an option after an operand is an operand for some versions


def _opts(flags: str = "", values: str = "", *, long: str = "", opt: str = "", val: str = "", pair: str = "",
          attached: str = "", max_operands: Optional[int] = None, harmless: bool = False,
          options_first: bool = False) -> _Options:
    return _Options(flags, values, attached, frozenset(long.split()), frozenset(opt.split()), frozenset(val.split()),
                    frozenset(pair.split()), max_operands, harmless, options_first)


def _long_option_values(text: str, options: _Options) -> Optional[int]:
    """How many of the next words the long option takes, None if it is not permitted."""
    name, has_value, _ = text[2:].partition("=")
    if name in options.long_opt:
        return 0
    if name in options.long_val:
        return 0 if has_value else 1
    if has_value:
        return None
    if name in options.long_pair:
        return 2
    return 0 if name in options.long else None


def _short_option_values(text: str, options: _Options) -> Optional[int]:
    for index, letter in enumerate(text[1:], start=1):
        if letter in options.attached:
            return 0
        if letter in options.values:
            return 0 if text[index + 1:] else 1
        if letter not in options.flags:
            return None
    return 0


def _operands(words: list[_Word], options: _Options) -> Optional[list[_Word]]:
    """The operands of a command whose options are all permitted, else None."""
    operands: list[_Word] = []
    i, options_end = 0, False
    while i < len(words):
        word = words[i]
        i += 1
        if word.glob_first and not options_end and not options.harmless:
            return None
        if options_end or word.text == "-" or not word.text.startswith("-"):
            operands.append(word)
            continue
        if word.text == "--":
            options_end = True
            continue
        if (word.glob and not options.harmless) or (options.options_first and operands):
            return None
        read = _long_option_values if word.text.startswith("--") else _short_option_values
        count = read(word.text, options)
        if count is None or i + count > len(words):
            return None
        if not options.harmless and any(w.text.startswith("-") or w.glob for w in words[i:i + count]):
            return None
        i += count
    if options.max_operands is not None:
        if len(operands) > options.max_operands or any(word.glob for word in operands):
            return None
    return operands


# --- plain commands --------------------------------------------------------------------------------------------

_DIGITS = "0123456789"
_GREP = _opts(
    "abcEFGhHiIlLnoPqrRsTUvVwxyzZ" + _DIGITS, "ABCdDefm", harmless=True,
    long="basic-regexp byte-offset count dereference-recursive extended-regexp files-with-matches "
         "files-without-match fixed-strings ignore-case initial-tab invert-match line-number line-regexp no-filename "
         "no-ignore-case no-messages null null-data only-matching perl-regexp quiet recursive silent text "
         "with-filename word-regexp",
    opt="color colour",
    val="after-context before-context binary-files context devices directories exclude exclude-dir exclude-from file "
        "include label max-count regexp")

_COMMANDS: dict[str, _Options] = {
    "basename": _opts("az", "s", long="multiple zero", val="suffix", harmless=True),
    "cat": _opts("AbeEnstTuv", harmless=True,
                 long="number number-nonblank show-all show-ends show-nonprinting show-tabs squeeze-blank"),
    "cmp": _opts("bls", "in", long="print-bytes quiet silent verbose", val="bytes ignore-initial", harmless=True),
    "column": _opts("etxJ", "cdHNRs", long="fillrows json table",
                    val="output-width separator table-columns table-hide table-right"),
    "cut": _opts("nsz", "bcdf", long="complement only-delimited zero-terminated",
                 val="bytes characters delimiter fields output-delimiter", harmless=True),
    "df": _opts("ahHiklPT", "Btx", long="all human-readable inodes local no-sync portability print-type si total",
                opt="output", val="block-size exclude-type type", harmless=True),
    "diff": _opts(
        "abBcdeEiNnpqrstTuwyZ", "CFILUWx" + "S",
        long="brief ed expand-tabs ignore-all-space ignore-blank-lines ignore-case ignore-space-change "
             "ignore-tab-expansion ignore-trailing-space left-column minimal new-file no-dereference normal rcs "
             "recursive report-identical-files show-c-function side-by-side strip-trailing-cr "
             "suppress-common-lines text unidirectional-new-file",
        opt="color context unified", val="exclude ignore-matching-lines label starting-file width"),
    "dirname": _opts("z", long="zero", harmless=True),
    "du": _opts("0abcDhHklLmPsSx", "BdtX", harmless=True,
                long="all apparent-size bytes count-links dereference human-readable no-dereference null "
                     "one-file-system separate-dirs si summarize total",
                opt="time", val="block-size exclude exclude-from max-depth threshold time-style"),
    "egrep": _GREP,
    "false": _opts(max_operands=0),
    "fgrep": _GREP,
    "file": _opts("0bEhikLNnrsv", "eF",
                  long="brief dereference keep-going mime mime-encoding mime-type no-buffer no-dereference no-pad "
                       "print0 raw special-files version", val="exclude separator"),
    "grep": _GREP,
    "head": _opts("qvz" + _DIGITS, "cn", long="quiet silent verbose zero-terminated", val="bytes lines",
                  harmless=True),
    "jq": _opts("aCcejMnRrSs", harmless=True,
                long="args ascii-output color-output compact-output exit-status join-output jsonargs "
                     "monochrome-output null-input raw-input raw-output raw-output0 seq slurp sort-keys stream tab",
                val="indent", pair="arg argjson rawfile slurpfile"),
    "ls": _opts("1aAbBcCdfFgGhHiklLmnNopqQrRsStuUvxXZ", "ITw", harmless=True,
                long="all almost-all author dereference directory escape file-type full-time group-directories-first "
                     "human-readable ignore-backups inode kibibytes literal no-group numeric-uid-gid quote-name "
                     "recursive reverse si size zero",
                opt="classify color hyperlink", val="block-size format hide ignore indicator-style quoting-style sort "
                                                    "tabsize time time-style width"),
    "nl": _opts("p", "bdfhilnsvw", harmless=True, long="no-renumber",
                val="body-numbering footer-numbering header-numbering line-increment number-format number-separator "
                    "number-width section-delimiter starting-line-number"),
    "pwd": _opts("LP", long="logical physical", max_operands=0),
    "readlink": _opts("efmnqsvz", harmless=True,
                      long="canonicalize canonicalize-existing canonicalize-missing no-newline quiet silent verbose "
                           "zero"),
    "realpath": _opts("eLmPqsz", harmless=True,
                      long="canonicalize-existing canonicalize-missing logical no-symlinks physical quiet strip zero",
                      val="relative-base relative-to"),
    "rg": _opts(
        "abcFHhIiLlNnoPpqSsUuVvwx.0", "ABCEefgjMmrtTd",
        long="auto-hybrid-regex block-buffered byte-offset case-sensitive column count count-matches crlf files "
             "files-with-matches files-without-match fixed-strings follow glob-case-insensitive heading hidden "
             "ignore-case include-zero invert-match json line-buffered line-number line-regexp max-columns-preview "
             "multiline multiline-dotall no-config no-filename no-heading no-ignore no-ignore-dot no-ignore-exclude "
             "no-ignore-files no-ignore-global no-ignore-parent no-ignore-vcs no-line-number no-messages no-pre "
             "no-require-git null null-data one-file-system only-matching passthru pcre2 pretty quiet smart-case "
             "stats text trim type-list unrestricted version vimgrep with-filename word-regexp",
        val="after-context before-context color colors context context-separator encoding engine "
            "field-context-separator field-match-separator file glob iglob ignore-file max-columns max-count "
            "max-depth max-filesize path-separator regexp replace sort sortr threads type type-add type-clear "
            "type-not"),
    "sort": _opts("bcCdfghiMmnRrsuVz", "kSt",
                  long="debug dictionary-order general-numeric-sort human-numeric-sort ignore-case "
                       "ignore-leading-blanks ignore-nonprinting merge month-sort numeric-sort random-sort reverse "
                       "stable unique version-sort zero-terminated",
                  opt="check", val="batch-size buffer-size field-separator key parallel sort"),
    "stat": _opts("fLt", "c", long="dereference file-system terse", opt="cached printf", val="format", harmless=True),
    "tac": _opts("br", "s", long="before regex", val="separator", harmless=True),
    "tail": _opts("qvz" + _DIGITS, "cn", long="quiet silent verbose zero-terminated", val="bytes lines",
                  harmless=True),
    "tr": _opts("cCdst", long="complement delete squeeze-repeats truncate-set1", max_operands=2),
    "true": _opts(max_operands=0),
    "uniq": _opts("cdDiuz", "fsw", long="count ignore-case repeated unique zero-terminated", opt="all-repeated group",
                  val="check-chars skip-chars skip-fields", max_operands=1, options_first=True),
    "wc": _opts("clLmw", long="bytes chars lines max-line-length words", opt="total", harmless=True),
    "which": _opts("a", long="all"),
    "whoami": _opts(max_operands=0),
}


# --- git -------------------------------------------------------------------------------------------------------

_DIFF_FLAGS = "abmpqRsuwWz"
_DIFF_LONG = (
    "binary cached check compact-summary cumulative exit-code find-copies-harder first-parent full-index "
    "function-context histogram ignore-all-space ignore-blank-lines ignore-cr-at-eol ignore-space-at-eol "
    "ignore-space-change indent-heuristic irreversible-delete merge-base minimal name-only name-status no-color "
    "no-color-moved no-ext-diff no-index no-patch no-prefix no-relative no-rename-empty no-renames no-textconv "
    "numstat patch patch-with-raw patch-with-stat patience pickaxe-all pickaxe-regex quiet raw shortstat staged "
    "summary text")
_DIFF_OPT = ("abbrev break-rewrites color color-moved color-words dirstat find-copies find-renames "
             "ignore-submodules relative stat submodule word-diff")
_DIFF_VAL = ("anchored diff-algorithm diff-filter dst-prefix inter-hunk-context line-prefix src-prefix unified "
             "word-diff-regex ws-error-highlight")
_LOG_LONG = (
    "abbrev-commit all all-match author-date-order boundary cc cherry cherry-mark cherry-pick children count "
    "date-order dense do-walk extended-regexp fixed-strings follow full-diff full-history graph invert-grep "
    "left-only left-right log-size merge merges no-abbrev-commit no-decorate no-mailmap no-max-parents no-merges "
    "no-min-parents no-notes not objects oneline parents perl-regexp reflog regexp-ignore-case relative-date "
    "remove-empty reverse right-only show-pulls simplify-by-decoration simplify-merges source sparse timestamp "
    "topo-order use-mailmap walk-reflogs")
_LOG_OPT = "ancestry-path branches decorate format no-walk notes pretty remotes tags"
_LOG_VAL = ("after author before committer date decorate-refs decorate-refs-exclude encoding exclude glob grep "
            "grep-reflog max-age max-count max-parents min-age min-parents since since-as-filter skip until")
_LOG = _opts(_DIFF_FLAGS + "cEFgiPt" + _DIGITS, "GLlnSU", attached="BCM", long=f"{_DIFF_LONG} {_LOG_LONG}",
             opt=f"{_DIFF_OPT} {_LOG_OPT}", val=f"{_DIFF_VAL} {_LOG_VAL}")

_GIT_SUBCOMMANDS: dict[str, _Options] = {
    "blame": _opts("bcefklnpstw", "L", attached="CM",
                   long="first-parent incremental line-porcelain porcelain root score-debug show-email show-name "
                        "show-number show-stats",
                   opt="abbrev", val="date ignore-rev ignore-revs-file since"),
    "cat-file": _opts("epst", long="allow-unknown-type batch-all-objects buffer follow-symlinks unordered",
                      opt="batch batch-check"),
    "describe": _opts(long="all always contains debug exact-match first-parent long tags", opt="abbrev",
                      val="candidates exclude match"),
    "diff": _opts(_DIFF_FLAGS + _DIGITS, "GlSU", attached="BCM", long=_DIFF_LONG, opt=_DIFF_OPT, val=_DIFF_VAL),
    "grep": _opts(
        "acEFGhHiIlLnopPqrvwWz" + _DIGITS, "ABCefm",
        long="all-match and basic-regexp break cached column count exclude-standard extended-regexp "
             "files-with-matches files-without-match fixed-strings full-name function-context heading ignore-case "
             "invert-match line-number name-only no-color no-exclude-standard no-index no-recursive no-textconv not "
             "null only-matching or perl-regexp quiet recursive show-function text untracked word-regexp",
        opt="color", val="after-context before-context context max-count max-depth threads"),
    "log": _LOG,
    "ls-files": _opts("cdfikmostuvz", "xX",
                      long="cached debug deduplicate deleted directory eol error-unmatch exclude-standard full-name "
                           "ignored killed modified no-empty-directory others resolve-undo sparse stage unmerged",
                      opt="abbrev format", val="exclude exclude-from exclude-per-directory with-tree"),
    "ls-tree": _opts("dlrtz", long="full-name full-tree long name-only name-status object-only",
                     opt="abbrev format"),
    "rev-list": _LOG,
    "rev-parse": _opts(
        "q", long="absolute-git-dir all flags git-common-dir git-dir is-bare-repository is-inside-git-dir "
                  "is-inside-work-tree is-shallow-repository no-flags no-revs not quiet revs-only shared-index-path "
                  "show-cdup show-prefix show-superproject-working-tree show-toplevel sq symbolic "
                  "symbolic-full-name verify",
        opt="abbrev-ref branches disambiguate path-format remotes short show-object-format tags",
        val="default exclude git-path glob since until"),
    "shortlog": _opts("cens", attached="w", long="all committer email merges no-merges numbered summary",
                      opt="branches format remotes tags", val="after author before date group since until"),
    "show": _LOG,
    "show-ref": _opts("dqs", long="branches dereference exists head heads quiet tags verify", opt="abbrev hash"),
    "status": _opts("bsvz", attached="u",
                    long="ahead-behind branch long no-ahead-behind no-column no-renames short show-stash verbose",
                    opt="find-renames ignore-submodules ignored porcelain untracked-files"),
}


# ``%G?`` and its siblings start the signature program; git permits ``+``, ``-`` or a space after the percent sign.
_GIT_SIGNATURE_RE = re.compile(r"%[-+ ]?G")


def _git(words: list[_Word]) -> bool:
    """``--no-pager`` is the only global option, 1 time and before the subcommand."""
    if words[:1] and words[0].plain and words[0].text == "--no-pager":
        words = words[1:]
    if not words or not words[0].plain or words[0].text not in _GIT_SUBCOMMANDS:
        return False
    if any(_GIT_SIGNATURE_RE.search(word.text) for word in words):
        return False
    return _operands(words[1:], _GIT_SUBCOMMANDS[words[0].text]) is not None


# --- commands with their own syntax ----------------------------------------------------------------------------

_FIND_START = frozenset({"-H", "-L", "-P"})
_FIND_PLAIN = frozenset(
    "! ( ) , -a -and -daystart -depth -empty -executable -false -follow -ignore_readdir_race -ls -mount -nogroup "
    "-noignore_readdir_race -noleaf -not -nouser -o -or -print -print0 -prune -quit -readable -true -writable "
    "-xdev".split())
_FIND_VALUE = frozenset(
    "-amin -anewer -atime -cmin -cnewer -ctime -fstype -gid -group -ilname -iname -inum -ipath -iregex -iwholename "
    "-links -lname -maxdepth -mindepth -mmin -mtime -name -newer -path -perm -printf -regex -regextype -samefile "
    "-size -type -uid -used -user -wholename -xtype".split())
_FIND_NEWER_RE = re.compile(r"-newer[aBcm][aBcmt]")


def _find(words: list[_Word]) -> bool:
    i = 0
    while i < len(words) and words[i].text in _FIND_START:
        i += 1
    while i < len(words) and not words[i].text.startswith("-") and words[i].text not in _FIND_PLAIN:
        if words[i].glob_first:
            return False
        i += 1
    while i < len(words):
        text = words[i].text
        takes_value = text in _FIND_VALUE or bool(_FIND_NEWER_RE.fullmatch(text))
        if not takes_value and text not in _FIND_PLAIN:
            return False
        step = 2 if takes_value else 1
        if i + step > len(words) or any(word.glob for word in words[i:i + step]):
            return False
        i += step
    return True


_DATE = _opts("Ru", "dr", attached="I", long="rfc-email universal utc", opt="iso-8601", val="date reference rfc-3339",
              max_operands=1)


def _date(words: list[_Word]) -> bool:
    operands = _operands(words, _DATE)
    return operands is not None and all(word.text.startswith("+") for word in operands)


# Not ``-v`` and ``-R``: bash evaluates an array subscript in their operand.
_TEST_UNARY = frozenset("-b -c -d -e -f -G -g -h -k -L -N -n -O -p -r -S -s -t -u -w -x -z".split())
_TEST_BINARY = frozenset("= == != -eq -ne -lt -le -gt -ge -nt -ot -ef".split())


def _test(words: list[_Word]) -> bool:
    texts = [word.text for word in words]
    if any(word.glob for word in words):
        return False
    if texts[:1] == ["!"]:
        texts = texts[1:]
    if len(texts) == 3:
        return texts[1] in _TEST_BINARY
    if len(texts) == 2:
        return texts[0] in _TEST_UNARY
    return len(texts) == 1


def _bracket(words: list[_Word]) -> bool:
    return bool(words) and words[-1].text == "]" and _test(words[:-1])


_PRINTF_ASSIGN_RE = re.compile(r"%[^A-Za-z%]*[hlLjzt]*n")


def _printf(words: list[_Word]) -> bool:
    """``-v`` and ``%n`` set a shell variable, which stays for the next command."""
    return (bool(words) and not words[0].text.startswith("-") and not any(word.glob for word in words)
            and not _PRINTF_ASSIGN_RE.search(words[0].text))


def _python(words: list[_Word]) -> bool:
    return [word.text for word in words] in (["--version"], ["-V"])


_SQLITE_FLAGS = frozenset("ascii batch box column csv header html json line list markdown noheader quote readonly safe "
                          "table tabs".split())
_SQLITE_VALUES = frozenset({"nullvalue", "separator"})
# A string, a quoted name ("x", `x`, [x]), a comment sign, or 1 other character.
_SQL_TOKEN_RE = re.compile(
    r"""(?P<string>'(?:[^']|'')*')|(?P<name>"(?:[^"]|"")*"|`(?:[^`]|``)*`|\[[^\]]*\]|[^\W\d]\w*)"""
    r"""|(?P<bad>--|/\*|['"`\[])|(?P<number>\d\w*)|(?P<other>.)""", re.DOTALL)
_SQL_WRITE_WORDS = frozenset("alter analyze attach begin commit create delete detach drop insert into pragma reindex "
                             "release rollback savepoint update vacuum".split())
_SQL_BEFORE_PAREN = frozenset(
    # keywords
    "all and any as between by case distinct else except exists filter from having in intersect is join limit "
    "materialized not offset on or over partition select then union using values when where "
    # functions that only calculate, and read-only table functions
    "abs avg cast char coalesce concat concat_ws count cume_dist date datetime dense_rank first_value format glob "
    "group_concat hex ifnull iif instr json json_array json_array_length json_each json_extract json_group_array "
    "json_group_object json_object json_quote json_tree json_type json_valid julianday lag last_value lead length like "
    "lower ltrim max min nth_value ntile nullif octet_length percent_rank pragma_foreign_key_list pragma_index_info "
    "pragma_index_list pragma_index_xinfo pragma_table_info pragma_table_list pragma_table_xinfo printf quote random "
    "rank replace round row_number rtrim sign strftime string_agg substr substring sum time timediff total trim "
    "typeof unicode unixepoch upper".split())


def _in_with_clause(tokens: list[tuple[Optional[str], str]], index: int) -> bool:
    """True if the token at ``index`` is outside parentheses and before the main SELECT of a WITH statement."""
    if tokens[0][1].lower() != "with":
        return False
    depth = 0
    for _, token in tokens[1:index]:
        depth += {"(": 1, ")": -1}.get(token, 0)
        if depth == 0 and token.lower() == "select":
            return False
    return depth == 0


def _cte_columns(tokens: list[tuple[Optional[str], str]], index: int) -> bool:
    """True if the name at ``index`` starts ``name ( column [, column]* ) as [not] [materialized] (`` after
    ``with``, ``recursive`` or ``,`` of the WITH clause: a CTE with a column list, not a function call."""
    if index == 0 or tokens[index - 1][1].lower() not in ("with", "recursive", ","):
        return False
    if not _in_with_clause(tokens, index):
        return False
    i = index + 2
    while i + 1 < len(tokens) and tokens[i][0] == "name" and tokens[i + 1] == ("other", ","):
        i += 2
    if i + 1 >= len(tokens) or tokens[i][0] != "name" or tokens[i + 1] != ("other", ")"):
        return False
    rest = [token.lower() for _, token in tokens[i + 2:i + 6]]
    if rest[:1] != ["as"]:
        return False
    rest = rest[1:]
    for optional in ("not", "materialized"):
        if rest[:1] == [optional]:
            rest = rest[1:]
    return rest[:1] == ["("]


def _sql_is_one_select(sql: str) -> bool:
    """1 statement, SELECT or WITH ... SELECT, no comment, and only known functions."""
    tokens = [(match.lastgroup, match.group()) for match in _SQL_TOKEN_RE.finditer(sql)
              if not match.group().isspace()]
    while tokens and tokens[-1][1] == ";":
        tokens.pop()
    if not tokens or tokens[0][1].lower() not in ("select", "with"):
        return False
    for index, (kind, token) in enumerate(tokens):
        if kind == "bad" or token == ";":
            return False
        name = token.strip('"`[]').lower()
        before_paren = tokens[index + 1:index + 2] == [("other", "(")]
        if kind == "name" and token[0] not in '"`[':
            if name in _SQL_WRITE_WORDS or (name == "replace" and not before_paren):
                return False
        if before_paren and (kind == "string" or (kind == "name" and name not in _SQL_BEFORE_PAREN
                                                  and not _cte_columns(tokens, index))):
            return False
    return True


# The dot commands of the sqlite3 shell that only list the schema; each other dot command is refused.
_SQLITE_DOT_RE = re.compile(r"\.(?:tables|schema|indexes)(?: [A-Za-z0-9_]+)?")


def _sqlite_reads(operand: str) -> bool:
    return bool(_SQLITE_DOT_RE.fullmatch(operand)) or _sql_is_one_select(operand)


def _sqlite3(words: list[_Word]) -> bool:
    operands: list[str] = []
    i = 0
    while i < len(words):
        word = words[i]
        i += 1
        if word.glob:
            return False
        if not word.text.startswith("-"):
            operands.append(word.text)
            continue
        name = word.text[2:] if word.text.startswith("--") else word.text[1:]
        if name in _SQLITE_VALUES:
            if i >= len(words) or words[i].text.startswith("-") or words[i].glob:
                return False
            i += 1
        elif name not in _SQLITE_FLAGS:
            return False
    # ``|cmd`` as the database name starts a program in some shells of sqlite.
    return len(operands) == 2 and bool(operands[0]) and operands[0][0] not in "|." and _sqlite_reads(operands[1])


_RULES: dict[str, Callable[[list[_Word]], bool]] = {
    "[": _bracket, "date": _date, "echo": lambda words: True, "find": _find, "git": _git, "printf": _printf,
    "python": _python, "python3": _python, "sqlite3": _sqlite3, "test": _test,
}


def command_is_read_only(command: str) -> bool:
    """True only if each command of the text is known to read. All that is not understood gives False."""
    if _CONTROL_RE.search(command):
        return False
    try:
        commands = _split(command)
    except _Refused:
        return False
    for simple in commands:
        name, args = simple.words[0], simple.words[1:]
        if not name.plain or (name.text != "echo" and any(word.status for word in args)):
            return False
        if rule := _RULES.get(name.text):
            # ``< file`` only for a plain command: ``sqlite3`` and ``python`` run what they read from stdin.
            if simple.stdin or not rule(args):
                return False
        elif name.text not in _COMMANDS or _operands(args, _COMMANDS[name.text]) is None:
            return False
    return bool(commands)
