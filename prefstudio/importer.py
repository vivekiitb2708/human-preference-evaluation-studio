"""Read CSV, JSON and JSONL into response pairs. Bad rows are reported, never guessed at."""
import csv
import hashlib
import io
import json

from .errors import Problem

MAX_ROWS = 50_000
MAX_FIELD = 100_000
csv.field_size_limit(10_000_000)
FIELDS = {
    "prompt": ("prompt", "instruction", "question", "query", "input", "context"),
    "a": ("response_a", "answer_a", "output_a", "completion_a", "a", "response_1", "response1",
          "output_1", "answer_1", "chosen"),
    "b": ("response_b", "answer_b", "output_b", "completion_b", "b", "response_2", "response2",
          "output_2", "answer_2", "rejected"),
    "reference": ("reference", "preference", "label", "winner", "preferred"),
    "id": ("id", "item_id", "pair_id", "uid", "uuid"),
}
REFERENCES = {"a": "A", "response_a": "A", "model_a": "A", "b": "B", "response_b": "B",
              "model_b": "B", "tie": "tie", "both": "tie"}
ROLES = ("system", "user", "assistant", "tool")


def parse(text, filename=""):
    """Return (rows, problems), where rows is a list of (line number, dict)."""
    if not isinstance(text, str) or not text.strip("\ufeff \r\n\t"):
        raise Problem("The file is empty.")
    text = text.lstrip("\ufeff")
    name = filename.lower() if isinstance(filename, str) else ""
    rows, problems = [], []
    if name.endswith((".csv", ".tsv")):
        try:
            reader = csv.DictReader(io.StringIO(text, newline=""),
                                    delimiter="\t" if name.endswith(".tsv") else ",", strict=True)
            if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
                raise Problem("The first line must hold a different name for each column.")
            for row in reader:
                if None in row or any(v is None for v in row.values()):
                    problems.append((reader.line_num, "This row does not have the same number of columns as the header."))
                else:
                    rows.append((reader.line_num, row))
                if len(rows) > MAX_ROWS:
                    break
        except csv.Error as error:
            raise Problem(f"The CSV could not be read near line {reader.line_num}: {error}.")
    elif name.endswith((".jsonl", ".ndjson")):
        for number, line in enumerate(text.split("\n"), 1):
            if line.strip():
                try:
                    rows.append((number, _loads(line)))
                except ValueError:
                    problems.append((number, "This line is not valid JSON."))
            if len(rows) > MAX_ROWS:
                break
    elif name.endswith(".json"):
        try:
            data = _loads(text)
        except ValueError as error:
            raise Problem(f"The file is not valid JSON: {error}.")
        if isinstance(data, dict):
            lists = [v for v in data.values() if isinstance(v, list)]
            data = lists[0] if len(lists) == 1 else data
        if not isinstance(data, list):
            raise Problem("The JSON file must hold a list of pairs.")
        rows = list(enumerate(data, 1))
    else:
        raise Problem("Upload a .csv, .tsv, .json or .jsonl file.")
    if len(rows) > MAX_ROWS:
        raise Problem(f"Upload at most {MAX_ROWS:,} pairs at a time.", 413)
    good = []
    for number, row in rows:
        if isinstance(row, dict):
            good.append((number, row))
        else:
            problems.append((number, "This entry is not an object with named fields."))
    return good, problems


def _loads(text):
    def constant(value):
        raise ValueError(f"{value} is not allowed")
    try:
        return json.loads(text, parse_constant=constant)
    except RecursionError:
        raise ValueError("nested too deeply")


def guess_mapping(rows):
    seen = {}
    for _, row in rows[:200]:
        for key in row:
            seen.setdefault(str(key).strip().lower(), key)
    mapping = {field: next((seen[n] for n in names if n in seen), None)
               for field, names in FIELDS.items()}
    # Never pair one naming style with another: that would compare the wrong texts.
    if (mapping["a"] == seen.get("chosen")) != (mapping["b"] == seen.get("rejected")):
        mapping["a"] = mapping["b"] = None
    return mapping, list(seen.values())


def _value(value, what):
    """A value is plain text, or a list of chat messages with roles."""
    if isinstance(value, str) and value.lstrip().startswith("[{"):
        try:
            parsed = _loads(value)
            if isinstance(parsed, list) and all(isinstance(m, dict) and "role" in m for m in parsed):
                value = parsed
        except ValueError:
            pass
    if isinstance(value, list):
        messages = []
        for message in value:
            if (not isinstance(message, dict) or message.get("role") not in ROLES
                    or not isinstance(message.get("content"), str)):
                raise ValueError(f"The {what} has a chat message without a known role and text.")
            if set(message) - {"role", "content"}:
                raise ValueError(f"The {what} uses tool calls or attachments, which are not supported yet.")
            messages.append({"role": message["role"], "content": message["content"]})
        if not messages or not any(m["content"].strip() for m in messages):
            raise ValueError(f"The {what} is empty.")
        value = messages
    elif not isinstance(value, str):
        raise ValueError(f"The {what} is missing or is not text.")
    elif not value.strip():
        raise ValueError(f"The {what} is empty.")
    size = len(value) if isinstance(value, str) else sum(len(m["content"]) for m in value)
    if size > MAX_FIELD:
        raise ValueError(f"The {what} is longer than {MAX_FIELD:,} characters.")
    return value


def _split_shared_prompt(a, b):
    """Datasets such as chosen/rejected transcripts repeat the prompt inside both answers."""
    if isinstance(a, list) and isinstance(b, list):
        n = 0
        while n < min(len(a), len(b)) and a[n] == b[n]:
            n += 1
        if n and a[n:] and b[n:]:
            return a[:n], a[n:], b[n:]
    if isinstance(a, str) and isinstance(b, str):
        marker, end, at = "\n\nAssistant:", 0, 0
        while (at := a.find(marker, at)) >= 0:
            at += len(marker)
            if b[:at] == a[:at]:
                end = at
        if end and a[end:].strip() and b[end:].strip():
            return a[:end], a[end:], b[end:]
    raise ValueError("There is no prompt column, and the two answers do not share a prompt.")


def convert(rows, mapping):
    """Return (items, problems, warnings)."""
    if not isinstance(mapping, dict) or not mapping.get("a") or not mapping.get("b"):
        raise Problem("Choose which columns hold the two answers.")
    used = [mapping.get(k) for k in FIELDS if mapping.get(k)]
    if len(set(used)) != len(used):
        raise Problem("Each column can be used only once.")
    from_chosen = (str(mapping["a"]).strip().lower(), str(mapping["b"]).strip().lower()) == ("chosen", "rejected")
    items, problems, warnings, seen, refs = [], [], [], set(), set()
    unknown = 0
    for number, row in rows:
        try:
            a, b = _value(row.get(mapping["a"]), "first answer"), _value(row.get(mapping["b"]), "second answer")
            if mapping.get("prompt"):
                prompt = _value(row.get(mapping["prompt"]), "prompt")
            else:
                prompt, a, b = _split_shared_prompt(a, b)
            if a == b:
                raise ValueError("Both answers are identical.")
            if any(isinstance(v, list) and any(m["role"] == "user" for m in v) for v in (a, b)):
                raise ValueError("An answer contains a user message. Put earlier turns in the prompt.")
            reference = "A" if from_chosen else None
            if mapping.get("reference"):
                raw = row.get(mapping["reference"])
                reference = REFERENCES.get(str(raw).strip().lower())
                unknown += reference is None and raw not in (None, "")
            fingerprint = hashlib.sha256(json.dumps(
                [prompt, sorted([json.dumps(a), json.dumps(b)])], sort_keys=True).encode()).hexdigest()
            if fingerprint in seen:
                raise ValueError("This pair repeats an earlier row.")
            ref = row.get(mapping["id"]) if mapping.get("id") else None
            ref = str(ref).strip()[:200] if ref not in (None, "") else fingerprint[:12]
            if ref in refs:
                raise ValueError(f"The ID “{ref[:60]}” is used by an earlier row.")
            try:
                json.dumps([row, ref], ensure_ascii=False).encode()
            except UnicodeEncodeError:
                raise ValueError("The text has broken Unicode characters.")
            meta = {str(k): v for k, v in row.items() if k not in used}
            if len(json.dumps(meta)) > MAX_FIELD:
                raise ValueError("The extra columns are too large.")
            seen.add(fingerprint)
            refs.add(ref)
            items.append(dict(ref=ref, prompt=prompt, a=a, b=b, reference=reference,
                              meta=meta, fingerprint=fingerprint))
        except ValueError as error:
            problems.append((number, str(error)))
    if unknown:
        warnings.append(f"{unknown} existing labels were not A, B or tie, so they were left out.")
    if any("\ufffd" in json.dumps([i["prompt"], i["a"], i["b"]], ensure_ascii=False) for i in items):
        warnings.append("Some text has broken characters. Save the file as UTF-8 and upload it again.")
    return items, problems, warnings
