#!/usr/bin/env python3
"""Compares MusicMatch's energy score with ratings made by ear (ADR 0024).

    python scripts/calibrate_energy.py energy-ratings.csv

The CSV comes from scripts/rate_energy.py. Nothing is changed: weights that fit the ratings clearly
better are printed, to be copied into WEIGHTS in src/musicmatch/curator/energy.py.
"""

import argparse
import sys
from pathlib import Path


def main(argv=None) -> int:
    from musicmatch.curator.calibration import calibrate, read_ratings
    from musicmatch.curator.energy import WEIGHTS

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("file", type=Path)
    args = parser.parse_args(argv)
    try:
        library, ratings = read_ratings(args.file)
        result = calibrate(library, ratings)
    except (OSError, ValueError) as exc:
        print(exc)
        return 1
    print(f"{result.count} rated tracks. Agreement: 1 = the same order as the ears, 0 = unrelated.\n")
    print(f"  Current weights    : {result.agreement:.2f}")
    print(f"  Suggested weights  : {result.suggested_agreement:.2f} (on tracks left out of the fit)\n")
    print("  measurement    agrees   weight   suggested")
    for name, weight in WEIGHTS.items():
        print(f"  {name:<12} {result.by_measurement[name]:>7.2f} {weight:>8.3f} {result.suggested[name]:>11.3f}")
    print("\n  Where the score and the ears differ the most:")
    for index in result.surprises:
        t = library.tracks[index]
        tempo = "no tempo" if t.bpm is None else f"{t.bpm:g} BPM"
        density = "no onset density" if t.density is None else f"{t.density:g} onsets/s"
        brightness = "no brightness" if t.brightness is None else f"{t.brightness:.0f} Hz"
        print(f"    {t.title}: rated {ratings[index]:g}, the score is {library.energy.score[index] * 100:.0f} of 100 "
              f"({t.lufs:g} LUFS, {tempo}, {density}, {brightness})")
    if result.worth_changing:
        print("\nThe suggested weights fit clearly better: copy them into WEIGHTS in src/musicmatch/curator/energy.py.")
    else:
        print("\nKeep the current weights: the suggested ones are not clearly better.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
