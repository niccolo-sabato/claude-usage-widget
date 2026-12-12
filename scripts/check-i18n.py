"""Check the translation tables of the widget against the English one.

    python scripts/check-i18n.py

Reads LANG and CC_LANG out of src/widget.pyw without running it (the file
starts the widget when executed) and reports, for every language:

- a key the English table has and the language does not, which would show the
  English sentence in the middle of a translated window;
- a key the language has and English does not, which is a sentence nothing
  can reach (t() falls back to English, never the other way round);
- a placeholder that differs, which is a KeyError waiting for the one message
  that carries it, or a value silently left out of the sentence;
- a 'days' list that is not seven names long.

Exit code 0 when every table agrees, 1 otherwise.
"""
import ast
import io
import os
import string
import sys

if hasattr(sys.stdout, 'buffer'):
    # A Windows console is cp1252 and the tables are not.
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8',
                                  errors='replace')

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE = os.path.join(HERE, '..', 'src', 'widget.pyw')
TABLES = ('LANG', 'CC_LANG')


def read_tables(path):
    with open(path, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=path)
    found = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if isinstance(target, ast.Name) and target.id in TABLES:
            found[target.id] = ast.literal_eval(node.value)
    return found


def placeholders(text):
    """The {names} a sentence expects, as a sorted tuple."""
    names = set()
    for _, field, _, _ in string.Formatter().parse(text):
        if field is not None:
            names.add(field)
    return tuple(sorted(names))


def check(name, table):
    problems = []
    english = table['en']
    for code, messages in table.items():
        if code == 'en':
            continue
        for key in english:
            if key not in messages:
                problems.append(f'{name}[{code}] is missing {key}')
        for key, value in messages.items():
            if key not in english:
                problems.append(f'{name}[{code}] has {key}, which English does not')
                continue
            reference = english[key]
            if isinstance(reference, list):
                if not isinstance(value, list) or len(value) != len(reference):
                    problems.append(f'{name}[{code}] {key}: expected a list of '
                                    f'{len(reference)}')
                continue
            if not isinstance(value, str):
                problems.append(f'{name}[{code}] {key}: expected text')
                continue
            # A separator (list_sep, sentence_sep) may be a space, or
            # nothing at all where the language joins sentences so.
            if not value.strip() and not key.endswith('_sep'):
                problems.append(f'{name}[{code}] {key}: empty')
            try:
                theirs = placeholders(value)
            except ValueError as e:
                problems.append(f'{name}[{code}] {key}: bad format string ({e})')
                continue
            ours = placeholders(reference)
            if theirs != ours:
                problems.append(f'{name}[{code}] {key}: placeholders {list(theirs)} '
                                f'where English has {list(ours)}')
    return problems


def main():
    tables = read_tables(SOURCE)
    missing = [name for name in TABLES if name not in tables]
    if missing:
        print('not found in widget.pyw: ' + ', '.join(missing))
        return 1
    problems = []
    for name in TABLES:
        problems += check(name, tables[name])
    codes = sorted(set(tables['LANG']) | set(tables['CC_LANG']))
    if set(tables['LANG']) != set(tables['CC_LANG']):
        problems.append('LANG and CC_LANG do not hold the same languages: '
                        f'{sorted(tables["LANG"])} / {sorted(tables["CC_LANG"])}')
    for line in problems:
        print(line)
    total = sum(len(tables[name]['en']) for name in TABLES)
    print(f'{len(codes)} languages ({", ".join(codes)}), {total} keys, '
          f'{len(problems)} problem(s)')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
