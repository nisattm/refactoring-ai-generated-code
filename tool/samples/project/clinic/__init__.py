"""Small clinic package (trial project for the refactoring tool, 4 modules).

models: patients, doctors and appointments (imports nothing of the package)
scheduling: booking and cancelling appointments (imports models)
billing: fees, insurance and invoices (imports models)
reports: daily and monthly reports (imports models, scheduling and billing)

scheduling and billing do not import each other, so the tool can refactor them
in parallel; reports depends on both. Standard library only, no input or output.
"""
