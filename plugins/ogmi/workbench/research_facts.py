"""Keep only measured fields from tool outputs and from blind-review evidence."""

import csv
import io
import json
import re
import tokenize

from .review_files import PRIVATE
from .text import SECRET, UUID
from .window_history import PRIVATE_NAME, export_text

# Generic "number anywhere" extraction can leak phone numbers, keys, identifiers and opinions.
_FIELD = (
    r"(?:accuracy|acc|score|precision|recall|f1|pass(?:ed|_rate)?|fail(?:ed|ures?)?|errors?|"
    r"attempts?|success(?:es|ful)?|succeeded|time(?:d_out|outs?)|retries|requests?|"
    r"(?:success|fail(?:ure)?|error|timeout|completion|recall|accuracy|pass)_(?:rate|count)|"
    r"(?:num|total)_(?:attempts|samples|requests|items|errors|successes|timeouts)|"
    r"成功(?:数|率)?|尝试(?:数|次数)?|超时(?:数|次数|率)?|失败(?:数|率)?|重试次数|请求数|"
    r"latency|throughput|speed|tps|tokens?/s|tokens?_per_second|tok/s|ttft|tpot|p\d\d|"
    r"ms|time|elapsed|duration|count|n|total|correct|incorrect|step|epoch|loss|temperature|seed|"
    r"max_tokens|samples?|batch(?:_size)?|context(?:_length)?|peak_memory|memory|vram|"
    r"model|quant(?:ization)?|hardware|device|gpu|cpu|dtype|exit[_ ]code|"
    r"准确率|正确率|错误率|吞吐量?|耗时|首字延迟|延迟|显存|样本数|通过|失败|退出码)"
    r"(?:_ms|_s|_gb|_mb|_pct|_mean|_p\d\d)?"
)
_VALUE = (
    r"(?:[+-]?\d{1,9}(?:\.\d{1,12})?(?:e[+-]?\d{1,2})?(?:%|ms|s|GB|MB)?|"
    r"(?:Q[234568]|int[48]|bf16|fp(?:4|8|16|32)|cuda|cpu|rocm|vulkan)(?:_[A-Z0-9][A-Z0-9_]{0,3})?|"
    r"Qwen\d(?:\.\d)?(?:-\d{1,3}B)?(?:-A\d{1,3}B)?)"
)
_PAIR = re.compile(
    r"""(?i)(?<![\w.-])["']?(""" + _FIELD + r""")["']?\s*[=:：]\s*["']?(""" + _VALUE + r""")(?![\w.-])"""
)
_COLUMN = re.compile(_FIELD, re.I)
_CELL = re.compile(_VALUE, re.I)
_RESULT = re.compile(
    r"(?i)\b\d{1,7} (?:passed|failed|skipped|errors?)\b|\bRan \d{1,7} tests? in [\d.]{1,10}s\b|\b(?:out of memory|timeout|AssertionError)\b|Process exited with code -?\d{1,5}\b"
)
_CREDENTIAL_NAME = r"(?:passw(?:or)?d|tokens?\b|api[_-]?key|auth(?:orization)?\b|private[_-]?key|secret|cookies?|credential|bearer|密钥|令牌|口令|密码)"
_CREDENTIAL = re.compile(
    _CREDENTIAL_NAME
    + r"""["']?\s*(?:[:=：]\s*|\s+)(?:(?:basic|bearer)\s+)?(?:"[^"\n]*"|'[^'\n]*'|[^,;\s，；。}]+)""",
    re.I,
)
_TYPED_SECRET = re.compile("(" + _CREDENTIAL_NAME + r")[ \t]*:[\w.\[\]| ,]{1,96}=", re.I)
_HIDDEN = re.compile(
    r"(?is)<(?:thinking|analysis|reasoning|system|developer|environment_context|tool_call)\b[^>]*>.*?(?:</(?:thinking|analysis|reasoning|system|developer|environment_context|tool_call)>|\Z)"
)
_PRIVATE_COLUMN = re.compile(
    r"(?i)pass(?:w(?:or)?d|phrase)|auth|secret|token(?:$|[_-](?:key|id))|api[_-]?key|email|"
    r"cookie|credential|phone|(?:user|customer|account)[_-]?(?:name|id)|密钥|凭据|口令|密码|姓名|邮箱|电话"
)


def clean_fields(value):
    value = re.sub(r"~/[^\s，。；、，；)\]>]+", "〔远端路径已省略〕", value)
    return _CREDENTIAL.sub("〔凭据已隐藏〕", _HIDDEN.sub("", value))


def sanitized(value, root):
    return export_text(clean_fields(value), root)


_ROOTS = ("~/",)
_PREFIX_OPTION = re.compile(r"(?<=[:|])(?:" + "|".join(map(re.escape, _ROOTS)) + r")(?=[|)])")


def _review_syntax(token, previous):
    """Allow syntax the prose filters misread. Never exempt entire lines or arbitrary literals."""
    word = token.string
    if token.type == tokenize.NAME:
        if word in ("token", "tokens"):
            return bool(re.match(r"\s+(?:in|for|not|is|if|and|or)\b", token.line[token.end[1] :]))
        return (
            previous == "def"
            and len(word) >= 32
            and re.fullmatch(r"[a-z_][a-z0-9_]+", word)
            and not re.search(r"[a-z0-9]{20,}|\d{8,}", word)
            and not SECRET.search(word)
        )
    if token.type != tokenize.STRING or token.start[0] != token.end[0]:
        return False
    if word[0] in ("'", '"') and word[1:-1] in _ROOTS:
        return True
    # Simple filenames and anchored filename checks only. No path components,
    # escaped slashes, emails, UUIDs or long opaque values.
    return (
        re.fullmatch(
            r"""[rR]?['"](?:[A-Za-z0-9_.?+*|{}()\[\],^-]|\?:|\\[.wd-]){1,150}\\?\.(?:md|txt)['"]""", word
        )
        and not re.search(r"[\w-]{28,}|\d{8,}", word)
        and not (SECRET.search(word) or PRIVATE.search(word) or PRIVATE_NAME.search(word))
    )


def _python_source(value, root):
    # Wrapping the fragment in parentheses ignores indentation jumps at sample
    # boundaries. Tokenization does not parse, import or run project code.
    wrapped = "(\n" + value + "\n)"
    offsets = [0, 0] + [m.end() for m in re.finditer("\n", wrapped)]
    chunks = []
    start = 2
    replacements = {}
    # Only insert markers absent from the original text. If a surrounding
    # secret or hidden block removes a marker, that token stays removed.
    used = set(value)
    free = (n for n in range(0xE000, 0xF900) if chr(n) not in used)

    def protect(offset, text):
        nonlocal start
        key = next(free)
        replacements[key] = text
        chunks.extend((wrapped[start:offset], chr(key)))
        start = offset + len(text)

    previous = ""
    try:
        for token in tokenize.generate_tokens(io.StringIO(wrapped).readline):
            row, col = token.start
            if _review_syntax(token, previous):
                protect(offsets[row] + col, token.string)
            # Protect only complete policy roots in regex alternatives. Apply
            # ordinary redaction to every other character of these literals.
            elif token.type == tokenize.STRING and token.string[:1].lower() == "r":
                for match in _PREFIX_OPTION.finditer(token.string):
                    protect(offsets[row] + col + match.start(), match.group())
            previous = token.string
    except (tokenize.TokenError, SyntaxError, StopIteration):
        pass  # Untokenized tails still go through all the regular privacy filters.
    chunks.append(wrapped[start:-2])
    # A type annotation must not consume the credential match before "=".
    source = _TYPED_SECRET.sub(r"\1 =", "".join(chunks))
    return sanitized(source, root).translate(replacements)


def _csv_data(text, blind):
    table = csv.reader(io.StringIO(text), strict=True)
    header = next(table, [])
    if blind:
        columns = {i: x.strip() for i, x in enumerate(header) if _COLUMN.fullmatch(x.strip())}
        result = []
        for row in table:
            fields = [
                f"{k}={row[i].strip()}"
                for i, k in columns.items()
                if i < len(row) and _CELL.fullmatch(row[i].strip())
            ]
            if fields:
                result.append(", ".join(fields))
        return "\n".join(result)
    keep = [i for i, col in enumerate(header) if not _PRIVATE_COLUMN.search(col)]
    if not keep:
        return ""
    visible = io.StringIO()
    out = csv.writer(visible, lineterminator="\n")
    out.writerow([header[i] for i in keep])
    for row in table:
        if len(row) == len(header):
            out.writerow([row[i] for i in keep])
    return visible.getvalue()


def _json_data(value, blind):
    if isinstance(value, list):
        return [_json_data(v, blind) for v in value if not blind or isinstance(v, (list, dict))]
    if not isinstance(value, dict):
        return None if blind else value
    if not blind:
        return {k: _json_data(v, False) for k, v in value.items() if not _PRIVATE_COLUMN.search(k)}
    result = []
    for k, v in value.items():
        if _PRIVATE_COLUMN.search(k) or re.search(
            r"(?i)analysis|reasoning|notes?|comment|advice|prompt", k
        ):
            continue
        if isinstance(v, (list, dict)):
            result.append(_json_data(v, True))
        elif _COLUMN.fullmatch(k) and _CELL.fullmatch(str(v)):
            result.append({k: v})
    return result


def artifact(text, rel, root, blind):
    suffix = rel.suffix.lower()
    if not blind and suffix in (".py", ".pyi"):
        return _python_source(text, root)
    try:
        if suffix == ".csv":
            text = _csv_data(text, blind)
            return text if blind else sanitized(text, root)
        if suffix in (".json", ".jsonl"):
            rows = text.splitlines() if suffix == ".jsonl" else [text]
            visible = []
            for row in rows:
                try:
                    data = _json_data(json.loads(row), blind)
                except ValueError:
                    continue  # truncated lines must not bypass field filtering
                visible.append(json.dumps(data, ensure_ascii=False))
            text = "\n".join(visible)
    except (csv.Error, RecursionError):
        return ""
    return measurements(text) if blind else sanitized(text, root)


def measurements(text):
    """No arbitrary CSV labels, notes, file names, raw stdout or model language in phase one."""
    if not text:
        return ""
    parts = []
    for line in clean_fields(text).splitlines():
        matches = [f"{name}={value}" for name, value in _PAIR.findall(line)]
        matches.extend(_RESULT.findall(line))
        if matches:
            parts.append(", ".join(matches))
    return "\n".join(parts)


def command_line(command, root):
    """A single familiar local command only. Do not export shell scripts or their payloads."""
    if (
        not command
        or len(command) > 700
        or re.search(r"""[^\w./\\: =%+,-]|(?:^|\s)-(?:c|EncodedCommand)\b""", command, re.I)
    ):
        return ""
    if not re.match(
        r"(?i)^(?:python[0-9.]*|pytest|ruff|node|npm|ctest|cmake|cargo|go|dotnet|nvidia-smi|rocminfo|llama-bench)\b",
        command,
    ):
        return ""
    if SECRET.search(command) or UUID.search(command) or _CREDENTIAL.search(command):
        return ""
    return sanitized(command, root)


def shell_command(p):
    """Return a literal command and working directory, or None if provenance is ambiguous."""
    if p.get("type") == "exec_command_end":
        command = p.get("command")
        if isinstance(command, list) and all(isinstance(x, str) for x in command):
            return " ".join(command), p.get("cwd")
        return None
    if p.get("name") in ("exec", "functions.exec"):
        # New Codex transcripts store the JS transport. Never evaluate JS. Read a single
        # literal native command only, not side effects, serialized responses or helpers.
        body = p.get("input")
        if not isinstance(body, str) or len(body) > 4096 or body.count("tools.exec_command(") != 1:
            return None
        match = re.search(
            r"""tools\.exec_command\(\s*\{\s*["']?cmd["']?\s*:\s*(["'])([^"'\n\\]{1,700})\1\s*[,}]""", body
        )
        if not match:
            return None
        folder = None
        if "workdir" in body:
            wd = re.search(r'workdir"?\s*:\s*("(?:[^"\\]|\\.)*")\s*[,}]', body)
            if not wd:
                return None
            try:
                folder = json.loads(wd[1])
            except ValueError:
                return None
        return match[2], folder
    if p.get("name") in ("write_stdin", "functions.write_stdin"):
        return "", None
    if p.get("name") not in ("exec_command", "functions.exec_command"):
        return None
    try:
        args = json.loads(p["arguments"])
        if isinstance(args, dict) and isinstance(args.get("cmd"), str):
            return args["cmd"], args.get("workdir")
    except (TypeError, ValueError, KeyError, RecursionError):
        pass
    return None


def tool_result(p):
    """Only paired execution events call here. Never parse an output as a new instruction."""
    output = p.get("output") or p.get("aggregated_output") or p.get("stdout")
    code = p.get("exit_code")
    if isinstance(output, list):
        output = "\n".join(
            part["text"]
            for part in output
            if isinstance(part, dict)
            and part.get("type") in ("text", "input_text", "output_text")
            and isinstance(part.get("text"), str)
        )
    if not isinstance(output, str):
        output = ""
    if len(output) < 1_000_000 and output.lstrip().startswith(("{", "[")):
        try:
            obj = json.loads(output)
            if isinstance(obj, dict) and isinstance(obj.get("output"), str):
                code = obj.get("exit_code", code)
                output = obj["output"]
            else:
                output = json.dumps(_json_data(obj, True), ensure_ascii=False)
        except (ValueError, RecursionError):
            pass
    if len(output) > 24000:
        output = output[:8000] + "\n" + output[-16000:]
    fields = measurements(output)
    if type(code) is int and abs(code) < 2**31:
        fields = f"exit_code={code}\n" + fields
    return fields.strip()[:3200]
