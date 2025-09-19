#!/usr/bin/env python3
"""
Simple serial UL/LI thread parser.

Looks for the <!--TNAVEND--> marker, finds the following <ul> and then
traverses the HTML fragment using html.parser.HTMLParser to get start/end
events in document order. This preserves visual depth even when the
HTML is mildly malformed (spurious </li> etc).

Usage:
  python new_thread_parser_fuck.py --all
  python new_thread_parser_fuck.py --message 2025-08/00021

By default it parses data/lists/debian-devel/2025-08/threads.html in this
repo. It's intentionally simple and conservative.
"""
from html.parser import HTMLParser
import re
import argparse
from pathlib import Path
import sys


class ThreadHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.first_ul_seen = False
        self.ul_count = 0
        # visual depth relative to the initial UL (which is "popped" and
        # considered depth 0)
        self.depth = 0

        self.in_li = False
        self.in_a = False

        # bookkeeping to produce nodes in encounter order
        self.nodes = {}          # id -> node dict
        self.order = []          # encounter order (message ids)
        self.last_msg_by_depth = {}  # depth -> last seen msg id
        self.current_thread = None
        self.stop = False

        # temporary capture for a link's text
        self._last_added_msgid = None
        self._a_text_buf = []

    def reset_for_fragment(self):
        """Prepare parser to accept a new page fragment without resetting
        the preserved state (depth, last_msg_by_depth, current_thread).

        The HTML pages each contain a leading <ul> after <!--TNAVEND--> that
        represents the global list root for that page. When processing the
        first page we want to treat that UL as the initial root (depth 0).
        For subsequent pages the leading UL is also a global container and
        must NOT increase visual depth. This method ensures the parser will
        treat the next <ul> as the page root without bumping depth.
        """
        # mark that the next <ul> encountered should be considered the
        # fragment's root and not increase depth
        # do not touch existing depth/last_msg_by_depth/current_thread
        self.first_ul_seen = False
        self.stop = False

    def handle_starttag(self, tag, attrs):
        if self.stop:
            return
        attrs = dict(attrs)
        if tag.lower() == 'ul':
            if not self.first_ul_seen:
                # this is the leading UL after TNAVEND; treat it as depth 0
                self.first_ul_seen = True
                self.ul_count = 1
                self.depth = 0
            else:
                self.ul_count += 1
                # entering a nested UL increases visual depth
                self.depth += 1
        elif tag.lower() == 'li':
            self.in_li = True
        elif tag.lower() == 'a' and self.in_li:
            self.in_a = True
            href = attrs.get('href', '')
            # extract first integer sequence from href (msgNNN.html)
            m = re.search(r"(\d+)", href)
            if m:
                try:
                    msgid = int(m.group(1))
                except ValueError:
                    msgid = None
                if msgid is not None:
                    d = self.depth
                    if d == 0:
                        parent = 0
                        thread_id = msgid
                        self.current_thread = msgid
                    else:
                        # parent must exist at depth d-1; if it doesn't, log an
                        # error and set parent=0 (this should not happen)
                        if (d - 1) not in self.last_msg_by_depth:
                            print(f'ERROR: missing parent at depth {d-1} for message {msgid}', file=sys.stderr)
                        parent = self.last_msg_by_depth.get(d - 1, 0)
                        thread_id = self.current_thread or self.last_msg_by_depth.get(0, msgid)

                    node = {
                        'id': msgid,
                        'parent': parent,
                        'thread': thread_id,
                        'depth': d,
                        'children': [],
                        'text': None,
                    }
                    self.nodes[msgid] = node
                    self.order.append(msgid)
                    self.last_msg_by_depth[d] = msgid
                    self._last_added_msgid = msgid
                    self._a_text_buf = []
                    if parent and parent in self.nodes:
                        self.nodes[parent]['children'].append(msgid)

    def handle_data(self, data):
        if self.stop:
            return
        if self.in_a and self._last_added_msgid is not None:
            self._a_text_buf.append(data)

    def handle_endtag(self, tag):
        if self.stop:
            return
        tag = tag.lower()
        if tag == 'ul' and self.first_ul_seen:
            # closing a UL reduces the nesting count and visual depth (if
            # nested). When ul_count goes to zero we finished the leading
            # UL and can stop parsing.
            self.ul_count -= 1
            if self.ul_count <= 0:
                # done with the main UL in this fragment; stop parsing this
                # fragment but allow the caller to feed additional fragments
                # (e.g., next page) by setting stop and returning. The caller
                # should call reset_fragment() before feeding the next file's
                # fragment so we continue depth accounting across pages.
                self.stop = True
                return
            # reduce visual depth for nested ULs
            if self.depth > 0:
                self.depth -= 1
        elif tag == 'li':
            self.in_li = False
        elif tag == 'a':
            self.in_a = False
            if self._last_added_msgid is not None:
                text = ''.join(self._a_text_buf).strip()
                if text:
                    self.nodes[self._last_added_msgid]['text'] = text
                self._last_added_msgid = None
                self._a_text_buf = []


def find_threads_fragment(text: str):
    """Return the HTML fragment starting at the first <ul> after <!--TNAVEND-->.
    If TNAVEND is not found, returns the whole text.
    """
    marker = '<!--TNAVEND-->'
    idx = text.find(marker)
    if idx == -1:
        return text
    start = text.find('<ul', idx)
    if start == -1:
        return text[idx:]
    return text[start:]


def build_tree_for_file(path: Path):
    data = path.read_text(encoding='utf-8', errors='replace')
    frag = find_threads_fragment(data)
    p = ThreadHTMLParser()
    p.feed(frag)
    return p


def build_tree_for_files(paths):
    """Process multiple files in order, preserving parser state across them.

    Returns the parser instance which holds nodes and order.
    """
    parser = ThreadHTMLParser()
    first = True
    for p in paths:
        data = Path(p).read_text(encoding='utf-8', errors='replace')
        frag = find_threads_fragment(data)
        if first:
            # first page: parser is fresh, just feed
            parser.feed(frag)
            first = False
        else:
            # for subsequent pages, prepare parser so the leading <ul>
            # on the page is treated as the fragment root and does not
            # bump visual depth
            parser.reset_for_fragment()
            parser.feed(frag)
        # after feeding a fragment we may be left with stop=True meaning the
        # fragment ended; continue to next file preserving depth/ul_count
    return parser


def print_all(nodes, order):
    for msgid in order:
        node = nodes.get(msgid)
        if not node:
            continue
        indent = '  ' * node['depth']
        txt = node.get('text') or ''
        print(f"{indent}{msgid}  {txt}")


def print_thread(nodes, order, thread_id):
    for msgid in order:
        node = nodes.get(msgid)
        if not node:
            continue
        if node['thread'] == thread_id:
            indent = '  ' * node['depth']
            txt = node.get('text') or ''
            print(f"{indent}{msgid}  {txt}")


def parse_message_arg(arg: str):
    # accept formats like YYYY-MM/00021 or just 00021 or 21
    if '/' in arg:
        _, tail = arg.split('/', 1)
    else:
        tail = arg
    m = re.search(r"(\d+)", tail)
    if not m:
        raise ValueError('no message number found in --message value')
    return int(m.group(1))


def main():
    default_file = Path('data/lists/debian-devel/2025-08/threads.html')

    ap = argparse.ArgumentParser(description='Parse threads HTML into a visual depth-first tree')
    ap.add_argument('--message', help='YYYY-MM/NNN or NNN - print the thread containing this message')
    ap.add_argument('--all', action='store_true', help='Print entire in-memory tree (default)')
    ap.add_argument('--file', default=str(default_file), help='Path to threads.html to parse')
    ap.add_argument('--dir', help='Month directory to scan for thread pages (overrides --file)')
    args = ap.parse_args()

    if args.dir:
        month_dir = Path(args.dir)
        if not month_dir.exists() or not month_dir.is_dir():
            print(f'ERROR: month dir not found: {month_dir}', file=sys.stderr)
            sys.exit(2)
        # collect pages in expected order: threads.html, thrd2.html, thrd3.html ...
        files = []
        f1 = month_dir / 'threads.html'
        if f1.exists():
            files.append(f1)
        # pick up thrdN.html files sorted by numeric suffix
        for p in sorted(month_dir.iterdir()):
            name = p.name.lower()
            m = re.match(r'thrd(\d+)\.html$', name)
            if m:
                files.append(p)
        if not files:
            print(f'ERROR: no thread pages found in {month_dir}', file=sys.stderr)
            sys.exit(2)
        parser = build_tree_for_files(files)
        nodes = parser.nodes
        order = parser.order
    else:
        filep = Path(args.file)
        if not filep.exists():
            print(f'ERROR: file not found: {filep}', file=sys.stderr)
            sys.exit(2)
        parser = build_tree_for_file(filep)
        nodes = parser.nodes
        order = parser.order

    if args.message:
        try:
            msgid = parse_message_arg(args.message)
        except ValueError as e:
            print('ERROR:', e, file=sys.stderr)
            sys.exit(2)
        node = nodes.get(msgid)
        if not node:
            print(f'message {msgid} not found in parsed data')
            sys.exit(0)
        thread_id = node['thread']
        print_thread(nodes, order, thread_id)
    else:
        # default: --all semantics
        print_all(nodes, order)


if __name__ == '__main__':
    main()
