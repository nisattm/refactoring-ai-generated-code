"""Inventory counts of a branch.

A count takes a snapshot of the copies that should be on the shelves of a branch (optionally below a shelf
prefix), staff scan barcodes against it, and closing the count turns the snapshot into lines that are found,
missing or moved. Applying a closed count marks the missing copies, restores the lost copies that were found
and relocates the copies that were found in another branch. Missing and found copies are handled in
``missing``, a processing run cancels stale counts and writes off copies that have been missing for long,
``reports`` gives the yearly report and ``usage`` holds the lookups that other packages use to keep a copy in
an open count from being moved or withdrawn."""
