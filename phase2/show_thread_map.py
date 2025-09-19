#!/usr/bin/env python3
"""
Quick tool to query the database and show thread maps similar to thread_parser output.

Usage:
    python show_thread_map.py --month 2025-08 --message 3
    python show_thread_map.py --month 2025-08 --thread debian-devel-2025-08-00001
    python show_thread_map.py --month 2025-08 --list-threads
"""

import sqlite3
import argparse
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import re


def get_message_by_number(db_path: Path, list_name: str, month: str, msg_num: int) -> Optional[str]:
    """Get message_id by message number (e.g., 3 for msg00003.html)."""
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    msg_file = f"msg{msg_num:05d}.html"
    cursor.execute('''
        SELECT message_id FROM messages 
        WHERE list_name = ? AND month = ? AND msg_file = ?
    ''', (list_name, month, msg_file))
    
    result = cursor.fetchone()
    conn.close()
    return result[0] if result else None


def get_thread_messages(db_path: Path, thread_id: str) -> List[Dict]:
    """Fetch raw messages for a thread (no enforced structural ordering)."""
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    cursor.execute('''
        SELECT message_id, msg_file, subject, sender, depth, parent_message_id, date_iso
        FROM messages
        WHERE thread_id = ?
    ''', (thread_id,))
    rows = cursor.fetchall()
    conn.close()
    messages = []
    for r in rows:
        messages.append({
            'message_id': r[0],
            'msg_file': r[1],
            'subject': r[2],
            'sender': r[3],
            'depth': r[4],
            'parent_message_id': r[5],
            'date_iso': r[6]
        })
    return messages


def get_message_info(db_path: Path, message_id: str) -> Optional[Dict]:
    """Get detailed info for a specific message."""
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    cursor.execute('''
        SELECT message_id, thread_id, msg_file, subject, sender, depth, parent_message_id, date_iso
        FROM messages 
        WHERE message_id = ?
    ''', (message_id,))
    
    result = cursor.fetchone()
    conn.close()
    
    if result:
        return {
            'message_id': result[0],
            'thread_id': result[1],
            'msg_file': result[2],
            'subject': result[3],
            'sender': result[4],
            'depth': result[5],
            'parent_message_id': result[6],
            'date_iso': result[7]
        }
    return None


def list_threads(db_path: Path, list_name: str, month: str, limit: int = 10) -> List[Dict]:
    """List threads for a given month."""
    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()
    
    cursor.execute('''
        SELECT thread_id, root_message_id, subject, message_count, first_date_iso
        FROM threads 
        WHERE list_name = ? AND month = ?
        ORDER BY message_count DESC, first_date_iso
        LIMIT ?
    ''', (list_name, month, limit))
    
    threads = []
    for row in cursor.fetchall():
        threads.append({
            'thread_id': row[0],
            'root_message_id': row[1],
            'subject': row[2],
            'message_count': row[3],
            'first_date_iso': row[4]
        })
    
    conn.close()
    return threads


def extract_msg_number(msg_file: str) -> int:
    match = re.search(r'msg(\d+)\.html', msg_file)
    return int(match.group(1)) if match else 0


def build_thread_tree(messages: List[Dict]) -> List[Dict]:
    """Reconstruct a depth-first ordered list of messages representing the visual tree.

    Current parent_message_id values may be synthetic (list-month-xxxxx). We'll attempt to
    match parents by comparing numeric components extracted from msg_file where real RFC IDs
    are unavailable. Strategy:
      1. Index messages by numeric msg number.
      2. Derive a synthetic numeric parent from parent_message_id if it contains a 5-digit tail.
      3. Build adjacency lists keyed by numeric msg number.
      4. Identify roots (depth==0 OR parent missing).
      5. DFS traverse in encounter order sorted by original msg number to approximate original order.
    """
    if not messages:
        return []

    # Index by numeric message number
    by_num: Dict[int, Dict] = {}
    for m in messages:
        by_num[extract_msg_number(m['msg_file'])] = m

    # Adjacency map
    children: Dict[int, List[int]] = {n: [] for n in by_num.keys()}

    # Track candidate roots
    potential_roots = set(by_num.keys())

    parent_link_pattern = re.compile(r'(\d{5})$')

    for num, msg in list(by_num.items()):
        parent_raw = msg.get('parent_message_id') or ''
        parent_num = None
        # If parent_raw contains a 5-digit suffix treat it as the parent num
        m = parent_link_pattern.search(parent_raw)
        if m:
            try:
                parent_num = int(m.group(1))
            except ValueError:
                parent_num = None
        if parent_num and parent_num in by_num and parent_num != num:
            children[parent_num].append(num)
            if num in potential_roots:
                potential_roots.discard(num)
        else:
            # treat as root (leave in potential_roots)
            pass

    # Order children lists by numeric msg number for deterministic output
    for plist in children.values():
        plist.sort()

    roots = sorted(potential_roots)

    ordered: List[Dict] = []

    def dfs(n: int):
        msg = by_num.get(n)
        if msg:
            ordered.append(msg)
            for c in children.get(n, []):
                dfs(c)

    for r in roots:
        dfs(r)

    return ordered


def print_thread_map(messages: List[Dict], target_message_id: str = None, width: int = 90, show_details: bool = False):
    if not messages:
        print("No messages found in thread.")
        return

    # Rebuild structural order
    ordered = build_thread_tree(messages)

    print(f"Thread Map ({len(ordered)} messages):")
    print("=" * 60)

    # For display, recompute visual indentation using DFS traversal index.
    # We can't rely on stored depth (it might still reflect original) but we generated
    # order via DFS; approximate depth by counting path during traversal.

    # Build quick parent mapping for depth calc
    parent_map: Dict[int, int] = {}
    for m in ordered:
        num = extract_msg_number(m['msg_file'])
        pr = m.get('parent_message_id') or ''
        pmatch = re.search(r'(\d{5})$', pr)
        if pmatch:
            try:
                parent_map[num] = int(pmatch.group(1))
            except ValueError:
                pass

    depth_cache: Dict[int, int] = {}

    def calc_depth(n: int) -> int:
        if n in depth_cache:
            return depth_cache[n]
        p = parent_map.get(n)
        if not p or p == n:
            depth_cache[n] = 0
        else:
            depth_cache[n] = calc_depth(p) + 1
        return depth_cache[n]

    for msg in ordered:
        msg_num = extract_msg_number(msg['msg_file'])
        depth = calc_depth(msg_num)
        mark = '>' if msg['message_id'] == target_message_id else ' '
        subject = msg['subject'][:width-30] + '…' if len(msg['subject']) > width-30 else msg['subject']
        root_tag = ' (root)' if depth == 0 else ''
        print(f"{mark}{'  ' * depth}{msg_num:05d} {subject}{root_tag}")
        if show_details:
            sender_short = msg['sender'][:40] + '…' if len(msg['sender']) > 40 else msg['sender']
            print(f" {'  ' * (depth + 1)}└─ {sender_short} | {msg['date_iso'][:19]}")


def main():
    parser = argparse.ArgumentParser(description="Query database and show thread maps")
    parser.add_argument('--db', default='data/processing.db', help='Database path')
    parser.add_argument('--list', default='debian-devel', help='List name')
    parser.add_argument('--month', required=True, help='Month (YYYY-MM)')
    parser.add_argument('--message', type=int, help='Message number (e.g., 3 for msg00003.html)')
    parser.add_argument('--thread', help='Thread ID to display')
    parser.add_argument('--list-threads', action='store_true', help='List threads for the month')
    parser.add_argument('--details', action='store_true', help='Show sender and date details')
    parser.add_argument('--limit', type=int, default=10, help='Limit for thread listing')
    parser.add_argument('--width', type=int, default=90, help='Display width')
    
    args = parser.parse_args()
    
    db_path = Path(args.db)
    if not db_path.exists():
        print(f"Database not found: {db_path}")
        return 1
    
    # List threads mode
    if args.list_threads:
        threads = list_threads(db_path, args.list, args.month, args.limit)
        print(f"Top {len(threads)} threads for {args.list}/{args.month}:")
        print("=" * 80)
        for i, thread in enumerate(threads, 1):
            print(f"{i:2d}. {thread['thread_id']}")
            print(f"    Subject: {thread['subject'][:60]}...")
            print(f"    Messages: {thread['message_count']} | Date: {thread['first_date_iso'][:19]}")
            print()
        return 0
    
    # Message-based lookup
    if args.message is not None:
        message_id = get_message_by_number(db_path, args.list, args.month, args.message)
        if not message_id:
            print(f"Message {args.message:05d} not found in {args.list}/{args.month}")
            return 1
        
        message_info = get_message_info(db_path, message_id)
        if not message_info:
            print(f"Message details not found for {message_id}")
            return 1
        
        print(f"Message {args.message:05d} ({message_info['msg_file']}):")
        print(f"  Message ID: {message_info['message_id']}")
        print(f"  Thread ID: {message_info['thread_id']}")
        print(f"  Subject: {message_info['subject']}")
        print(f"  Depth: {message_info['depth']}")
        print()
        
        # Show thread map
        messages = get_thread_messages(db_path, message_info['thread_id'])
        print_thread_map(messages, message_id, args.width, args.details)

    # Thread-based lookup
    elif args.thread:
        messages = get_thread_messages(db_path, args.thread)
        if not messages:
            print(f"Thread {args.thread} not found or has no messages")
            return 1

        print(f"Thread: {args.thread}")
        print(f"Root: {messages[0]['subject'] if messages else 'Unknown'}")
        print()
        print_thread_map(messages, None, args.width, args.details)

    else:
        print("Please specify --message, --thread, or --list-threads")
        return 1
    
    return 0


if __name__ == '__main__':
    exit(main())