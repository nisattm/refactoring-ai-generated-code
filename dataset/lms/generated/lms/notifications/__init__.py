"""Module 8: notifications.

Stores per-member notifications about loans, reservations, fees, payments and membership
(``models``), creates them in the transaction of the reporting event, runs the daily due and
overdue reminders, and handles reading and listing (``service``); ``schemas`` holds the
response models and ``notification_types`` the notification type names.
"""
