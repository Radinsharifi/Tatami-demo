from django.dispatch import Signal

# Sent once a signed-in user finishes an attempt, right after the row is
# saved and before the result page is shown. Kept as a signal so `quiz` never
# imports `gems`; `gems.receivers` decides what a finished attempt is worth.
attempt_completed = Signal()
