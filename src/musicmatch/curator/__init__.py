"""Mood Curator (ADR 0023, ADR 0024): a request in a small language becomes a set from the library.

    request.py    the request language: parser, constraints, errors with their position
    energy.py     the energy score of every track, relative to the library
    memory.py     what the play history says about each track
    search.py     picks and orders the tracks (deterministic beam search)
    checker.py    verifies a set against the request, sharing no code with the search
    calibration.py  compares the energy score with ratings made by ear

These modules are pure (no database, files or console). services.curator puts them together.
"""
