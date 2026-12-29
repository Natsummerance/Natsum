"""Resolve truncated paragraph links only against evidence shown on this turn."""
from __future__ import annotations

import re
import threading

from .store import REF_PREFIX


_COMPLETE=re.compile(r'[0-9a-f]{24}')
_PREFIX=re.compile(r'[0-9a-f]{12,23}')
_DESTINATION=re.compile(r'\]\([ \t]{0,4}'+re.escape(REF_PREFIX)+r'([0-9a-f]{12,23})\)')


class Citations:
    """A short-lived lookup table. Never search unrelated shelves for a prefix."""
    def __init__(self):
        self.lock=threading.Lock()
        self.prefixes={}

    def include(self,rows):
        with self.lock:
            for row in rows:
                cid=row.get('cid') if isinstance(row,dict) else None
                if not isinstance(cid,str) or not _COMPLETE.fullmatch(cid):continue
                if row.get('ref')!=REF_PREFIX+cid:continue
                self.prefixes.setdefault(cid[:12],set()).add(cid)

    def expand(self,identifier):
        if not isinstance(identifier,str):return identifier
        value=identifier.removeprefix(REF_PREFIX)
        if not _PREFIX.fullmatch(value):return identifier
        with self.lock:
            matches=[cid for cid in self.prefixes.get(value[:12],()) if cid.startswith(value)]
        if len(matches)!=1:return identifier
        return identifier+matches[0][len(value):]

    def seen(self,identifier):
        """A draft can refer only to paragraph identifiers returned on this turn."""
        value=self.expand(identifier).removeprefix(REF_PREFIX)
        if _COMPLETE.fullmatch(value):
            with self.lock:
                if value in self.prefixes.get(value[:12],()):return value
        raise ValueError('请从本轮已读原文中复制段落 ref')

    def delta(self,previous,text):
        # Resolve at the closing parenthesis, before the journal computes
        # offsets. Already streamed characters and earlier turns never change.
        if not self.prefixes or not text or ')' not in text:return text
        tail=previous[-56:]
        combined=tail+text
        if REF_PREFIX not in combined:return text
        def complete(match):
            if match.end()<=len(tail):return match[0]
            suffix=self.expand(match[1])[len(match[1]):]
            return match[0][:-1]+suffix+')'
        return _DESTINATION.sub(complete,combined)[len(tail):]
