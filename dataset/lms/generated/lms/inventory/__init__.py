"""Inventory counts of the copies of a branch.

A count takes a snapshot of the copies that should stand on the shelves of a branch (optionally below a shelf
prefix), records the barcodes that staff scan, and is then closed into one line per expected copy (found, missing
or moved). Applying a closed count marks the missing copies, restores lost or missing copies that were found, and
moves copies that were found in the wrong branch. Missing and found copies are handled in ``missing``, which also
holds the processing that expires stale counts and writes off long-missing copies. ``reports`` builds the yearly
inventory report, and ``usage`` holds the light-weight lookups that other packages use to refuse changes to a copy
in an open count.
"""
