"""Personal Life Memory: Sam's long-term, owner-controlled model of the owner.

conversation -> candidate extraction -> classification -> salience ->
privacy policy -> dedup/update/supersede -> persistent memory (+ provenance).

Owned by Sam, stored locally in SQLite, independent of any model provider.
Raw History stays separate; see ``docs/personal-memory.md``.
"""
