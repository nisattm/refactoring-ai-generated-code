"""Preservation of the library copies.

Staff inspect the condition of copies, plan a yearly preservation budget for each branch, and request repair jobs
(in-house or at a supplier) that are approved against that budget, sent, returned or lost. Jobs for a supplier are
sent together in a shipment. The package also offers repair suggestions and reports on the preservation costs and on
the recovery of damage fees. ``usage`` holds the light-weight hooks that other modules (catalog, reservations,
purchasing) call to ask about open jobs and expected return dates.
"""
