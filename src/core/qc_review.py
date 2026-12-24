"""Explicit review of the current OCR, translation and automatic warnings.

Stored inside existing area review_notes so old projects start unreviewed.
A changed pair or a new warning needs another review.
"""
from copy import deepcopy


def _value(area, key):
    return area.get(key) if isinstance(area, dict) else getattr(area, key, None)


def _snapshot(area, notes):
    return [_value(area, 'original_text') or '', _value(area, 'text') or '',
            notes.get('auto_qc') or []]


def is_reviewed(area):
    notes = _value(area, 'review_notes')
    return (isinstance(notes, dict) and 'qc_reviewed' in notes
            and notes['qc_reviewed'] == _snapshot(area, notes))


def set_reviewed(area, done: bool):
    notes = _value(area, 'review_notes')
    if not isinstance(notes, dict):
        if not done:
            return
        notes = {}
        if isinstance(area, dict):
            area['review_notes'] = notes
        else:
            area.review_notes = notes
    if done:
        notes['qc_reviewed'] = deepcopy(_snapshot(area, notes))
    else:
        notes.pop('qc_reviewed', None)
