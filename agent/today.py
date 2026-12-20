"""Prints 'yes' if today is one of this week's build days.

Each week gets 2 or 3 random days. The week number seeds the choice, so every
daily check in the same week agrees on the days without storing anything.
"""
import datetime
import os
import random


def build_days(day, seed):
    """Weekdays (0 = Monday) chosen for the week containing `day`."""
    year, week, _ = day.isocalendar()
    rng = random.Random(f"{seed}-{year}-{week}")
    return sorted(rng.sample(range(7), rng.choice([2, 3])))


if __name__ == "__main__":
    today = datetime.datetime.now(datetime.timezone.utc).date()
    chosen = today.weekday() in build_days(today, os.environ.get("GITHUB_REPOSITORY_ID", ""))
    print("yes" if chosen else "no")
