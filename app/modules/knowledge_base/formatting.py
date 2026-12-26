"""Preserve useful DOCX structure as Markdown."""


def docx_text(root, ns):
    def paragraph(p):
        props = p.find(ns + 'pPr')
        style = props.find(ns + 'pStyle') if props is not None else None
        name = style.get(ns + 'val', '').casefold() if style is not None else ''
        parts = []
        for run in p.iter(ns + 'r'):
            value = ''.join(t.text or '' for t in run.iter(ns + 't'))
            if not value:
                continue
            rp = run.find(ns + 'rPr')
            if rp is not None:
                def enabled(tag):
                    el = rp.find(ns + tag)
                    return el is not None and el.get(ns + 'val', '1') not in ('0', 'false', 'off')
                if enabled('i') and value.strip():
                    value = '*' + value + '*'
                if enabled('b') and value.strip():
                    value = '**' + value + '**'
            parts.append(value)
        value = ''.join(parts).strip()
        if not value:
            return ''
        if name.startswith(('heading', 'заголовок')):
            level = next((int(c) for c in name if c in '123456'), 1)
            return '#' * level + ' ' + value
        if (props is not None and props.find(ns + 'numPr') is not None) or name.startswith(('listbullet', 'listnumber', 'маркированный', 'нумерованный')):
            return '- ' + value
        return value

    def blocks(node):
        for child in node:
            if child.tag == ns + 'p':
                value = paragraph(child)
                if value:
                    yield value
            elif child.tag == ns + 'tbl':
                rows = []
                for row in child.findall(ns + 'tr'):
                    cells = [' '.join(blocks(cell)).replace('|', ' / ') for cell in row.findall(ns + 'tc')]
                    if cells:
                        rows.append(cells)
                if rows:
                    width = max(map(len, rows))
                    lines = ['| ' + ' | '.join(row + [''] * (width - len(row))) + ' |' for row in rows]
                    lines.insert(1, '| ' + ' | '.join(['---'] * width) + ' |')
                    yield '\n'.join(lines)
            elif child.tag == ns + 'body':
                yield from blocks(child)
    return list(blocks(root))
