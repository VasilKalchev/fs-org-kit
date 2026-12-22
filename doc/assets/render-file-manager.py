#!/usr/bin/env python3
"""
Renders the file manager pictures as SVG, in the same Breeze window as
render-terminal.py:

    python doc/assets/render-file-manager.py

- tree.svg: examples/para/tree as shipped, read from disk, with its five
  mistakes numbered as in examples/para/README.md.
- fix-animated.svg: the `--fix` run of that README's step 4. The rows are
  the real before and after of that run; the terminal lines come from
  render-terminal.py's SESSIONS.

The animation is plain CSS inside the SVG, so it plays in an <img>. The
unanimated state is the finished run: that is what a viewer without
animation support, or with reduced motion on, sees.
"""

import importlib.util
from pathlib import Path

OUT = Path(__file__).parent
TREE = OUT.parent.parent / "examples" / "para" / "tree"

_spec = importlib.util.spec_from_file_location("render_terminal", OUT / "render-terminal.py")
term = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(term)

FONT = '"Noto Sans", "Segoe UI", system-ui, -apple-system, "Helvetica Neue", Arial, sans-serif'
WIDTH = round(term.COLS * term.CELL_W + 2 * term.PAD_X)
ROW_H = 23
INDENT = 20
HEADER_H = 26
ACCENT = term.PALETTE["accent"]
FG = term.PALETTE["fg"]
DIM = term.PALETTE["dim"]
WARN = term.PALETTE["yellow"]
BORDER = term.CHROME["border"]

# Folders drawn open in tree.svg: the ones on the way to a mistake.
EXPANDED = {"areas", "inbox", "projects", "projects/guitar-lessons", "resources", "resources/typography"}

MISTAKES = {
    "inbox/untitled.md": (1, "zero bytes"),
    "projects/guitar-lessons": (2, "no README.md"),
    "resources/Screenshot 2026-07-14 at 09.41.22.png": (3, "named by the OS"),
    "areas/Car Maintenance": (4, "not kebab-case"),
    "inbox/font-pairing.md": (5, "already filed in resources/"),
    "resources/typography/font-pairing.md": (5, "still in inbox/"),
}


def text(x, y, content, fill=FG, extra=""):
    return f'<text x="{x}" y="{y}" fill="{fill}"{extra}>{term.escape(content)}</text>'


def icon(x, y, name, is_dir):
    """A 16x16 icon with its top left corner at x, y."""
    if is_dir:
        return (f'<path d="M{x} {y + 2}h6l2 2h8v10h-16z" fill="#2980b9"/>'
                f'<path d="M{x} {y + 6}h16v8h-16z" fill="{ACCENT}"/>')
    sheet = f'<path d="M{x + 2} {y}h8l4 4v12h-12z" fill="#eff0f1"/>'
    if name.endswith(".png"):
        return sheet + f'<path d="M{x + 4} {y + 13}l3-5 2 3 1-1 2 3z" fill="#27ae60"/>'
    return sheet + (f'<path d="M{x + 4} {y + 7}h8M{x + 4} {y + 10}h8M{x + 4} {y + 13}h5" '
                    'stroke="#7f8c8d" stroke-width="1"/>')


def row(y, depth, name, is_dir, expanded=False):
    """One details-view row: expander, icon, name."""
    x = 14 + depth * INDENT
    mid = y + ROW_H // 2
    out = []
    if is_dir:
        d = f"M{x} {mid - 2}l4 4 4-4" if expanded else f"M{x + 2} {mid - 4}l4 4-4 4"
        out.append(f'<path d="{d}" fill="none" stroke="{DIM}" stroke-width="1.5"/>')
    out.append(icon(x + 15, y + 3, name, is_dir))
    out.append(text(x + 38, mid + 4, name))
    return "".join(out)


def header(columns):
    """The column header under the titlebar. columns: (x, label)."""
    y = term.BAR_H
    out = [f'  <path d="M0 {y + HEADER_H}h{WIDTH}" stroke="{BORDER}"/>']
    out += ["  " + text(x, y + 17, label, DIM) for x, label in columns]
    return out


def document(width, height, label, body, style=""):
    return "\n".join([
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{term.escape(label)}">',
        f"  <title>{term.escape(label)}</title>",
        *([f"  <style>{style}</style>"] if style else []),
        *body,
        "</svg>", "",
    ])


def write(name, svg):
    (OUT / name).write_text(svg, encoding="utf-8")
    print(f"{name}: {len(svg)} bytes")


def items(count):
    return f"{count} item" + ("" if count == 1 else "s")


def size_of(path):
    if path.is_dir():
        return items(len(list(path.iterdir())))
    size = path.stat().st_size
    return f"{size} B" if size < 1024 else f"{size / 1024:.1f} KiB"


def walk(folder, depth=0):
    """Rows top to bottom, folders first, as a file manager sorts them."""
    for path in sorted(folder.iterdir(), key=lambda p: (p.is_file(), p.name.casefold())):
        key = path.relative_to(TREE).as_posix()
        yield depth, path, key
        if key in EXPANDED:
            yield from walk(path, depth + 1)


def render_tree():
    size_x, note_x = 400, 490
    rows = list(walk(TREE))
    missing = MISTAKES.keys() - {key for _, _, key in rows}
    if missing:
        raise SystemExit(f"not in the example tree: {sorted(missing)} - restore it first")

    top = term.BAR_H + HEADER_H + 4
    height = top + len(rows) * ROW_H + 8
    body = term.window("tree - File manager", WIDTH, height)
    body.append(f"  <g font-family='{FONT}' font-size=\"12.5\">")
    body += header([(29, "Name"), (size_x, "Size")])
    for i, (depth, path, key) in enumerate(rows):
        y = top + i * ROW_H
        base = y + ROW_H // 2 + 4
        if key in MISTAKES:
            number, note = MISTAKES[key]
            body.append(f'  <rect x="6" y="{y}" width="{WIDTH - 12}" height="{ROW_H - 1}" rx="3" '
                        f'fill="{WARN}" fill-opacity="0.14"/>')
            body.append(f'  <circle cx="{note_x}" cy="{y + 11}" r="8" fill="{WARN}"/>'
                        + text(note_x, base, str(number), term.CHROME["bg"],
                               ' text-anchor="middle" font-weight="bold" font-size="11"')
                        + text(note_x + 16, base, note, WARN))
        body.append("  " + row(y, depth, path.name, path.is_dir(), key in EXPANDED)
                    + text(size_x, base, size_of(path), DIM))
    body.append("  </g>")
    write("tree.svg", document(WIDTH, height, "The example tree in a file manager, five mistakes marked", body))


# The animation's rows, in their order after the run:
# (depth, name, expanded, size before, size after, modified, row before)
MOVED = "website-redesign"
AFTER = [
    (0, "archive", True, "1 item", "2 items", "today", 0),
    (1, "2025-kitchen-remodel", False, "2 items", "2 items", "today", 1),
    (1, MOVED, False, "2 items", "2 items", "200 days ago", 7),
    (0, "areas", False, "3 items", "3 items", "today", 2),
    (0, "inbox", False, "1 item", "1 item", "today", 3),
    (0, "projects", True, "3 items", "2 items", "today", 4),
    (1, "apartment-move", False, "4 items", "4 items", "today", 5),
    (1, "guitar-lessons", False, "2 items", "2 items", "today", 6),
    (0, "resources", False, "2 items", "2 items", "today", 8),
]
SECONDS = 12
# Percent of the loop at which each step starts and ends.
TYPE = (8, 28)
OUTPUT = 34
MOVE = (42, 52)


def render_fix_animation():
    size_x, modified_x = 400, 520
    top = term.BAR_H + HEADER_H + 4
    manager_h = top + len(AFTER) * ROW_H + 8
    css = []

    def animate(name, frames, timing="linear"):
        css.append(f"@keyframes {name}{{{frames}}}.{name}{{animation:{name} {SECONDS}s {timing} infinite}}")

    a, b = MOVE
    animate("old", f"0%,{b}%{{opacity:1}}{b + .1}%,100%{{opacity:0}}")
    animate("new", f"0%,{b}%{{opacity:0}}{b + .1}%,100%{{opacity:1}}")
    animate("mark", f"0%,{OUTPUT}%{{opacity:0}}{OUTPUT + 2}%,{b + 14}%{{opacity:1}}{b + 20}%,100%{{opacity:0}}")
    animate("out", f"0%,{OUTPUT}%{{opacity:0}}{OUTPUT + .1}%,100%{{opacity:1}}")

    body = term.window("tree - File manager", WIDTH, manager_h)
    body.append(f"  <g font-family='{FONT}' font-size=\"12.5\">")
    body += header([(29, "Name"), (size_x, "Size"), (modified_x, "Modified")])
    # the moving row is drawn last, so it passes over the others
    for i, (depth, name, expanded, before, after, modified, was) in sorted(
            enumerate(AFTER), key=lambda r: r[1][1] == MOVED):
        y = top + i * ROW_H
        base = y + ROW_H // 2 + 4
        moved = name == MOVED
        group = ""
        if was != i:
            group = f' class="m{i}"'
            shift = (was - i) * ROW_H
            animate(f"m{i}", f"0%,{a}%{{transform:translateY({shift}px)}}{b}%,100%{{transform:none}}", "ease-in-out")
        body.append(f"  <g{group}>")
        if moved:
            body.append(f'    <rect class="mark" x="6" y="{y}" width="{WIDTH - 12}" height="{ROW_H - 1}" '
                        'rx="3" fill="#1f4a35" opacity="0"/>')
        body.append("    " + row(y, depth, name, True, expanded))
        if before == after:
            body.append("    " + text(size_x, base, after, DIM))
        else:
            body.append("    " + text(size_x, base, before, DIM, ' class="old" opacity="0"')
                        + text(size_x, base, after, DIM, ' class="new"'))
        body.append("    " + text(modified_x, base, modified, WARN if moved else DIM) + "\n  </g>")
    body.append("  </g>")

    # the command, a blank line, then the FIXED and SKIPPED lines
    title = "fs-org-run --fix"
    lines = [term.wrap(line, term.COLS) for line in term.SESSIONS[title][1][:4]]
    count = sum(len(rows) for rows in lines)
    terminal_h = term.BAR_H + term.PAD_TOP + count * term.LINE_H + term.PAD_BOTTOM
    offset = manager_h + 12
    body.append(f'  <g transform="translate(0 {offset})">')
    body += term.window(title, WIDTH, terminal_h)
    body.append(f"  <g font-family='{term.FONT}' font-size=\"{term.FONT_SIZE}\" xml:space=\"preserve\">")
    r = 0
    for n, rows in enumerate(lines):
        body.append('  <g class="out">' if n else "  <g>")
        for cells in rows:
            y = term.BAR_H + term.PAD_TOP + r * term.LINE_H + term.FONT_SIZE
            body += term.text_row(cells, y)
            r += 1
        body.append("  </g>")
    body.append("  </g>")

    # typing: a cover the colour of the background slides off the command
    typed = sum(len(run) for run, _ in term.SESSIONS[title][1][0]) - 2
    x = term.PAD_X + 2 * term.CELL_W
    width = round(typed * term.CELL_W, 1)
    s, e = TYPE
    css.append(f"@keyframes type{{0%,{s}%{{transform:none;animation-timing-function:steps({typed})}}"
               f"{e}%,100%{{transform:translateX({width + 1}px)}}}}"
               f".type{{animation:type {SECONDS}s linear infinite}}")
    body.append(f'  <clipPath id="line"><rect x="{x}" y="{term.BAR_H + 10}" width="{width}" height="24"/></clipPath>')
    body.append(f'  <g clip-path="url(#line)"><g class="type" transform="translate({width + 1} 0)">'
                f'<rect x="{x}" y="{term.BAR_H + 10}" width="{width}" height="24" fill="{term.CHROME["bg"]}"/>'
                f'<rect x="{x}" y="{term.BAR_H + 14}" width="7" height="14" fill="{FG}"/></g></g>')
    body.append("  </g>")

    style = "@media (prefers-reduced-motion:no-preference){" + "".join(css) + "}"
    write("fix-animated.svg", document(
        WIDTH, offset + terminal_h, "fs-org-run --fix moving a stale project to the archive", body, style))


if __name__ == "__main__":
    render_tree()
    render_fix_animation()
